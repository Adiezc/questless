# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""Two linked worlds on two servers, over real connections (docs/LINKED_WORLDS.md)."""

import contextlib
import json
import os
import socket
import stat
import threading
import time
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from questless import Simulation, link, post
from questless.config import ConfigError, load_scenario
from questless.persistence import replay, save
from questless.server import ACTIONS, ApiError, Game, Server
from questless.sim.port import PortConfig
from tests.conftest import SCENARIOS
from tests.unit.test_server import Client
from tests.unit.test_server import serving as server_of

GOODS = ["food", "iron_ore", "tools", "weapons"]
KEY = "a" * 64


@pytest.fixture(scope="module")
def saves(tmp_path_factory):
    """Two towns on day 40, so each test can start from there."""
    folder = tmp_path_factory.mktemp("worlds")
    for name, scenario, seed in (("harbour", "baseline", 5), ("valley", "drought", 6)):
        cfg = replace(load_scenario(SCENARIOS / f"{scenario}.toml"), port=PortConfig(name))
        sim = Simulation.from_scenario(cfg, seed=seed)
        sim.step(40)
        save(sim.world, folder / name)
    return folder


@contextlib.contextmanager
def running(game, **options):
    server = Server(game, port=0, **options)
    threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True).start()
    try:
        yield Client(server)
    finally:
        server.shutdown()
        server.server_close()


def serving(file, **options):
    return running(Game(None, save=file), **options)


@pytest.fixture
def files(saves, tmp_path):
    for name in ("harbour", "valley"):
        (tmp_path / name).write_bytes((saves / name).read_bytes())
    return tmp_path


@pytest.fixture
def valley(files):
    with serving(files / "valley") as c:
        yield c


@contextlib.contextmanager
def both(files):
    """Valley calls on harbour. Harbour doesn't know where valley is."""
    with serving(files / "harbour") as a, serving(files / "valley") as b:
        status, made = a.post("/v1/links/valley", {"goods": GOODS})
        assert status == 200
        assert made["series"] == 1
        url = a.server.url
        body = {"goods": GOODS, "key": made["key"], "url": url}
        assert b.post("/v1/links/harbour", body) == (
            200,
            {"partner": "harbour", "series": 1, "url": url},
        )
        yield a, b


def until(true, seconds=10):
    end = time.monotonic() + seconds
    while not true():
        assert time.monotonic() < end, "it never happened"
        time.sleep(0.01)


def the_link(client, partner):
    return client.server.game.sim.port()["links"][partner]


def days(a, b, n):
    """Both worlds live ``n`` days, and the post gets through after each."""
    for _ in range(n):
        a.post("/v1/step", {})
        b.post("/v1/step", {})
        written = the_link(a, "valley")["letter"]
        until(lambda w=written: the_link(b, "harbour")["letter"] >= w)


def sealed(number=1, goods=None, key=KEY, sender="harbour", to="valley", series=1):
    letter = {"series": series, "number": number, "goods": goods or {}, "asks": {}}
    return link.seal(sender, to, {**letter, "prices": dict.fromkeys(GOODS, 10)}, key)


def test_two_servers_trade_when_only_one_can_be_reached(files):
    with both(files) as (a, b):
        days(a, b, 45)
        ours, theirs = the_link(a, "valley"), the_link(b, "harbour")
        assert ours["letter"] > 15
        assert sum(ours["taken"].values()) + sum(theirs["taken"].values()) > 10
        assert a.get("/v1/port")[1]["post"]["valley"]["trouble"] is None
        assert b.get("/v1/port")[1]["post"]["harbour"]["last_heard"] >= 80
        for c in (a, b):
            w = c.server.game.sim.world
            with c.server.game.lock:  # or a letter still on its way changes the world meanwhile
                assert replay(w.original, w.actions, w.tick).state_hash() == w.state_hash()


def test_a_link_goes_on_after_both_servers_start_again(files):
    with both(files) as (a, b):
        days(a, b, 6)
        letter = the_link(a, "valley")["letter"]
        harbour = b.server.game.book["harbour"]
    with serving(files / "harbour") as a, serving(files / "valley") as b:
        assert b.server.game.book["harbour"] == harbour
        # Harbour is at another address now.
        status, answer = b.post("/v1/links/harbour", {"url": a.server.url})
        assert status == 200
        assert "key" not in answer
        days(a, b, 6)
        assert the_link(a, "valley")["letter"] > letter


def test_the_key_is_shown_once_and_kept_beside_the_save(valley, files):
    key = valley.post("/v1/links/harbour", {"goods": GOODS})[1]["key"]
    link.check_key(key)
    assert key not in json.dumps(valley.get("/v1/port")[1])
    assert key not in json.dumps(valley.get("/v1/events")[1])
    for file in files.iterdir():
        assert (key in file.read_text("utf-8", "ignore")) == (file.name == "valley.links")
    if os.name == "posix":
        assert stat.S_IMODE((files / "valley.links").stat().st_mode) == 0o600
    assert valley.server.game.keeps(files / "valley.links")


def test_opening_a_link_again_makes_a_new_key(valley):
    first = valley.post("/v1/links/harbour", {"goods": GOODS})[1]
    valley.act("close_link", partner="harbour", why="over")
    again = valley.post("/v1/links/harbour", {"goods": GOODS})[1]
    assert again["series"] == 2
    assert again["key"] != first["key"]


def test_only_a_signed_letter_gets_anything(valley):
    valley.post("/v1/links/harbour", {"goods": GOODS, "key": KEY})
    before = valley.server.game.sim.world.state_hash()
    wrong = [
        {},
        {"from": ["harbour"]},
        {"from": "nobody"},
        sealed(key="b" * 64),
        sealed(sender="elsewhere"),
        sealed(to="harbour"),
        {**sealed(), "letter": "null"},
        {**sealed(), "more": "x"},
    ]
    answers = [valley.post("/v1/letters", body) for body in wrong]
    assert {status for status, _ in answers} == {403}
    assert len({json.dumps(said) for _, said in answers}) == 1  # not even who the partners are
    assert valley.server.game.sim.world.state_hash() == before


def test_a_letter_needs_no_token_and_opens_nothing_else(files):
    with serving(files / "valley", token="secret") as valley:
        host = {"Authorization": "Bearer secret"}
        valley.post("/v1/links/harbour", {"goods": GOODS, "key": KEY}, **host)
        # A reverse proxy may pass on the name people know it by.
        status, answer = valley.post("/v1/letters", sealed(), Host="valley.example")
        assert status == 200
        assert link.read(answer, "harbour", "valley", KEY) is None  # its turn comes in the morning
        assert the_link(valley, "harbour")["waiting_for"] == "valley"
        for path in ("/v1/port", "/v1/letters", "/v1/world"):
            assert valley.get(path)[0] == 401
        assert valley.post("/v1/links/harbour", {})[0] == 401
        assert valley.post("/v1/letters/", sealed())[0] == 401


def test_a_letter_that_breaks_the_rules_freezes_the_link(valley):
    valley.post("/v1/links/harbour", {"goods": GOODS, "key": KEY})
    status, answer = valley.post("/v1/letters", sealed(goods={"food": 5}))
    assert (status, answer["error"]["code"]) == (409, "not_allowed")
    assert the_link(valley, "harbour")["status"] == "frozen"
    assert "frozen" in valley.get("/v1/port")[1]["post"]["harbour"]["trouble"]
    assert valley.post("/v1/letters", sealed(number=2))[0] == 409
    saved = Simulation.load(valley.server.game.save)
    assert saved.port()["links"]["harbour"]["status"] == "frozen"


def test_a_paused_link_sends_nothing(valley):
    valley.post("/v1/links/harbour", {"goods": GOODS, "key": KEY})
    valley.act("pause_link", partner="harbour", why="a break")
    assert valley.server.game.calling() == []
    status, answer = valley.post("/v1/letters", link.seal("harbour", "valley", None, KEY))
    assert status == 409
    assert "paused" in answer["error"]["message"]


@pytest.mark.parametrize(
    "body",
    [
        {"goods": GOODS, "key": "short"},
        {"goods": GOODS, "key": 5},
        {"goods": GOODS, "url": "harbour.example"},
        {"goods": GOODS, "url": "file:///etc/passwd"},
        {"goods": GOODS, "url": "http://me:secret@harbour.example"},
        {"goods": GOODS, "url": "http://harbour.example/?a=b"},
        {"goods": GOODS, "url": "http://harbour.example:99999"},
        {"goods": GOODS, "url": "http://harbour.example/ x"},
        {"goods": GOODS, "url": 5},
        {"goods": GOODS, "colour": "red"},
        {"series": 3},
    ],
)
def test_a_link_with_something_wrong_isnt_opened(valley, body):
    assert valley.post("/v1/links/harbour", body)[0] == 400
    assert valley.get("/v1/port")[1]["links"] == {}


def test_links_that_cant_be(valley):
    assert valley.post("/v1/links/harbour", {})[0] == 404
    assert valley.post("/v1/links/harbour", {"goods": ["coin"]})[0] == 409
    assert valley.post("/v1/links/valley", {"goods": GOODS})[0] == 409
    assert valley.server.game.book == {}
    assert "hear_link" not in ACTIONS
    assert valley.act("hear_link", partner="harbour", letter={})[0] == 400


def test_a_world_without_a_port():
    with running(Game(load_scenario(SCENARIOS / "baseline.toml"))) as client:
        assert client.server.game.post is None
        assert client.get("/v1/port")[0] == 409
        assert client.post("/v1/links/harbour", {"goods": GOODS})[0] == 409
        assert client.post("/v1/letters", sealed())[0] == 404


def test_a_realm_has_no_port():
    with server_of("three_valleys") as client:
        assert client.get("/v1/port")[0] == 404
        assert client.post("/v1/links/harbour", {"goods": GOODS})[0] == 404
        assert client.post("/v1/letters", sealed())[0] == 404


def test_players_see_the_port_and_not_the_post():
    cfg = load_scenario(SCENARIOS / "shared_town.toml")
    game = Game(replace(cfg, port=PortConfig("valley")))
    game.advance(40)
    with running(game, token="host") as client:
        host = {"Authorization": "Bearer host"}
        ada = {"Authorization": "Bearer " + game.join("ada")["key"]}
        body = {"goods": ["food", "tools"], "url": "http://127.0.0.1:9"}
        assert client.post("/v1/links/harbour", body, **ada)[0] == 403
        assert client.post("/v1/links/harbour", body, **host)[0] == 200
        assert client.get("/v1/port", **host)[1]["post"]["harbour"]["url"] == body["url"]
        seen = client.get("/v1/port", **ada)[1]
        assert "harbour" in seen["links"]
        assert "post" not in seen
        assert "post" not in client.get("/v1/port?as=ada", **host)[1]


def test_starting_the_world_again_forgets_its_partners(valley, files):
    valley.post("/v1/links/harbour", {"goods": GOODS, "key": KEY})
    assert valley.post("/v1/restart", {})[0] == 200
    assert valley.server.game.book == {}
    assert KEY not in (files / "valley.links").read_text()
    assert valley.post("/v1/letters", sealed())[0] == 403


def test_an_address_book_that_cant_be_used(files):
    file = files / "valley.links"
    for text in (
        "",
        "[]",
        '{"format": "questless-links/1", "links": {"a": {"key": "x", "series": 1}}}',
    ):
        file.write_text(text)
        with pytest.raises(ConfigError, match=r"valley\.links can't be read"):
            Game(None, save=files / "valley")
    fresh = Game(load_scenario(SCENARIOS / "baseline.toml"), save=files / "new")
    assert fresh.book == {}
    (files / "other.links").write_text("left by a world that's gone")
    Game(load_scenario(SCENARIOS / "baseline.toml"), save=files / "other")
    assert not (files / "other.links").exists()


# --- partners' servers that misbehave ---


@contextlib.contextmanager
def answering(say):
    """A server whose every answer is made by ``say``."""

    class Odd(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            with contextlib.suppress(OSError):
                say(self)

        do_GET = do_POST

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Odd)
    threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()


def says(body, status=200, **headers):
    def say(handler):
        handler.send_response(status)
        for name, value in headers.items():
            handler.send_header(name, value)
        handler.end_headers()
        handler.wfile.write(body)

    return say


def drip_heads(handler):
    handler.wfile.write(b"HTTP/1.1 200 OK\r\nX: ")
    for _ in range(200):
        handler.wfile.write(b"x")
        time.sleep(0.02)


def drip(handler):
    handler.send_response(200)
    handler.end_headers()
    for _ in range(200):
        handler.wfile.write(b" ")
        time.sleep(0.02)


@pytest.mark.parametrize(
    ("say", "trouble"),
    [
        (says(b"<html>"), "isn't a Questless world"),
        (says(b"[" * 50_000), "isn't a Questless world"),
        (says(b" " * 200_000), "isn't a Questless world"),
        (says(b"[1]"), "isn't a letter"),
        (says(json.dumps(sealed(key="b" * 64)).encode()), "signature is wrong"),
        (says(b"", 302, Location="http://127.0.0.1:1/"), "it answered 302"),
        (says(b'{"error": {"message": "go\\u202e\\naway"}}', 403), "it answered 403: goaway"),
        (says(b'{"error": 5}', 500), "it answered 500"),
        (drip, "took too long"),
        (drip_heads, "took too long"),
    ],
)
def test_a_partners_server_cant_harm_ours(valley, monkeypatch, say, trouble):
    monkeypatch.setattr(post, "TIMEOUT", 0.5)
    with answering(say) as url:
        valley.post("/v1/links/harbour", {"goods": GOODS, "key": KEY, "url": url})
        letters = the_link(valley, "harbour")["letter"]
        assert valley.server.game.call("harbour") is False
        assert trouble in valley.get("/v1/port")[1]["post"]["harbour"]["trouble"]
        assert the_link(valley, "harbour")["letter"] == letters
        assert the_link(valley, "harbour")["status"] == "open"


@pytest.mark.parametrize(
    ("url", "address"),
    [
        ("http://harbour.example", ("harbour.example", 80)),
        ("https://harbour.example/games", ("harbour.example", 443)),
        ("http://[::1]", ("::1", 80)),
        ("https://[2001:db8::abcd]", ("2001:db8::abcd", 443)),
        ("https://[2001:db8::5]:8777/v1/", ("2001:db8::5", 8777)),
    ],
)
def test_where_a_letter_goes(monkeypatch, url, address):
    tried = []

    def connect(where, *args, **options):
        tried.append(where)
        raise OSError("not today")

    monkeypatch.setattr(socket, "create_connection", connect)
    with pytest.raises(link.LinkError, match="not today"):
        post.carry(post.check_url(url), {})
    assert tried == [address]


def test_nobody_waits_for_a_partner_who_doesnt_answer(valley):
    """Somebody listens there, and never says anything."""
    with socket.create_server(("127.0.0.1", 0)) as silent:
        url = f"http://127.0.0.1:{silent.getsockname()[1]}"
        valley.post("/v1/links/harbour", {"goods": GOODS, "key": KEY, "url": url})
        silent.accept()[0].recv(10)  # the letter is on its way
        start = time.monotonic()
        assert valley.post("/v1/step", {})[0] == 200
        assert valley.get("/v1/port")[0] == 200
        assert time.monotonic() - start < 3


def test_the_post_calls_less_often_on_who_doesnt_answer(monkeypatch):
    monkeypatch.setattr(post, "OFTEN", 0.01)
    trips = []
    office = post.Post(lambda: ["harbour"], lambda p: trips.append(p) or False)
    office._go("harbour")
    office._go("harbour")
    assert office._wait["harbour"] == pytest.approx(0.04)
    for _ in range(30):
        office._go("harbour")
    assert office._wait["harbour"] == post.SELDOM
    office.forget("harbour")
    assert office._wait == {}


def test_a_trip_that_ends_after_the_link_changed_is_dropped(valley, monkeypatch):
    valley.post("/v1/links/harbour", {"goods": GOODS, "key": KEY, "url": "http://127.0.0.1:9"})
    game = valley.server.game

    def slow(url, envelope):
        game.link("harbour", {"key": "b" * 64})
        return sealed()

    monkeypatch.setattr(post, "carry", slow)
    assert game.call("harbour") is True
    assert the_link(valley, "harbour")["waiting_for"] == "harbour"


def test_a_link_opened_again_never_goes_on_with_the_old_key(valley, monkeypatch):
    """That key may have leaked, which may be why it was closed."""
    valley.post("/v1/links/harbour", {"goods": GOODS, "key": KEY})
    url = "http://127.0.0.1:9"
    valley.post("/v1/links/harbour", {"url": url})
    valley.act("close_link", partner="harbour", why="it leaked")
    assert valley.act("open_link", partner="harbour", goods=GOODS)[0] == 200  # not our address
    assert valley.post("/v1/letters", sealed(series=2))[0] == 403
    assert "no key" in valley.get("/v1/port")[1]["post"]["harbour"]["trouble"]
    assert valley.server.game.calling() == []
    made = valley.post("/v1/links/harbour", {})[1]
    assert made["key"] != KEY
    assert made["url"] == url

    valley.act("close_link", partner="harbour", why="again")
    with monkeypatch.context() as broken:
        broken.setattr(post, "write_book", fails)
        assert valley.post("/v1/links/harbour", {"goods": GOODS})[0] == 500
    assert valley.post("/v1/letters", sealed(series=3, key=made["key"]))[0] == 403
    assert valley.post("/v1/links/harbour", {})[1]["key"] not in (KEY, made["key"])


def fails(*args):
    raise OSError("disk full")


def test_a_restart_that_fails_changes_nothing(tmp_path, monkeypatch):
    cfg = load_scenario(SCENARIOS / "shared_town.toml")
    game = Game(replace(cfg, port=PortConfig("valley")), save=tmp_path / "w")
    game.advance(40)
    key = game.join("ada")["key"]
    game.link("harbour", {"goods": ["food", "tools"], "key": KEY})
    with monkeypatch.context() as broken:
        broken.setattr(post, "write_book", fails)
        with pytest.raises(ApiError):
            game.restart()
    assert (game.day, game.owner(key), game.book["harbour"].key) == (40, "ada", KEY)
    with monkeypatch.context() as broken:
        broken.setattr(os, "replace", fails)
        with pytest.raises((ApiError, OSError)):
            game.restart()
    # Nor when the keys can't be put back in their file either.
    assert (game.day, game.owner(key), game.book["harbour"].key) == (40, "ada", KEY)
    game.close()


def test_a_letter_that_waited_while_the_key_changed_is_refused(valley):
    valley.post("/v1/links/harbour", {"goods": GOODS, "key": KEY})
    game, said = valley.server.game, []
    with game.lock:
        waits = threading.Thread(target=lambda: said.append(valley.post("/v1/letters", sealed())))
        waits.start()
        time.sleep(0.3)
        game.link("harbour", {"key": "b" * 64})
    waits.join(10)
    assert said[0][0] == 403
    assert the_link(valley, "harbour")["waiting_for"] == "harbour"


def test_a_new_address_is_tried_at_once(files):
    """Even while a letter is still on its way to the old one, which never answers."""
    with (
        socket.create_server(("127.0.0.1", 0)) as silent,
        serving(files / "harbour") as a,
        serving(files / "valley") as b,
    ):
        old = f"http://127.0.0.1:{silent.getsockname()[1]}"
        a.post("/v1/links/valley", {"goods": GOODS, "key": KEY})
        b.post("/v1/links/harbour", {"goods": GOODS, "key": KEY, "url": old})
        silent.accept()[0].recv(10)
        b.post("/v1/links/harbour", {"url": a.server.url})
        until(lambda: b.get("/v1/port")[1]["post"]["harbour"]["last_heard"] == 40, 5)


def test_a_world_that_cant_be_saved_writes_to_nobody(valley, monkeypatch):
    """Or it could be behind its partner when it starts again."""
    url = "http://127.0.0.1:9"
    valley.post("/v1/links/harbour", {"goods": GOODS, "key": KEY, "url": url})
    game = valley.server.game
    assert game.calling() == ["harbour"]
    with monkeypatch.context() as broken:
        broken.setattr(type(game.running), "add", fails)
        valley.post("/v1/step", {})
        assert game.calling() == []
        broken.setattr(post, "carry", lambda *_: pytest.fail("it was sent"))
        assert game.call("harbour") is True
        assert valley.post("/v1/letters", sealed())[0] == 503
    valley.post("/v1/step", {})
    assert game.calling() == ["harbour"]
    assert valley.post("/v1/letters", sealed())[0] == 200


def test_the_keys_of_any_worlds_links_are_never_handed_out(files):
    (files / "index.html").write_text("a game")
    (files / "harbour.links").write_text("another world's")
    with serving(files / "valley", game_dir=files) as valley:
        assert valley.raw("GET", "/index.html")[0] == 200
        assert valley.raw("GET", "/harbour.links")[0] == 404


def test_the_post_goes_on_after_something_unexpected(monkeypatch):
    rounds = []

    def odd():
        rounds.append(1)
        if len(rounds) == 1:
            raise RuntimeError("no threads left")
        return []

    office = post.Post(odd, lambda p: True)
    office.start()
    office.soon()
    until(lambda: rounds)
    office.soon()
    until(lambda: len(rounds) > 1)
    office.stop()

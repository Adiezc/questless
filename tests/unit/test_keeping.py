# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""Players keep a fresh copy of the world they play in, and see when its history was changed."""

import contextlib
import json
import os
import re
import socket
import threading
import time
import zipfile
from datetime import date, timedelta

import pytest

from questless import Simulation, ark, keeping, persistence, promise
from questless.cli import main
from questless.config import load_raw, parse_scenario, to_dict
from questless.player import ActionError
from questless.server import ApiError, Game, Server
from tests.conftest import SCENARIOS
from tests.unit.test_ark import HOST, START, Day, rewrite


def config(**changes):
    raw = load_raw(SCENARIOS / "lasting_town.toml")
    raw["promise"] |= changes
    return parse_scenario(raw)


@contextlib.contextmanager
def served(game, **options):
    server = Server(game, port=0, token=HOST, **options)
    threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True).start()
    try:
        yield server.url.replace("localhost", "127.0.0.1")
    finally:
        server.shutdown()
        server.server_close()


@pytest.fixture
def kept():
    """A world that promises a copy is never older than 30 days. Ada and Ben play in it."""
    day = Day()
    game = Game(config(fresh_copy_days=30), today=day)
    keys = {p: game.join(p)["key"] for p in ("ada", "ben")}
    game.advance(2)
    return game, keys, day


# --- the promise ---------------------------------------------------------------------------------


def test_older_promises_keep_their_id_and_their_hashes():
    plain, fresh = config(), config(fresh_copy_days=30)
    assert "fresh_copy_days" not in to_dict(plain)["promise"]
    assert promise.promise_id(plain.promise) != promise.promise_id(fresh.promise)
    assert parse_scenario(to_dict(fresh)) == fresh
    assert "copies" not in promise.standing_dict(Simulation.from_scenario(plain).world.standing)
    for days in (1, 9999, True, "30"):
        with pytest.raises(ValueError, match="fresh_copy_days"):
            config(fresh_copy_days=days)


def test_every_player_may_copy_while_none_has_a_fresh_one(kept):
    game, _, day = kept
    assert game.promise("ada")["copy_overdue"] and game.promise("ada")["you_may_copy"]
    assert game.copy("ada")
    assert game.promise("ben")["you_may_copy"]  # nothing counts until it has been sent
    game.copy_sent("ada")
    assert not game.promise("ben")["you_may_copy"]
    with pytest.raises(ApiError):
        game.copy("ben")
    day.now = START + timedelta(days=30)
    game.keep_promise("check-in", {})
    assert not game.promise("ben")["you_may_copy"]
    day.now = START + timedelta(days=31)
    assert game.promise("ben")["you_may_copy"]
    assert game.promise()["copies"] == {"ada": str(START)}


def test_who_has_a_copy_is_part_of_the_history(kept):
    game, _, _ = kept
    game.copy_sent("ada")
    game.copy_sent("ada")
    game.copy_sent(None)  # whoever runs it has the world anyway
    taken = [a for a in game.whole.actions if a["action"] == "copy_taken"]
    assert len(taken) == 1
    again = persistence.from_save(json.loads(json.dumps(persistence.to_save(game.whole))))
    assert again.standing == game.whole.standing
    with pytest.raises(ActionError, match="no player"):
        game.sim.act("copy_taken", who="zoe", today="2032-01-01")
    with pytest.raises(ActionError, match="only whoever runs"):
        game.sim.seat("ada").act("copy_taken", who="ada", today="2032-01-01")


def test_taking_a_copy_is_no_sign_of_life(kept):
    game, _, day = kept
    day.now = START + timedelta(days=50)
    game.copy_sent("ada")
    assert promise.gone_silent(game.whole, day.now)


def test_a_world_without_a_promise_says_so():
    text = Simulation.from_scenario(SCENARIOS / "shared_town.toml").promise()["text"]
    assert "no promise" in text[0]


# --- keeping one ---------------------------------------------------------------------------------


def test_a_player_keeps_a_fresh_copy(kept, tmp_path, capsys):
    game, keys, _ = kept
    out = tmp_path / "mine" / "harbour.ark"
    with served(game) as url:
        assert main(["ark", "keep", url, "--out", str(out), f"--key={keys['ada']}"]) == 0
        said = capsys.readouterr().out
        assert "adds up" in said and "opens ada's place" in said
        game.act("buy", {"good": "food", "qty": 2}, "ben")
        game.copy_sent("ada")
        game.keep_promise("end", {"last": "2032-12-01", "why": "Money."})
        game._copy = None  # it is handed out for a minute
        kept_now = keeping.keep(url, out, key=keys["ada"])
        assert kept_now.before == 2 and kept_now.checked.ark.path == out
    assert game.whole.standing.copies == {"ada": str(START)}
    assert [p.name for p in out.parent.iterdir()] == ["harbour.ark"]
    assert ark.check(out).world.state_hash() == ark.check(out).ark.manifest["state_hash"]


def test_a_refusal_leaves_the_last_copy(kept, tmp_path):
    game, keys, day = kept
    out = tmp_path / "h.ark"
    with served(game) as url:
        keeping.keep(url, out, key=keys["ada"])
        before = out.read_bytes()
        with pytest.raises(ark.ArkError, match="403.*doesn't let you"):
            keeping.keep(url, out, key=keys["ben"])
        with pytest.raises(ark.ArkError, match="401"):
            keeping.keep(url, out, key="wrong")
    with pytest.raises(ark.ArkError, match="no copy came"):
        keeping.keep(url, out, key=keys["ada"])
    with pytest.raises(ark.ArkError, match="give the address"):
        keeping.keep("harbour", out)
    (tmp_path / "other.txt").write_text("mine")
    with pytest.raises(ark.ArkError):  # never over some other file
        keeping.keep(url, tmp_path / "other.txt")
    assert out.read_bytes() == before
    assert sorted(p.name for p in tmp_path.iterdir()) == ["h.ark", "other.txt"]


def history(actions, tick, cfg=None):
    """A world in which exactly this happened, as whoever runs it could make one up."""
    world = persistence.replay(cfg or config(), actions, tick)
    return json.dumps(persistence.to_save(world)).encode()


def made(path, save):
    source = path.with_suffix(".json")
    source.write_bytes(save)
    ark.make(source, path)
    source.unlink()
    return ark.read(path)


def test_a_changed_history_shows(tmp_path):
    join = {"tick": 0, "action": "join", "args": {"player_id": "ada"}}
    buy = {"tick": 1, "action": "buy", "args": {"good": "food", "qty": 2}, "player": "ada"}
    more = {**buy, "args": {"good": "food", "qty": 3}}
    old = made(tmp_path / "old.ark", history([join, buy], 4))

    def departs(actions, tick, cfg=None):
        return ark.departs(old, made(tmp_path / "new.ark", history(actions, tick, cfg)))

    assert departs([join, buy], 4) is None
    assert departs([join, buy, {**buy, "tick": 4}], 6) is None
    assert "day 1 is different" in departs([join, more], 6)
    assert "day 1 is different" in departs([join], 6)
    assert "added to day 2, which was over" in departs([join, buy, {**buy, "tick": 2}], 6)
    assert "before the older one" in departs([join, buy], 3)
    assert "other rules" in departs([join, buy], 6, config(silence_days=400))
    (tmp_path / "x").mkdir()
    made(tmp_path / "x" / "forged.ark", history([join, more], 6))
    forged, older = str(tmp_path / "x" / "forged.ark"), str(tmp_path / "old.ark")
    assert main(["ark", "check", forged]) == 0  # alone, it holds up
    assert main(["ark", "check", forged, "--since", older]) == 1
    assert main(["ark", "check", older, "--since", older]) == 0


def test_a_copy_that_differs_is_set_aside(kept, tmp_path, monkeypatch):
    game, keys, _ = kept
    out = tmp_path / "h.ark"
    other = Game(config(fresh_copy_days=30), today=game.today)
    other.join("ada")
    other.advance(1)
    other.join("ben")
    other.advance(3)
    with served(game) as url:
        keeping.keep(url, out, key=keys["ada"])
    before = out.read_bytes()
    with served(other) as url:
        for name in ("h.differs.ark", "h.differs-2.ark"):
            with pytest.raises(ark.ArkError, match="isn't the one in the older copy"):
                keeping.keep(url, out, key=HOST)
            assert ark.check(tmp_path / name).world.tick == 4
    assert out.read_bytes() == before


def test_a_copy_this_engine_cannot_check_is_set_aside(kept, tmp_path, monkeypatch):
    game, keys, _ = kept
    out = tmp_path / "h.ark"
    whole = game.copy("ada")
    (tmp_path / "t.ark").write_bytes(whole)
    save = json.loads(game_save(whole, tmp_path))
    save["state_hash"] = "0" * 64
    manifest = {**ark.read(tmp_path / "t.ark").manifest, "state_hash": "0" * 64}
    changed = {ark.WORLD: json.dumps(save).encode(), ark.MANIFEST: json.dumps(manifest).encode()}
    rewrite(tmp_path / "t.ark", {**changed, "engine/new.py": b"1"})
    monkeypatch.setattr(game, "copy", lambda who=None: (tmp_path / "t.ark").read_bytes())
    with served(game) as url, pytest.raises(ark.ArkError, match="another engine"):
        keeping.keep(url, out, key=keys["ada"])
    assert not out.exists() and (tmp_path / "h.unchecked.ark").exists()


def game_save(whole, tmp_path):
    import io

    with zipfile.ZipFile(io.BytesIO(whole)) as inside:
        return inside.read(ark.WORLD)


# --- a game that needs its studio ----------------------------------------------------------------


def test_a_game_that_calls_home_is_pointed_out(kept, tmp_path):
    game, _, _ = kept
    folder = tmp_path / "game"
    folder.mkdir()
    (folder / "index.html").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg"></svg><script src="//cdn.example.com/x.js">'
        '<a href="/v1/world"> // just.a.comment http://localhost:8777 http://127.0.0.1/'
    )
    (folder / "game.js").write_text("fetch('https://api.harbour.example/login') // see notes.txt")
    (folder / "big.png").write_bytes(b"https://not.text.example")
    game.game_dir = folder
    (tmp_path / "g.ark").write_bytes(game.copy())
    checked = ark.check(tmp_path / "g.ark")
    assert ark.addresses(checked.ark) == (["api.harbour.example", "cdn.example.com"], True)
    assert any("name other computers: api.harbour.example" in n for n in checked.notes)


def test_a_big_game_is_read_to_the_end_and_a_hostile_one_is_not(kept, tmp_path, monkeypatch):
    game, _, _ = kept
    folder = tmp_path / "game"
    folder.mkdir()
    for shift in range(0, 40, 9):  # the address lies across two blocks
        start = 1024 * 1024 - shift
        text = " " * start + "'https://login.studio.example'" + " " * 999
        (folder / f"{shift}.js").write_text(text.replace("login", f"login{shift}"))
    game.game_dir = folder
    (tmp_path / "g.ark").write_bytes(game.copy())
    hosts, all_read = ark.addresses(ark.read(tmp_path / "g.ark"))
    assert (set(hosts), all_read) == ({f"login{n}.studio.example" for n in range(0, 40, 9)}, True)
    (folder / "0.js").write_text(" ".join(f"http://a{n}.example" for n in range(5000)))
    game._copy = None
    (tmp_path / "g.ark").write_bytes(game.copy())
    hosts, all_read = ark.addresses(ark.read(tmp_path / "g.ark"))
    assert len(hosts) == ark.MOST_HOSTS and not all_read


def test_a_long_text_is_searched_for_addresses_quickly():
    began = time.monotonic()
    assert not list(ark._emails(["a" * 2_000_000, "a@" * 500_000]))
    assert list(ark._emails(["write to ada.b+c@mail.example now"])) == ["ada.b+c@mail.example"]
    assert time.monotonic() - began < 5


# --- what the review of it found -----------------------------------------------------------------


def serve_file(game, monkeypatch, path):
    monkeypatch.setattr(game, "copy", lambda who=None: path.read_bytes())


@pytest.mark.parametrize(
    "what", ["players", "ada", "seal", "game", "one file", "engine", "empty", "ben"]
)
def test_a_copy_without_what_players_need_is_set_aside(kept, tmp_path, monkeypatch, what):
    game, keys, _ = kept
    folder = tmp_path / "game"
    folder.mkdir()
    for name in ("index.html", "a.png"):
        (folder / name).write_text("x")
    game.game_dir = folder
    out, bad = tmp_path / "h.ark", tmp_path / "bad.zip"
    whole = game.copy()
    out.write_bytes(whole)
    bad.write_bytes(whole)
    players, seal = game.keys, game.seal_key
    changes, drop = {}, ()
    if what == "players":
        players = {"ada": players["ada"]}
    elif what == "ada":
        players = {**players, "ada": "0" * 64}
    elif what == "seal":
        seal = None
    elif what == "game":
        drop = ("game/index.html", "game/a.png")
    elif what == "one file":
        drop = ("game/a.png",)
    elif what == "empty":
        changes = {"game/index.html": b""}
    elif what == "ben":
        players = {**players, "ben": "0" * 64}
    else:
        changes = {"engine/evil.py": b"1"}
    changes[ark.KEYS] = persistence.keys_text(players, seal).encode()
    serve_file(game, monkeypatch, rewrite(bad, changes, drop=drop))
    with served(game) as url:
        if what in ("one file", "engine", "empty", "ben"):  # can be honest, so it says so
            notes = keeping.keep(url, out, key=keys["ada"]).notes
            says = {"one file": "lost files.*game/a.png", "engine": "isn't the one in your older"}
            says |= {"empty": "empty now: game/index.html", "ben": "1 of the players"}
            assert any(re.search(says[what], n) for n in notes)
            assert (tmp_path / "h.day-2.ark").read_bytes() == whole
            return
        says = {"players": "for ben", "ada": "opens nobody's", "seal": "seals", "game": "the game"}
        with pytest.raises(ark.ArkError, match=says[what]):
            keeping.keep(url, out, key=keys["ada"])
    assert out.read_bytes() == whole


def test_a_copy_from_the_future_counts_for_nothing(kept):
    game, _, day = kept
    day.now = date(2099, 1, 1)
    game.copy_sent("ada")
    day.now = START
    assert game.promise("ben")["you_may_copy"]
    assert not any("2099" in line for line in game.promise()["news"])
    game.copy_sent("ada")
    assert not game.promise("ben")["you_may_copy"]


def test_a_sign_of_life_from_the_future_keeps_nobody_from_a_copy(kept):
    game, _, day = kept
    day.now = date(2099, 1, 1)
    game.keep_promise("check-in", {})
    day.now = START + timedelta(days=60)
    assert promise.wrong_clock(game.whole, day.now) and game.promise("ben")["you_may_copy"]


def test_what_a_killed_run_left_is_cleared(kept, tmp_path):
    game, _, _ = kept
    old, new = (tmp_path / f".h.ark-{n}.ark.part" for n in ("old", "new"))
    for file in (old, new):
        file.write_text("x")
    os.utime(old, (1, 1))
    with served(game) as url:
        keeping.keep(url, tmp_path / "h.ark", key=HOST)
    assert not old.exists() and new.exists()


def test_the_last_few_replaced_copies_stay(kept, tmp_path):
    game, _, _ = kept
    folder = tmp_path / "game"
    folder.mkdir()
    with served(game, game_dir=folder) as url:
        for n in range(8):
            (folder / "index.html").write_text(str(n))
            keeping.keep(url, tmp_path / "h.ark", key=HOST)
            game.advance()
    left = {p.name for p in tmp_path.glob("h.*")}
    assert left == {"h.ark", *(f"h.day-{day}.ark" for day in range(4, 9))}


def test_a_second_change_on_the_same_day_overwrites_nothing(kept, tmp_path):
    game, _, _ = kept
    folder = tmp_path / "game"
    folder.mkdir()
    (tmp_path / "h.day-one.ark").write_text("a player's own file")
    with served(game, game_dir=folder) as url:
        for text in ("the real game", "", "x"):
            (folder / "index.html").write_text(text)
            keeping.keep(url, tmp_path / "h.ark", key=HOST)
    for name, text in {"h.day-2": b"the real game", "h.day-2-2": b"", "h": b"x"}.items():
        with zipfile.ZipFile(tmp_path / f"{name}.ark") as inside:
            assert inside.read("game/index.html") == text
    assert (tmp_path / "h.day-one.ark").exists()


def test_two_at_once_do_no_harm(kept, tmp_path):
    game, keys, _ = kept
    out = tmp_path / "h.ark"
    with served(game) as url:
        runs = [
            threading.Thread(target=keeping.keep, args=(url, out), kwargs={"key": HOST})
            for _ in range(4)
        ]
        for run in runs:
            run.start()
        for run in runs:
            run.join()
    assert ark.check(out).whose(keys["ada"]) == "ada"
    assert [p.name for p in tmp_path.iterdir()] == ["h.ark"]


@pytest.mark.parametrize("start", [b"", b"HTTP/1.1 200 OK\r\nContent-Length: 999\r\n\r\n"])
def test_a_server_that_drips_is_cut_off(tmp_path, monkeypatch, start):
    monkeypatch.setattr(keeping, "LONGEST", 0.5)
    stop = threading.Event()
    with socket.create_server(("127.0.0.1", 0)) as listening:

        def drip():
            conn, _ = listening.accept()
            with conn, contextlib.suppress(OSError):
                conn.sendall(start)
                while not stop.wait(0.05):
                    conn.sendall(b"H")

        threading.Thread(target=drip, daemon=True).start()
        began = time.monotonic()
        with pytest.raises(ark.ArkError, match="too long"):
            keeping.keep(f"http://127.0.0.1:{listening.getsockname()[1]}", tmp_path / "h.ark")
        stop.set()
    assert time.monotonic() - began < 5 and not list(tmp_path.iterdir())


def test_a_download_cut_short_says_so(tmp_path):
    with socket.create_server(("127.0.0.1", 0)) as listening:

        def answer():
            conn, _ = listening.accept()
            with conn:
                conn.recv(9999)
                conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 999\r\n\r\nPK")

        threading.Thread(target=answer, daemon=True).start()
        with pytest.raises(ark.ArkError, match="cut short, after 2 of 999"):
            keeping.keep(f"http://127.0.0.1:{listening.getsockname()[1]}", tmp_path / "h.ark")


def test_an_older_copy_from_another_engine_can_be_compared(tmp_path, capsys):
    join = {"tick": 0, "action": "join", "args": {"player_id": "ada"}}
    made(tmp_path / "new.ark", history([join], 3))
    made(tmp_path / "old.ark", history([join], 1))
    with zipfile.ZipFile(tmp_path / "old.ark") as inside:
        save = json.loads(inside.read(ark.WORLD))
    save["state_hash"] = "0" * 64  # as if this engine's results were different
    rewrite(tmp_path / "old.ark", {ark.WORLD: json.dumps(save).encode()})
    new, old = str(tmp_path / "new.ark"), str(tmp_path / "old.ark")
    assert main(["ark", "check", new, "--since", old]) == 0
    assert "carries on from the older copy" in capsys.readouterr().out


def test_dates_stay_the_servers(kept):
    game, _, day = kept
    assert day.now == date(2032, 1, 1)
    with pytest.raises(ApiError, match="action must be one of"):
        game.act("copy_taken", {"who": "ada", "today": "2099-01-01"}, None)

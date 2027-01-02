# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""The HTTP side of ``questless serve``, over real connections."""

import contextlib
import http.client
import json
import socket
import threading
import time

import pytest

from questless import Simulation, bundled
from questless.config import load_scenario
from questless.realm import load_realm
from questless.server import MAX_BODY, Game, Handler, Server
from questless.server import host as start

FLOOD = {"effect": "site_output", "site": "farms", "duration": 5, "name": "Flood", "factor": 0.5}


class Client:
    def __init__(self, server):
        self.server = server
        self.port = server.server_address[1]

    def raw(self, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        with contextlib.closing(conn):
            conn.request(method, path, body, headers or {})
            answer = conn.getresponse()
            return answer.status, dict(answer.getheaders()), answer.read()

    def get(self, path, **headers):
        status, _, body = self.raw("GET", path, headers=headers)
        return status, json.loads(body)

    def post(self, path, body, **headers):
        headers = {"Content-Type": "application/json", **headers}
        data = body if isinstance(body, str | bytes) else json.dumps(body)
        status, _, answer = self.raw("POST", path, data, headers)
        return status, json.loads(answer)

    def act(self, action, **args):
        return self.post("/v1/actions", {"action": action, "args": args})


@contextlib.contextmanager
def serving(scenario="iron_shortage", *, save=None, clock=None, **options):
    if scenario in bundled.realms():
        config = load_realm(bundled.find_realm(scenario))
    else:
        config = load_scenario(bundled.find_scenario(scenario))
    game = start(config, save=save, clock=clock)
    server = Server(game, port=0, **options)
    threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True).start()
    try:
        yield Client(server)
    finally:
        server.shutdown()
        server.server_close()


@pytest.fixture
def client():
    with serving() as c:
        yield c


def test_a_whole_job_over_http(client):
    """Everything docs/GAME_API.md's walkthrough does, and the same result as in Python."""
    status, world = client.get("/v1/world")
    assert status == 200 and world["format"] == "questless-api/1" and world["day"] == 0
    assert world["credits"][0]["name"] == "Questless"
    posted = []
    while not posted:
        posted = client.post("/v1/step", {})[1]["posted"]
    job = client.get("/v1/contracts?status=open")[1]["contracts"][0]
    assert job["id"] == posted[0] and job["requester_name"] == "Blacksmiths Guild"
    detail = client.get(f"/v1/contracts/{job['id']}")[1]
    assert "mine collapse" in detail["why"][0]
    assert client.act("accept", contract_id=job["id"])[0] == 200
    cost = client.get(f"/v1/quote?good={job['good']}&qty={job['qty']}")[1]["caravan"]
    ordered = client.act("caravan", good=job["good"], qty=job["qty"])[1]
    assert ordered["player"]["coin"] == ordered["player"]["started_with"] - cost
    client.post("/v1/step", {"days": ordered["result"] - ordered["day"]})
    done = client.act("deliver", contract_id=job["id"])[1]
    assert done["player"]["coin"] == ordered["player"]["coin"] + job["reward"]

    sim = Simulation.from_scenario("iron_shortage")
    cid = sim.run_until_contract()
    sim.accept(cid)
    sim.step(sim.caravan(job["good"], job["qty"]) - sim.day)
    sim.deliver(cid)
    answer = client.get("/v1/events")[1]
    assert answer["format"] == "questless-events/1" and answer["events"] == sim.events()


def test_a_storyteller_over_http():
    with serving("storytellers_town") as c:
        why = "The harvest came in thin."
        assert c.act("press", pressure="hard_winter", days=12, why=why)[0] == 200
        news = c.get("/v1/events")[1]["events"][-1]
        assert (news["type"], news["data"]["name"]) == ("shock.started", "Hard winter")
        assert c.get("/v1/story")[1]["story"][0]["why"] == why
        assert "12" not in json.dumps(c.get("/v1/story")[1])  # how long it lasts isn't told


def test_a_vote_over_http():
    with serving("council_station") as c:
        assert c.post("/v1/step", {"days": 40})[0] == 200
        status, data = c.act(
            "propose", by="dockers", pressure="solar_storm", days=5, why="A drill."
        )
        assert status == 200
        for member in ("ice_miners", "reactor_crew", "dockers"):
            assert c.act("vote", by=member, proposal=data["result"], yes=True)[0] == 200
        assert c.act("vote", by="mallory", proposal=data["result"], yes=True)[0] == 409
        steering = c.get("/v1/steering")[1]
        assert steering["proposals"][0]["yes"] == 3 and len(steering["who"]) == 2
        c.post("/v1/step", {"days": 4})
        assert c.get("/v1/story")[1]["story"][0]["how"] == "vote"


def test_a_vote_on_a_tax_over_http():
    with serving("voting_town") as c:
        ask = {"by": "ana", "rule": "town.market_tax", "why": "The guards need paying."}
        assert c.act("propose_rule", value=0.9, **ask)[0] == 409
        assert c.act("propose_rule", value=[0.1], **ask)[0] == 409
        status, data = c.act("propose_rule", value=0.1, **ask)
        assert status == 200
        assert c.act("change_rule", proposal=data["result"])[0] == 409  # not before the count
        for voter in ("ana", "ben", "cy"):
            c.act("vote", by=voter, proposal=data["result"], yes=True)
        c.post("/v1/step", {"days": 4})
        steering = c.get("/v1/steering")[1]
        assert steering["rules_by_vote"][0]["now"] == 0.1 and len(steering["rights"]) == 4
        news = [e for e in c.get("/v1/events")[1]["events"] if e["type"] == "rule.changed"]
        assert news[0]["data"] == {"before": 0.05, "after": 0.1, "proposal": "P-0001"}
        c.post("/v1/restart", {})  # a new game starts under the rules the world was made with
        again = c.get("/v1/steering")[1]
        assert again["rules_by_vote"][0]["now"] == 0.05 and not again["rule_changes"]


def test_a_resumed_world_restarts_under_the_rules_it_was_made_with(tmp_path):
    save = tmp_path / "town.json"
    with serving("voting_town", save=save) as c:
        ask = {"by": "ana", "rule": "town.market_tax", "why": "The guards need paying."}
        p = c.act("propose_rule", value=0.1, **ask)[1]["result"]
        for voter in ("ana", "ben", "cy"):
            c.act("vote", by=voter, proposal=p, yes=True)
        c.post("/v1/step", {"days": 4})
    with serving("voting_town", save=save) as c:
        assert c.get("/v1/steering")[1]["rules_by_vote"][0]["now"] == 0.1
        c.post("/v1/restart", {})
        assert c.get("/v1/steering")[1]["rules_by_vote"][0]["now"] == 0.05


def test_a_job_and_an_appeal_over_http():
    with serving("bank_run") as c:
        assert c.get("/v1/agenda")[1] == {"agenda": []}
        assert c.act("take_post", institution_id="bank")[1]["result"] == "teller"
        while not (waiting := [q for q in c.get("/v1/agenda")[1]["agenda"] if q["person"]]):
            c.post("/v1/step", {})
        question = waiting[0]
        assert question["facts"]["asks_for"] > 0
        assert c.act("decide", question=question["id"], choice="lend")[0] == 200
        assert c.act("decide", question=question["id"], choice="steal")[0] == 409
        while not (appeals := c.get("/v1/appeals")[1]["appeals"]):
            c.post("/v1/step", {})
        appeal = appeals[0]
        assert appeal["status"] == "open" and appeal["why"]
        left = c.act("rescue", appeal_id=appeal["id"], coin=5)[1]["result"]
        assert left == appeal["left"] - 5


def test_events_after_a_number(client):
    client.post("/v1/step", {"days": 20})
    everything = client.get("/v1/events")[1]["events"]
    assert client.get("/v1/events?since=5")[1]["events"] == everything[5:]
    assert client.get("/v1/world")[1]["last_event"] == len(everything)


def test_people(client):
    people = client.get("/v1/people")[1]["people"]
    assert len(people) == 100
    assert client.get("/v1/people/npc_003")[1] == people[3]


def test_future_shocks_and_the_seed_are_never_shown(client):
    client.post("/v1/step", {"days": 10})
    for path in ("world", "player", "contracts", "people", "events"):
        text = json.dumps(client.get(f"/v1/{path}")[1])
        assert "ollapse" not in text and '"seed"' not in text


@pytest.mark.parametrize(
    ("body", "status"),
    [
        ({"action": "deliver", "args": {"contract_id": "C-9999"}}, 409),
        ({"action": "buy", "args": {"good": "coin", "qty": 1}}, 409),
        ({"action": "buy", "args": {"good": "food", "qty": 1.5}}, 409),
        ({"action": "buy", "args": {"good": "food", "qty": -4}}, 409),
        ({"action": "buy", "args": {"good": "food"}}, 400),
        ({"action": "buy", "args": {"good": ["food"], "qty": 1}}, 400),
        ({"action": "buy", "args": {"good": "food", "qty": 1, "world": 2}}, 400),
        ({"action": "buy", "args": [1]}, 400),
        ({"action": "fly", "args": {}}, 400),
        ({"action": None}, 400),
        ({"action": "shock", "args": {**FLOOD, "factor": 1e308}}, 409),
        ({"action": "shock", "args": {**FLOOD, "factor": 10**400}}, 409),
        ({"action": ["buy"]}, 400),
        ({"action": "found", "args": {"institution_id": "b", "charter": 3}}, 409),
        ({"action": "support", "args": {"institution_id": "b", "coin": 3}}, 409),
        ([], 400),
        ("{", 400),
        ("[" * 50_000, 400),
        ('{"action": "shock", "args": {"factor": NaN}}', 400),
        (b"\xff\xfe", 400),
    ],
)
def test_bad_actions_are_refused_in_words_and_change_nothing(client, body, status):
    before = client.get("/v1/player")[1]
    got, answer = client.post("/v1/actions", body)
    assert got == status, answer
    assert answer["error"]["message"] and answer["error"]["code"] in ("not_allowed", "bad_request")
    assert client.get("/v1/player")[1] == before
    assert client.get("/v1/events")[1]["events"] == []


@pytest.mark.parametrize("days", [0, -1, 366, 1.5, "3", True, None])
def test_step_refuses_odd_numbers_of_days(client, days):
    assert client.post("/v1/step", {"days": days})[0] == 400
    assert client.get("/v1/world")[1]["day"] == 0


@pytest.mark.parametrize(
    ("path", "status"),
    [
        ("/v1/nothing", 404),
        ("/v1/contracts/C-9999", 404),
        ("/v1/people/npc_999", 404),
        ("/v1/contracts?status=lost", 400),
        ("/v1/events?since=-1", 400),
        ("/v1/events?since=²", 400),
        ("/v1/quote?good=gold&qty=1", 404),
        ("/v1/quote?good=food&qty=0", 400),
    ],
)
def test_bad_questions(client, path, status):
    from urllib.parse import quote

    assert client.get(quote(path, safe="/?=&"))[0] == status


def test_another_site_cannot_drive_the_world(client):
    """A web page elsewhere can send a plain form post, or point its own name at this computer."""
    assert client.raw("POST", "/v1/step", "{}", {"Content-Type": "text/plain"})[0] == 415
    assert client.raw("POST", "/v1/step", "days=1")[0] == 415
    for host in ("evil.example", "[", "", "localhost.evil.example"):
        assert client.get("/v1/world", Host=host)[0] == 403, host
    assert client.post("/v1/step", {}, Host="evil.example:80")[0] == 403
    _, headers, _ = client.raw("OPTIONS", "/v1/step", headers={"Origin": "https://evil.example"})
    assert "Access-Control-Allow-Origin" not in headers
    assert client.get("/v1/world")[1]["day"] == 0


def test_allowed_origin():
    with serving(origins=("http://localhost:5173",)) as c:
        for origin, allowed in (("http://localhost:5173", True), ("http://localhost:1", False)):
            _, headers, _ = c.raw("GET", "/v1/world", headers={"Origin": origin})
            assert (headers.get("Access-Control-Allow-Origin") == origin) is allowed


def test_too_big_a_body(client):
    status, answer = client.post("/v1/actions", "x" * (MAX_BODY + 1))
    assert status == 413 and answer["error"]


@pytest.mark.parametrize(
    "first",
    [
        "GET /v1/world HTTP/1.1\r\nHost: localhost\r\nContent-Length: {n}\r\n\r\n",
        "POST /v1/nothing HTTP/1.1\r\nHost: localhost\r\nContent-Length: {n}\r\n\r\n",
        "POST /v1/step HTTP/1.1\r\nHost: localhost\r\nContent-Type: text/plain\r\n"
        "Content-Length: {n}\r\n\r\n",
        "POST /v1/step HTTP/1.1\r\nHost: localhost\r\nContent-Type: application/json\r\n"
        "Transfer-Encoding: chunked\r\nContent-Length: 2\r\n\r\n{{}}",
    ],
)
def test_a_body_is_never_taken_for_a_request(client, first):
    hidden = (
        "POST /v1/step HTTP/1.1\r\nHost: localhost\r\nContent-Type: application/json\r\n"
        "Content-Length: 2\r\n\r\n{}"
    )
    with socket.create_connection(("127.0.0.1", client.port), timeout=10) as s:
        s.sendall((first.format(n=len(hidden)) + hidden).encode())
        with contextlib.suppress(ConnectionResetError):
            while s.recv(4096):
                pass
    assert client.get("/v1/world")[1]["day"] == 0


def test_a_silent_client_is_let_go(client, monkeypatch):
    monkeypatch.setattr(Handler, "timeout", 0.2)
    with socket.create_connection(("127.0.0.1", client.port), timeout=10) as s:
        assert s.recv(1) == b""  # the server hangs up; without its timeout this would wait


def test_token():
    with serving(token="s3cret") as c:
        assert c.get("/v1/world")[0] == 401
        assert c.post("/v1/step", {}, Authorization="Bearer nope")[0] == 401
        assert c.get("/v1/world", Authorization="Bearer s3cret")[0] == 200


def test_other_computers_need_a_token():
    game = Game(load_scenario(bundled.find_scenario("baseline")))
    with pytest.raises(ValueError, match="QUESTLESS_TOKEN"):
        Server(game, host="0.0.0.0", port=0)


def test_only_the_game_folder_is_served(tmp_path):
    game = tmp_path / "game"
    game.mkdir()
    (game / "index.html").write_text("<p>hello")
    (game / ".secret").write_text("no")
    (tmp_path / "world.toml").write_text("no")
    (game / "link").symlink_to(tmp_path / "world.toml")
    with serving(game_dir=game) as c:
        status, headers, body = c.raw("GET", "/")
        assert (status, body) == (200, b"<p>hello") and "text/html" in headers["Content-Type"]
        (game / "game.js").write_text("1")
        assert c.raw("GET", "/game.js")[1]["Content-Type"].startswith("text/javascript")
        for path in ("/../world.toml", "/%2e%2e/world.toml", "/..%2fworld.toml", "/link"):
            assert c.raw("GET", path)[0] == 404, path
        for path in (
            "/.secret",
            "//etc/passwd",
            "/%00",
            "/c:/x",
            "/missing.js",
            "/..%5cworld.toml",
        ):
            assert c.raw("GET", path)[0] == 404, path


def test_saving_and_resuming(tmp_path):
    save = tmp_path / "world.json"
    with serving(save=save) as c:
        c.post("/v1/step", {"days": 5})
        c.act("caravan", good="food", qty=5)
        player, events = c.get("/v1/player"), c.get("/v1/events")[1]["events"]
    assert [p.name for p in tmp_path.iterdir()] == ["world.json"]
    with serving(save=save) as c:
        assert c.get("/v1/world")[1]["day"] == 5
        assert c.get("/v1/player") == player and c.get("/v1/events")[1]["events"] == events


def test_restart_keeps_the_old_save_and_changes_the_run(tmp_path):
    save = tmp_path / "world.json"
    with serving(save=save) as c:
        c.post("/v1/step", {"days": 5})
        before = c.get("/v1/world")[1]["run"]
        c.post("/v1/restart", {})
        after = c.get("/v1/world")[1]
        assert after["day"] == 0 and after["run"] != before
        assert c.get("/v1/events")[1]["events"] == []
    assert Simulation.load(tmp_path / "world.json.old").day == 5


def test_a_clock_moves_the_world_and_the_game_cannot():
    with serving(clock=0.05) as c:
        assert c.post("/v1/step", {})[0] == 409
        deadline = time.monotonic() + 10
        while c.get("/v1/world")[1]["day"] < 3:
            assert time.monotonic() < deadline
            time.sleep(0.02)


def test_nothing_happens_while_another_request_is_at_work():
    """Every method that reads or changes the world waits for the lock."""
    game = Game(load_scenario(bundled.find_scenario("baseline")))
    calls = [
        game.world,
        game.player,
        game.contracts,
        lambda: game.contract("C-0001"),
        game.people,
        game.story,
        lambda: game.person("npc_000"),
        lambda: game.quote("food", 1),
        game.events,
        lambda: game.act("buy", {"good": "food", "qty": 1}),
        game.step,
        game.advance,
        game.restart,
    ]
    for call in calls:
        done = threading.Event()

        def work(call=call, done=done):
            with contextlib.suppress(Exception):
                call()
            done.set()

        with game.lock:
            threading.Thread(target=work, daemon=True).start()
            assert not done.wait(0.05)
        assert done.wait(5)


def test_requests_at_the_same_moment_all_count(client):
    threads = [
        threading.Thread(target=client.post, args=("/v1/step", {"days": 1})) for _ in range(12)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert client.get("/v1/world")[1]["day"] == 12
    days = [e["day"] for e in client.get("/v1/events")[1]["events"] if e["type"] == "day.ended"]
    assert days == list(range(12))


def test_a_shock_too_long_to_write_down_is_refused(tmp_path):
    """A number of 4,300 digits can't be saved, so the world could never be saved again."""
    with serving(save=tmp_path / "w.json") as c:
        endless = json.dumps({**FLOOD, "duration": 77}).replace("77", "9" * 4300)
        status, _ = c.post("/v1/actions", f'{{"action": "shock", "args": {endless}}}')
        assert status == 409
        assert c.post("/v1/step", {"days": 1})[0] == 200
        assert c.server.game.unsaved is False
        assert c.act("shock", **{**FLOOD, "duration": 10**9})[0] == 200


def test_the_clock_goes_on_after_a_day_that_broke(monkeypatch):
    broken = []
    step = Game._step

    def once(self, days):
        if not broken:
            broken.append(1)
            raise RuntimeError("a bug")
        return step(self, days)

    monkeypatch.setattr(Game, "_step", once)
    with serving(clock=0.02) as c:
        until = time.time() + 10
        while c.get("/v1/world")[1]["day"] < 2 and time.time() < until:
            time.sleep(0.02)
        assert broken and c.get("/v1/world")[1]["day"] >= 2


def test_a_guilds_terms_can_be_changed(client):
    charter = {"name": "Free", "professions": ["miner"], "treasury": 500, "dues_rate": 0.02}
    assert client.act("found_guild", guild_id="free", charter=charter)[0] == 200
    assert client.act("run_guild", guild_id="free", dues_rate=0.04)[0] == 200
    assert client.server.game.sim.world.guilds["free"].dues_rate == 0.04
    status, body = client.act("run_guild", guild_id="free", colour="red")
    assert status == 409 and "dues_rate" in body["error"]["message"]
    status, body = client.act("run_guild", dues_rate=0.04)
    assert status == 400 and "missing 'guild_id'" in body["error"]["message"]


def _say(port, request):
    with socket.create_connection(("127.0.0.1", port), timeout=10) as s:
        s.sendall(request)
        s.shutdown(socket.SHUT_WR)
        with s.makefile("rb") as answer:
            return answer.readline()


def test_half_an_address_and_half_a_body_change_nothing(client):
    bad = b"GET http://[bad/v1/world HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n"
    assert b" 404 " in _say(client.port, bad)
    short = (
        b"POST /v1/step HTTP/1.1\r\nHost: localhost\r\nContent-Type: application/json\r\n"
        b"Content-Length: 12\r\n\r\n{}"
    )
    assert b" 400 " in _say(client.port, short)
    assert client.get("/v1/world")[1]["day"] == 0


def test_no_worlds_save_or_keys_are_served_from_the_game_folder(tmp_path):
    save, game = tmp_path / "w.json", tmp_path / "game"
    with serving("shared_town", save=save, token="host") as c:
        key = {"Authorization": "Bearer host"}
        assert c.post("/v1/players", {"id": "ada"}, **key)[0] == 200
        assert c.post("/v1/step", {"days": 2}, **key)[0] == 200
        game.mkdir()
        for file in tmp_path.glob("w.json*"):
            (game / f"other{file.name[1:]}").write_bytes(file.read_bytes())
        (game / "backup.bak").write_bytes(save.read_bytes())
        found = sorted(p.name for p in game.iterdir())
        assert {"other.json", "other.json.keys", "other.json.running", "backup.bak"} <= set(found)
    (game / "level.json").write_text('{"format": "my-level/1"}')
    with serving(game_dir=game) as c:
        assert c.raw("GET", "/level.json")[0] == 200
        for name in found:
            assert c.raw("GET", f"/{name}")[0] == 404, name

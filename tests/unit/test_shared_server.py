# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""``questless serve`` with several players: keys, what each may see, and when a day ends."""

import json
import time

import pytest

from questless import Simulation, bundled
from questless.config import ConfigError, load_scenario
from questless.player import HOST_ONLY
from questless.server import ApiError, Game, Server, respond
from tests.unit.test_server import serving

HOST = "host-key-for-tests"
ASK = [
    "/v1/world",
    "/v1/player",
    "/v1/players",
    "/v1/contracts",
    "/v1/contracts?status=open",
    "/v1/people",
    "/v1/people/npc_003",
    "/v1/appeals",
    "/v1/agenda",
    "/v1/story",
    "/v1/steering",
    "/v1/promise",
    "/v1/quote?good=tools&qty=2",
    "/v1/events",
]


def bearer(key):
    return {"Authorization": f"Bearer {key}"}


class Table:
    """A running shared world with ada and ben in it."""

    def __init__(self, client, names=("ada", "ben")):
        self.client = client
        self.keys = {"host": HOST}
        for name in names:
            status, joined = self.post("host", "/v1/players", {"id": name})
            assert status == 200 and joined["id"] == name
            self.keys[name] = joined["key"]

    def get(self, who, path):
        return self.client.get(path, **bearer(self.keys[who]))

    def post(self, who, path, body=None):
        return self.client.post(path, body or {}, **bearer(self.keys[who]))

    def act(self, who, action, **args):
        return self.post(who, "/v1/actions", {"action": action, "args": args})


@pytest.fixture
def table():
    with serving("shared_town", token=HOST) as client:
        yield Table(client)


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def waiting_game(minutes=10, names=("ada", "ben")):
    clock = Clock()
    config = load_scenario(bundled.find_scenario("shared_town"))
    game = Game(config, when_ready=minutes * 60, now=clock)
    for name in names:
        game.join(name)
    return game, clock


# --- keys ----------------------------------------------------------------------------------------


def test_each_key_is_one_player(table):
    assert table.act("ada", "buy", good="food", qty=3)[1]["player"]["id"] == "ada"
    assert table.get("ada", "/v1/player")[1]["goods"] == {"food": 3}
    assert table.get("ben", "/v1/player")[1]["goods"] == {}
    assert [table.get(w, "/v1/world")[1]["you"] for w in ("ada", "ben", "host")] == [
        "ada",
        "ben",
        None,
    ]


@pytest.mark.parametrize("headers", [{}, bearer("nonsense"), bearer(""), bearer("ada")])
def test_without_a_key_there_is_nothing(table, headers):
    for path in ASK:
        assert table.client.get(path, **headers)[0] == 401
    assert table.client.post("/v1/step", {}, **headers)[0] == 401


def test_a_world_with_no_password_makes_a_host_key():
    """Otherwise a player could become the host by leaving their key out."""
    with serving("shared_town") as client:
        assert client.get("/v1/world")[0] == 401
        assert client.post("/v1/players", {"id": "ada"})[0] == 401


def test_a_key_never_looks_like_an_option(monkeypatch):
    """`questless ark check --key -abc` can't be read."""
    game = Game(load_scenario(bundled.find_scenario("shared_town")))
    made = iter(["-" + "a" * 31, "b" * 32])
    monkeypatch.setattr("questless.server.secrets.token_urlsafe", lambda n: next(made))
    assert game.join("ada")["key"] == "b" * 32


def test_a_new_key_ends_the_old_one(table):
    old = table.keys["ada"]
    table.keys["ada"] = table.post("host", "/v1/players/ada/key")[1]["key"]
    assert table.client.get("/v1/player", **bearer(old))[0] == 401
    assert table.get("ada", "/v1/player")[1]["id"] == "ada"
    assert table.post("host", "/v1/players/zed/key")[0] == 404


@pytest.mark.parametrize("bad", [{}, {"id": "Ada"}, {"id": 7}, {"id": "ada"}, {"id": "ben "}])
def test_a_bad_id_cannot_join(table, bad):
    assert table.post("host", "/v1/players", bad)[0] == 409
    assert len(table.get("host", "/v1/players")[1]["players"]) == 2


def test_keys_are_kept_beside_the_save_and_never_in_it(tmp_path):
    save = tmp_path / "world.json"
    with serving("shared_town", save=save, token=HOST) as client:
        table = Table(client)
        table.act("ada", "buy", good="food", qty=3)
    beside = tmp_path / "world.json.keys"
    for key in table.keys.values():
        assert key not in save.read_text() and key not in beside.read_text()
    assert "ada" in json.loads(beside.read_text())["players"]
    with serving("shared_town", save=save, token=HOST) as client:
        table.client = client
        assert table.get("ada", "/v1/player")[1]["goods"] == {"food": 3}
        table.post("host", "/v1/restart")
        assert table.get("ada", "/v1/player")[0] == 401  # everybody joins again
        assert table.get("host", "/v1/players")[1]["players"] == []
    assert json.loads(beside.read_text())["players"] == {}


def test_keys_from_a_lost_world_open_nothing(tmp_path):
    save = tmp_path / "world.json"
    with serving("shared_town", save=save, token=HOST) as client:
        table = Table(client)
    save.unlink()
    with serving("shared_town", save=save, token=HOST) as client:
        table.client = client
        assert table.get("ada", "/v1/world")[0] == 401
        assert table.post("host", "/v1/players", {"id": "ada"})[0] == 200
        assert table.get("ada", "/v1/world")[0] == 401


@pytest.mark.parametrize(
    "text",
    [
        "",
        "[]",
        "{}",
        '{"format": "questless-keys/1", "players": 3}',
        '{"format": "questless-keys/1", "players": {"ada": "é"}}',
    ],
)
def test_a_damaged_key_file_is_explained(tmp_path, text):
    save = tmp_path / "world.json"
    config = load_scenario(bundled.find_scenario("shared_town"))
    Game(config, save=save).join("ada")
    (tmp_path / "world.json.keys").write_text(text, encoding="utf-8")
    with pytest.raises(ConfigError, match="new key"):
        Game(config, save=save)


def test_a_key_that_cannot_be_saved_changes_nothing(tmp_path, capsys):
    """Otherwise a leaked key that was replaced would work again after the next start."""
    save = tmp_path / "world.json"
    game = Game(load_scenario(bundled.find_scenario("shared_town")), save=save)
    old = game.join("ada")["key"]
    blocked = tmp_path / "world.json.keys.part"
    blocked.mkdir()
    for call in (lambda: game.new_key("ada"), game.restart):
        with pytest.raises(ApiError, match="couldn't be saved"):
            call()
    assert game.owner(old) == "ada" and "could not save" in capsys.readouterr().err
    blocked.rmdir()
    new = game.new_key("ada")["key"]
    assert (game.owner(old), game.owner(new)) == (None, "ada")


# --- what a player's key can't do ----------------------------------------------------------------


def test_a_player_cannot_reach_anything_the_host_does(table):
    before = table.get("host", "/v1/world")[1]
    for path, body in (
        ("/v1/step", {"days": 1}),
        ("/v1/restart", {}),
        ("/v1/players", {"id": "cy"}),
        ("/v1/players/ben/key", {}),
        ("/v1/players/ada/key", {}),
        ("/v1/step?as=ada", {"days": 1}),
        ("/v1/ready?as=ben", {}),
    ):
        assert table.post("ada", path, body)[0] == 403, path
    for path in ASK:
        joined = "&" if "?" in path else "?"
        assert table.get("ada", f"{path}{joined}as=ben")[0] == 403, path
        assert table.get("ada", f"{path}{joined}as=ada")[0] == 200, path
    buy = {"action": "buy", "args": {"good": "food", "qty": 1}}
    assert table.post("ada", "/v1/actions?as=ben", buy)[0] == 403
    for args in ({"good": "food", "qty": 1, "player": "ben"}, {"player": "ben"}):
        assert table.act("ada", "buy", **args)[0] == 400
    shock = {"effect": "site_output", "site": "farms", "factor": 0.5, "duration": 5, "name": "x"}
    tries = {"join": {"player_id": "cy"}, "shock": shock, "change_rule": {"proposal": "P-0001"}}
    tries["wagon_in"] = {"house": "a-b", "load": {"food": 9}}
    tries["wagon_out"] = {"house": "a-b", "buy": {"food": 9}}
    tries["fund"] = {"coin": 9}
    tries["set_off"] = {"to": "a", "load": {"coin": 9}}
    tries["arrive"] = {"origin": "a", "load": {"coin": 9}}
    tries |= {"fall_quiet": {}, "wake": {}}
    tries["pass_power"] = {"to": "keeper", "keeper": "ada"}
    tries |= {"check_in": {"today": "2032-01-01"}, "call_off_end": {"today": "2032-01-01"}}
    tries["announce_end"] = {"last": "2033-01-01", "why": "x", "today": "2032-01-01"}
    tries["hand_over"] = {"keeper": "ada", "why": "x", "today": "2032-01-01"}
    for action in ("pause_link", "close_link", "settle_link"):
        tries[action] = {"partner": "valley", "why": "x"}
    tries["open_link"] = {"partner": "valley", "goods": ["food"]}
    tries |= {"resume_link": {"partner": "valley"}, "trust_link": {"partner": "valley"}}
    tries |= {"take_stock": {}, "hear_link": {"partner": "valley", "letter": {}}}
    named = {
        "job_news": {"who": "ada", "ran_out": 0, "elsewhere": 0},
        "copy_taken": {"who": "ada", "today": "2032-01-01"},
        "unlock": {"who": "ada", "why": "x"},
    }
    assert {*tries, *named} == HOST_ONLY
    for action, args in named.items():
        sent = {"action": action, "args": args}
        assert table.post("ada", "/v1/actions", sent)[0] in (400, 409), action
    for action, args in tries.items():
        assert table.act("ada", action, **args)[0] in (400, 409), action
    ask = {"rule": "town.market_tax", "value": 0.1, "why": "To pay the guards."}
    assert table.act("ada", "propose_rule", by="ben", **ask)[0] == 409
    assert table.get("host", "/v1/world")[1] == before


def test_nobody_can_see_what_somebody_else_ordered(table):
    """Every answer Ben can get is the same before and after Ada's order, but for the time."""
    table.post("host", "/v1/step", {"days": 16})
    before = {path: table.get("ben", path) for path in ASK}  # Ada hasn't done anything today
    assert all(status == 200 for status, _ in before.values())
    status, _ = table.act("ada", "caravan", good="food", qty=13)
    assert status == 200
    assert {path: table.get("ben", path) for path in ASK} == before
    kinds = [e["type"] for e in table.get("ada", "/v1/events")[1]["events"]]
    assert "caravan.ordered" in kinds
    told = table.get("host", "/v1/events")[1]["events"]
    assert len(told) == len(before["/v1/events"][1]["events"]) + 1


def test_events_and_their_count_agree_for_each_key(table):
    table.act("ada", "buy", good="food", qty=1)
    table.act("ben", "caravan", good="food", qty=2)
    table.post("host", "/v1/step", {"days": 3})
    for who in ("ada", "ben", "host"):
        events = table.get(who, "/v1/events")[1]["events"]
        assert [e["seq"] for e in events] == list(range(1, len(events) + 1))
        assert table.get(who, "/v1/world")[1]["last_event"] == len(events)
        assert table.get(who, "/v1/events?since=3")[1]["events"] == events[3:]


def test_the_list_of_players_does_not_say_who_voted(table):
    ask = {"rule": "town.market_tax", "value": 0.1, "why": "To pay the guards."}
    vote = table.act("ada", "propose_rule", **ask)[1]["result"]
    table.post("host", "/v1/step")
    before = table.get("ben", "/v1/players")
    assert table.act("ada", "vote", proposal=vote, yes=False)[0] == 200
    assert table.get("ben", "/v1/players") == before
    assert table.get("host", "/v1/players")[1]["players"][0]["last_seen"] == 1


# --- playing -------------------------------------------------------------------------------------


def test_the_host_can_play_for_somebody(table):
    buy = {"action": "buy", "args": {"good": "food", "qty": 2}}
    assert table.post("host", "/v1/actions?as=ada", buy)[1]["player"]["goods"] == {"food": 2}
    assert table.get("host", "/v1/player?as=ada")[1]["goods"] == {"food": 2}
    for path in ("/v1/player", "/v1/agenda"):
        status, answer = table.get("host", path)
        assert status == 400 and "?as=" in answer["error"]["message"]
    for path in ASK:  # a mistake in the game's own server must not turn into the host's view
        joined = "&" if "?" in path else "?"
        assert table.get("host", f"{path}{joined}as=")[0] == 400, path
        assert table.get("host", f"{path}{joined}as=zed")[0] == 404, path
    shock = {"effect": "site_output", "site": "farms", "factor": 0.5, "duration": 5, "name": "x"}
    assert table.post("host", "/v1/actions?as=", {"action": "shock", "args": shock})[0] == 400
    assert table.post("host", "/v1/actions", buy)[0] == 409
    assert table.post("host", "/v1/ready")[0] == 400


def test_a_job_shows_who_took_it(table):
    while not table.post("host", "/v1/step")[1]["posted"]:
        pass
    job = table.get("ben", "/v1/contracts?status=open")[1]["contracts"][0]
    assert job["taken_by"] is None
    assert table.act("ada", "accept", contract_id=job["id"])[0] == 200
    assert table.get("ben", f"/v1/contracts/{job['id']}")[1]["taken_by"] == "ada"
    assert table.act("ben", "accept", contract_id=job["id"])[0] == 409


def test_votes_are_cast_in_the_players_own_name(table):
    ask = {"rule": "town.market_tax", "value": 0.1, "why": "To pay the guards."}
    status, asked = table.act("ada", "propose_rule", **ask)
    assert status == 200
    assert table.act("ben", "vote", proposal=asked["result"], yes=False)[0] == 200
    (seen,) = table.get("ada", "/v1/steering")[1]["proposals"]
    assert (seen["by"], seen["no"]) == ("ada", 1)
    assert "votes" not in seen  # how each of them voted is theirs


def test_a_served_world_is_the_same_world(tmp_path):
    save = tmp_path / "world.json"
    with serving("shared_town", save=save, token=HOST) as client:
        table = Table(client)
        table.act("ada", "buy", good="food", qty=3)
        table.post("ben", "/v1/ready")
        table.post("host", "/v1/step", {"days": 2})
    sim = Simulation.from_scenario("shared_town")
    ada, ben = sim.join("ada"), sim.join("ben")
    ada.buy("food", 3)
    sim.step(2)
    assert Simulation.load(save).world.state_hash() == sim.world.state_hash()
    assert ben.player()["coin"] == sim.config.player_wallet


# --- when a day ends -----------------------------------------------------------------------------


def test_the_day_waits_for_everyone_who_is_here():
    game, clock = waiting_game()
    game.act("buy", {"good": "food", "qty": 1}, "ada")
    assert game.done("ben") == {"day": 0, "waiting_for": ["ada"]}
    assert game.done("ada") == {"day": 1, "waiting_for": ["ada", "ben"]}
    assert not any(p["ready"] for p in game.players())


def test_somebody_who_goes_quiet_stops_holding_the_others_up():
    game, clock = waiting_game()
    game.act("buy", {"good": "food", "qty": 1}, "ada")
    game.done("ben")
    clock.t += 9 * 60
    game.end_day_if_done()
    assert game.sim.day == 0
    clock.t += 2 * 60
    game.world("ada")  # only looking doesn't count
    game.end_day_if_done()
    assert game.sim.day == 1


def test_acting_again_takes_back_being_done():
    game, _ = waiting_game()
    game.act("buy", {"good": "food", "qty": 1}, "ada")
    game.done("ben")
    game.act("buy", {"good": "food", "qty": 1}, "ben")
    assert game.done("ada") == {"day": 0, "waiting_for": ["ben"]}


def test_a_restart_that_fails_keeps_everybody_in(tmp_path):
    save = tmp_path / "world.json"
    game = Game(load_scenario(bundled.find_scenario("shared_town")), save=save)
    key = game.join("ada")["key"]
    (tmp_path / "world.json.old").mkdir()
    with pytest.raises(OSError):
        game.restart()
    assert game.owner(key) == "ada" and "ada" in game.sim.world.players


def test_asking_twice_does_not_skip_a_day():
    game, _ = waiting_game(names=("ada",))
    assert game.done("ada", 0)["day"] == 1
    with pytest.raises(ApiError, match="it's day 1"):
        game.done("ada", 0)
    for odd in ("1", 1.0, True):
        with pytest.raises(ApiError):
            game.done("ada", odd)
    assert game.sim.day == 1


def test_after_a_break_everyone_gets_time_to_come_back(tmp_path):
    save = tmp_path / "world.json"
    config = load_scenario(bundled.find_scenario("shared_town"))
    game = Game(config, save=save)
    game.join("ada")
    game.join("ben")
    clock = Clock()
    game = Game(config, save=save, when_ready=600, now=clock)
    assert game.done("ada") == {"day": 0, "waiting_for": ["ben"]}
    clock.t += 601
    game.end_day_if_done()
    assert game.sim.day == 1


def test_an_empty_world_waits():
    game, clock = waiting_game()
    clock.t += 10**6
    game.end_day_if_done()
    assert game.sim.day == 0


def test_the_server_ends_the_day_for_somebody_who_left():
    """The same, with the server's own timer."""
    config = load_scenario(bundled.find_scenario("shared_town"))
    game = Game(config, when_ready=0.5)
    game.join("ada")
    game.join("ben")
    server = Server(game, port=0, token=HOST)
    try:
        game.act("buy", {"good": "food", "qty": 1}, "ada")
        game.done("ben")
        deadline = time.monotonic() + 10
        while game.sim.day == 0:
            assert time.monotonic() < deadline
            time.sleep(0.02)
    finally:
        server.server_close()


def test_saying_done_keeps_a_post():
    """A judge with no cases has nothing to decide, but is there."""
    config = load_scenario(bundled.find_scenario("shared_town"))
    game = Game(config)
    game.join("ada")
    game.join("ben")
    game.act("take_post", {"institution_id": "court"}, "ada")
    game.act("take_post", {"institution_id": "university"}, "ben")
    for _ in range(config.players.idle_post_days + 2):
        for _ in range(3):
            game.done("ada")
        game.step()
    posts = {p["id"]: p["post"] for p in game.players()}
    assert posts == {"ada": "court", "ben": None}
    said = [a for a in game.sim.world.actions if a["action"] == "ready"]
    assert len(said) == config.players.idle_post_days + 1  # once a day; taking the post was day 0


def test_waiting_needs_several_players_and_no_clock():
    solo = load_scenario(bundled.find_scenario("baseline"))
    with pytest.raises(ConfigError):
        Game(solo, when_ready=60)
    with pytest.raises(ConfigError):
        Game(load_scenario(bundled.find_scenario("shared_town")), when_ready=60, clock=60)


def test_a_solo_world_has_none_of_this():
    game = Game(load_scenario(bundled.find_scenario("baseline")))
    for method, path in (("GET", "/v1/players"), ("POST", "/v1/players"), ("POST", "/v1/ready")):
        with pytest.raises(ApiError):
            respond(game, method, path)
    assert "you" not in respond(game, "GET", "/v1/world?as=ada")
    assert "id" not in respond(game, "GET", "/v1/player?as=ada")

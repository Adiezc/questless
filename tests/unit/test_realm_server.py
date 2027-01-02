# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""``questless serve`` with a realm: several towns, and several players in them."""

import json
from datetime import timedelta

import pytest

from questless import ark, bundled, persistence, promise
from questless.api import UnknownIdError
from questless.cli import main
from questless.realm import Realm, load_realm
from questless.server import ApiError, Game, RealmGame, host
from tests.unit.test_server import serving
from tests.unit.test_shared_server import ASK, HOST, Clock, Table, bearer

TOWNS = ["anvil", "harrow", "stonepit"]


def config(name="shared_valleys"):
    return load_realm(bundled.find_realm(name))


@pytest.fixture
def table():
    with serving("shared_valleys", token=HOST) as client:
        yield Table(client)


def to_stonepit(table, who="ada", **body):
    status, left = table.post(who, "/v1/travel", {"to": "stonepit", **body})
    assert status == 200, left
    table.post("host", "/v1/step", {"days": left["arrives"] - left["day"]})
    return left


# --- playing in several towns ----------------------------------------------------------------


def test_the_map(table):
    status, seen = table.get("ada", "/v1/realm")
    assert status == 200 and seen["you"] == "ada" and seen["start"] == "harrow"
    assert sorted(t["id"] for t in seen["towns"]) == TOWNS
    assert all(road["open"] is True and road["days"] > 0 for road in seen["roads"])
    assert seen["journey"]["town"] == "harrow"
    assert seen["players"] == [{"id": "ada", "ready": False}, {"id": "ben", "ready": False}]
    assert table.get("host", "/v1/realm")[1]["players"][0]["town"] == "harrow"


def test_a_player_plays_where_they_are(table):
    assert table.act("ada", "buy", good="food", qty=5)[0] == 200
    assert table.get("ada", "/v1/world")[1]["town"] == "harrow"
    left = to_stonepit(table, goods={"food": 3}, coin=100)
    assert left["journey"]["to"] == "stonepit"
    here = table.get("ada", "/v1/player")[1]
    assert (here["town"], here["goods"], here["coin"]) == ("stonepit", {"food": 3}, 100)
    there = table.get("ada", "/v1/player?town=harrow")[1]
    assert (there["town"], there["goods"]) == ("harrow", {"food": 2})
    assert table.act("ada", "buy", good="food", qty=1)[1]["player"]["town"] == "stonepit"


def test_on_the_road_nothing_can_be_done_but_looking_back(table):
    table.post("ada", "/v1/travel", {"to": "stonepit"})
    for answer in (
        table.get("ada", "/v1/world"),
        table.act("ada", "buy", good="food", qty=1),
        table.post("ada", "/v1/travel", {"to": "harrow"}),
    ):
        assert answer[0] == 409 and "on the road" in answer[1]["error"]["message"]
    assert table.get("ada", "/v1/world?town=harrow")[0] == 200
    assert table.get("ada", "/v1/realm")[1]["journey"]["to"] == "stonepit"
    assert table.get("ada", "/v1/events")[0] == 200
    status, refused = table.client.post(
        "/v1/actions?town=harrow",
        {"action": "buy", "args": {"good": "food", "qty": 1}},
        **bearer(table.keys["ada"]),
    )
    assert status == 409 and "on the road" in refused["error"]["message"]


def test_a_town_opens_once_you_have_been_there(table):
    for path in [p for p in ASK if "promise" not in p and "events" not in p]:
        path += ("&" if "?" in path else "?") + "town=stonepit"
        assert table.get("ada", path)[0] == 404, path
    to_stonepit(table)
    assert table.get("ada", "/v1/world?town=stonepit")[0] == 200
    assert table.get("ben", "/v1/world?town=stonepit")[0] == 404
    assert table.get("ada", "/v1/world?town=nowhere")[0] == 404


def test_the_host_says_which_town(table):
    status, refused = table.get("host", "/v1/world")
    assert status == 400 and "?town=" in refused["error"]["message"]
    assert table.get("host", "/v1/contracts?town=anvil")[0] == 200
    assert table.get("host", "/v1/player?as=ada")[1]["town"] == "harrow"
    assert table.get("host", "/v1/people?town=stonepit")[1]["people"]


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"to": 5},
        {"to": []},
        {"to": "harrow"},
        {"to": "nowhere"},
        {"to": "stonepit", "goods": "food"},
        {"to": "stonepit", "goods": {"food": 1}},
        {"to": "stonepit", "goods": {"food": -1}},
        {"to": "stonepit", "goods": {"food": True}},
        {"to": "stonepit", "goods": {"coin": 5}},
        {"to": "stonepit", "coin": 10**9},
        {"to": "stonepit", "coin": -1},
        {"to": "stonepit", "coin": "all"},
        {"to": "stonepit", "player": "ben"},
    ],
)
def test_a_refused_journey_changes_nothing(body):
    game = host(config())
    game.join("ada")
    before = game.whole.state_hash(), len(game.whole.actions)
    with pytest.raises((ApiError, UnknownIdError)):
        game.travel("ada", body)
    assert (game.whole.state_hash(), len(game.whole.actions)) == before


def test_moving_wagons_and_people_is_the_engines_own(table):
    for action in ("set_off", "arrive", "send", "receive", "pass_power"):
        for who in ("ada", "host"):
            path = "/v1/actions" + ("?town=harrow" if who == "host" else "")
            assert table.post(who, path, {"action": action, "args": {}})[0] in (400, 403, 404)


def test_one_world_has_no_roads():
    with serving("shared_town", token=HOST) as client:
        table = Table(client)
        assert table.get("ada", "/v1/realm")[0] == 404
        assert table.post("ada", "/v1/travel", {"to": "x"})[0] == 404
        assert "town" not in table.get("ada", "/v1/world")[1]


def test_a_realm_for_one_player_needs_no_keys():
    with serving("three_valleys") as client:
        start = client.get("/v1/realm")[1]
        assert client.get("/v1/world")[1]["town"] == start["start"]
        road = next(r for r in start["roads"] if start["start"] in r["between"])
        to = next(t for t in road["between"] if t != start["start"])
        status, left = client.post("/v1/travel", {"to": to})
        assert status == 200
        posted = client.post("/v1/step", {"days": left["arrives"]})[1]["posted"]
        assert sorted(posted) == sorted(t["id"] for t in start["towns"])
        assert client.get("/v1/player")[1]["town"] == to
        client.post("/v1/restart", {})
        assert client.get("/v1/world")[1]["day"] == 0


# --- what a player may see ----------------------------------------------------------------------


def test_events_come_from_the_towns_you_have_been_to(table):
    table.post("host", "/v1/step", {"days": 2})
    first = table.get("ada", "/v1/events")[1]["events"]
    assert {e["town"] for e in first} == {"harrow"}
    to_stonepit(table)
    later = table.get("ada", "/v1/events")[1]["events"]
    assert later[: len(first)] == first  # numbers never move
    assert [e["seq"] for e in later] == list(range(1, len(later) + 1))
    arrived = min(e["seq"] for e in later if e["town"] == "stonepit")
    assert all(e["day"] >= later[arrived - 1]["day"] for e in later[arrived:])
    assert table.get("ada", "/v1/realm")[1]["last_event"] == len(later)
    assert table.get("ada", "/v1/events?since=5")[1]["events"] == later[5:]
    assert {e["town"] for e in table.get("ben", "/v1/events")[1]["events"]} == {"harrow"}
    assert {e["town"] for e in table.get("host", "/v1/events")[1]["events"]} == set(TOWNS)


def test_a_journey_is_the_travellers_own_business():
    paths = [*ASK, "/v1/realm", "/v1/events"]

    def answers(ada_acts):
        with serving("shared_valleys", token=HOST) as client:
            table = Table(client)
            if ada_acts:
                table.post("ada", "/v1/travel", {"to": "stonepit", "coin": 50})
            out = {p: table.get("ben", p)[1] for p in paths}
        for said in out.values():
            said.pop("run", None)
        return out

    quiet, busy = answers(False), answers(True)
    # That somebody left town is plain to see there. Where to isn't.
    assert [p for p in paths if quiet[p] != busy[p]] == ["/v1/players"]
    assert "stonepit" not in json.dumps(busy["/v1/players"])


@pytest.mark.parametrize("name", ["shared_valleys", "hard_winter", "long_road"])
def test_a_later_event_is_never_dated_earlier(name):
    game = host(config(name))
    who = None
    if game.shared:
        game.join(who := "ada")
    start = game.realm.config.start
    game.place(who).act("caravan", {"good": "food", "qty": 1}, who)  # there when a day begins
    to = next(r.other(start) for r in game.realm.config.routes if start in r.between)
    game.travel(who, {"to": to})
    game.advance(40)
    events = game.events(0, who)["events"]
    assert "caravan.arrived" in {e["type"] for e in events}
    assert [e["day"] for e in events] == sorted(e["day"] for e in events)
    again = Realm.from_save(game.realm.to_save(), follow=True)
    assert again.events(player=who) == events


# --- days and saving ----------------------------------------------------------------------------


def test_the_day_waits_for_people_on_the_road_too():
    clock = Clock()
    game = host(config(), when_ready=600, now=clock)
    game.join("ada")
    game.join("ben")
    game.travel("ada", {"to": "stonepit"})
    assert game.done("ben")["waiting_for"] == ["ada"]
    game.done("ada")
    assert game.day == 1


def test_a_realm_is_kept_and_goes_on(tmp_path, capsys):
    save = tmp_path / "realm.json"
    with serving("shared_valleys", save=save, token=HOST) as client:
        table = Table(client)
        table.act("ada", "buy", good="food", qty=3)
        to_stonepit(table, goods={"food": 1})
        table.post("ben", "/v1/travel", {"to": "anvil"})
        events = table.get("ada", "/v1/events")[1]["events"]
        whole = table.get("host", "/v1/events")[1]["events"]
        running = persistence.read_save(save)
        assert running["tick"] == client.server.game.day  # each change was written as it happened
        assert Realm.from_save(running).state_hash() == client.server.game.whole.state_hash()
        # A killed server leaves the newest changes in the running file, and `run` reads those too.
        day = client.server.game.day
        assert day > 0 and json.loads(save.read_text())["tick"] == 0
        assert main(["run", str(save), "--brief", "--days", "1"]) == 0
        assert f"It is day {day + 1} now." in capsys.readouterr().out
    with serving("shared_valleys", save=save, token=HOST) as client:
        table.client = client
        assert table.get("ada", "/v1/player")[1]["town"] == "stonepit"
        assert table.get("ben", "/v1/realm")[1]["journey"]["to"] == "anvil"
        assert table.get("ada", "/v1/events")[1]["events"] == events
        assert table.get("host", "/v1/events")[1]["events"] == whole
    assert main(["replay", str(save)]) == 0
    capsys.readouterr()


def test_the_right_game_for_each_save(tmp_path):
    save = tmp_path / "realm.json"
    Realm(config()).save(save)
    game = host(None, save=save)
    assert isinstance(game, RealmGame) and game.config == config()
    assert type(host(None, save=_one_town(tmp_path))) is Game


def _one_town(tmp_path):
    from questless import Simulation

    return Simulation.from_scenario("shared_town").save(tmp_path / "town.json")


# --- the promise --------------------------------------------------------------------------------


@pytest.fixture
def lasting(tmp_path):
    with serving("lasting_valleys", save=tmp_path / "realm.json", token=HOST) as client:
        yield Table(client)


def download(table, who):
    status, _, body = table.client.raw("GET", "/v1/ark", headers=bearer(table.keys[who]))
    return status, body


def test_players_take_their_realm_home(lasting, tmp_path):
    to_stonepit(lasting)
    seal = lasting.get("ada", "/v1/promise")[1]["seal"]
    assert seal.startswith(f"{lasting.client.server.game.day}:")
    assert lasting.get("ada", "/v1/ark")[0] == 403
    lasting.post("host", "/v1/step", {"days": 3})
    last = str(promise.today() + timedelta(days=100))
    end = {"last": last, "why": "The studio is closing."}
    assert lasting.post("host", "/v1/promise/end", end)[0] == 200
    news = lasting.get("ada", "/v1/events")[1]["events"][-1]
    assert news["type"] == "world.closing" and news["town"] is None
    assert lasting.get("ben", "/v1/world")[1]["closes"] == news["data"]["last"]

    copy = tmp_path / "copy.ark"
    then = lasting.client.server.game.whole.state_hash()  # that she took one is recorded after
    status, data = download(lasting, "ada")
    assert status == 200
    copy.write_bytes(data)
    checked = ark.check(copy)
    assert checked.world.state_hash() == then
    assert checked.seal_matches(seal)
    assert not checked.seal_matches(seal[:-1] + ("0" if seal[-1] != "0" else "1"))
    assert checked.whose(lasting.keys["ada"]) == "ada"
    ark.drill(copy)

    folder = tmp_path / "ours"
    last = str(promise.today() + timedelta(days=101))
    ark.open_ark(copy, folder, keeper="Ada", today=last)
    game = host(None, save=folder / ark.WORLD)
    assert game.whole.standing.keepers[-1].who == "Ada"
    assert game.owner(lasting.keys["ben"]) == "ben"  # their old keys open their places
    game.close()


def test_another_history_does_not_fit_the_seal(lasting, tmp_path):
    to_stonepit(lasting)
    game = lasting.client.server.game
    seal = lasting.get("ada", "/v1/promise")[1]["seal"]
    other = Realm(config("lasting_valleys"))
    other.act("check_in", today=str(promise.today()))
    other.join("ada")
    other.join("ben")
    other.step(game.day)
    assert game.seal_key.fits(other)
    assert promise.seal_matches(game.whole, seal, game.seal_key)
    assert not promise.seal_matches(other, seal, game.seal_key)


def test_a_seal_key_belongs_to_its_realm():
    realm = Realm(config("lasting_valleys"))
    key = promise.SealKey.new(realm)
    assert key.fits(realm) and not key.fits(Realm(config()))
    one = promise.SealKey(key.key, {"name": "x"})
    assert not one.fits(realm)


def test_who_is_asked_first_joins_on_purpose(lasting):
    assert lasting.post("host", "/v1/players", {"id": "mira"})[0] == 409
    status, joined = lasting.post("host", "/v1/players", {"id": "mira", "with_role": True})
    assert status == 200
    lasting.keys["mira"] = joined["key"]
    assert download(lasting, "mira")[0] == 200


def test_a_silent_host(lasting):
    game = lasting.client.server.game
    game.today = lambda: promise.today() + timedelta(days=60)
    assert download(lasting, "ada")[0] == 200


def test_the_command_runs_a_realm(tmp_path, monkeypatch, capsys):
    from questless import server

    monkeypatch.setattr(server.Server, "serve_forever", lambda self: None)
    save = tmp_path / "realm.json"
    assert main(["serve", "lasting_valleys", "--port", "0", "--save", str(save)]) == 0
    assert "Lasting Valleys is running, on day 0." in capsys.readouterr().out
    assert main(["serve", "--port", "0", "--save", str(save)]) == 0
    assert "Lasting Valleys is running" in capsys.readouterr().out

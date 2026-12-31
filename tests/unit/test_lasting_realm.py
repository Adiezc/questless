# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""A realm of several towns that outlives whoever runs it: one promise and one ark for them all."""

import copy
import json
import os
import subprocess
import sys
import urllib.request
import zipfile
from datetime import date

import pytest

from questless import Realm, ark, persistence, promise
from questless.bundled import find_realm
from questless.cli import main
from questless.config import ConfigError
from questless.persistence import ReplayMismatch, replay
from questless.player import ActionError
from questless.realm import load_realm, parse_realm, realm_dict
from tests.unit.test_ark import rewrite

DAY = "2032-01-01"
STUDIO = {"studio": {"who": ["harbour_games"]}}
STORY = {
    "budget": 20,
    "refill": 0.1,
    "most_saved": 30,
    "at_once": 2,
    "pressures": {
        "hard_winter": {
            "name": "Hard winter",
            "effect": "site_output",
            "site": "farms",
            "factor": 0.4,
            "days": [10, 30],
        }
    },
}
VOTE = {"vote": {"voting_days": 5}}


@pytest.fixture(scope="module")
def data():
    return realm_dict(load_realm(find_realm("lasting_valleys")))


def changed(data, promised=None, steering=None):
    """The example, with some of its promise and the steering of some towns changed."""
    out = copy.deepcopy(data)
    out["promise"] |= promised or {}
    for town, table in (steering or {}).items():
        out["towns"][town]["world"] |= {"steering": table, "story": STORY}
    return Realm(parse_realm(out))


@pytest.fixture
def realm(data):
    """Two players and a little history, one of them on the road."""
    made = changed(data)
    made.act("check_in", today=DAY)
    ada, _ = made.join("ada"), made.join("ben")
    made.step(3)
    ada.town().buy("food", 2)
    ada.travel("stonepit", {"food": 2})
    made.step()
    return made


@pytest.fixture
def one(realm, tmp_path):
    return ark.make(realm.save(tmp_path / "s" / "realm.json"), tmp_path / "one.ark").path


def test_a_promise_covers_the_whole_realm(data, realm):
    assert parse_realm(realm_dict(realm.config)) == realm.config
    said = realm.promise(date(2032, 1, 2))
    assert said["id"] == promise.promise_id(realm.config.promise)
    assert "Harbour Games promises at least 90 days" in said["text"][0]
    assert "Your key opens your place in a copy too" in " ".join(said["text"])
    with pytest.raises(ActionError, match="2032-03-31 at the soonest"):
        realm.act("announce_end", last="2032-02-01", why="Money", today=DAY)
    assert not realm.may_copy("ada", date(2032, 1, 2))
    realm.act("announce_end", last="2032-04-01", why="Money", today=DAY)
    assert realm.may_copy("ada", date(2032, 1, 2))
    realm.act("call_off_end", today=DAY)
    assert not realm.may_copy("ada", date(2032, 1, 2))
    assert realm.may_copy("ada", date(2032, 3, 1))  # silent for too long


def test_what_was_promised_is_in_the_save_and_the_hash(realm, tmp_path):
    before = realm.state_hash()
    realm.act("announce_end", last="2032-04-01", why="Money", today=DAY)
    assert realm.state_hash() != before
    again = Realm.load(realm.save(tmp_path / "r.json"))
    assert again.state_hash() == realm.state_hash() and again.standing == realm.standing
    saved = realm.to_save()
    saved["actions"][-1]["args"]["last"] = "2032-05-01"
    with pytest.raises(ReplayMismatch):
        Realm.from_save(saved)


def test_a_refused_step_changes_nothing(realm):
    before, done = realm.state_hash(), len(realm.actions)
    for action, args in {
        "hand_over": {"keeper": "mira", "why": "Now", "today": DAY},
        "announce_end": {"last": "never", "why": "x", "today": DAY},
        "call_off_end": {"today": DAY},
        "buy": {"good": "food", "qty": 1},
        "wagon_in": {"house": "x", "load": {}},
    }.items():
        with pytest.raises(ActionError):
            realm.act(action, **args)
    with pytest.raises(ActionError):  # it's the realm's, not a town's
        realm.town("harrow").act("check_in", today=DAY)
    with pytest.raises(ActionError):
        realm.town("harrow").act("pass_power", to="keeper", keeper="ada")
    assert (realm.state_hash(), len(realm.actions)) == (before, done)


def test_a_realm_that_promised_nothing_is_as_it_was(data):
    plain = Realm(parse_realm({k: v for k, v in data.items() if k != "promise"}))
    assert plain.promise()["promise"] is None
    assert "promise" not in realm_dict(plain.config)
    with pytest.raises(ActionError, match="made no promise"):
        plain.act("check_in", today=DAY)


def test_whoever_takes_over_steers_every_town_that_is_steered(data):
    realm = changed(data, steering={"harrow": STUDIO, "anvil": STUDIO})
    realm.act("check_in", today=DAY)
    realm.step(2)
    realm.act("hand_over", keeper="mira", why="They asked", today="2032-05-01")
    for town in ("harrow", "anvil"):
        assert realm.town(town).world.config.steering.studio.who == ("mira",)
        assert realm.town(town).world.original.steering.studio.who == ("harbour_games",)
    assert realm.town("stonepit").world.config.steering is None
    realm.step(2)
    # The realm replays from its save, and a town still replays from its own log.
    assert Realm.from_save(realm.to_save()).state_hash() == realm.state_hash()
    world = realm.town("harrow").world
    alone = replay(world.original, world.actions, until=world.tick)
    assert alone.state_hash() == world.state_hash()
    assert alone.config.steering == world.config.steering


def test_power_can_only_pass_to_players_who_vote_in_every_town(data):
    to_players = {"power_passes_to": "players"}
    both = STUDIO | VOTE
    with pytest.raises(ConfigError, match="can only steer stonepit"):
        changed(data, to_players, {"harrow": both, "anvil": both})
    realm = changed(data, to_players, dict.fromkeys(("harrow", "stonepit", "anvil"), both))
    realm.act("check_in", today=DAY)
    realm.act("hand_over", keeper="mira", why="Silence", today="2032-05-01")
    for town in realm.towns.values():
        assert town.world.config.steering.studio is None and town.world.config.steering.vote


def test_a_town_cannot_make_its_own_promise(data):
    out = copy.deepcopy(data)
    out["towns"]["anvil"]["world"]["promise"] = out["promise"]
    with pytest.raises(ConfigError, match="belongs in the realm file"):
        parse_realm(out)


def test_a_successors_name_is_given_on_purpose(data):
    realm = changed(data)
    with pytest.raises(ActionError, match="sign of life before anybody joins"):
        realm.join("ada")
    realm.act("check_in", today=DAY)
    before = realm.state_hash()
    with pytest.raises(ActionError, match="set with_role"):
        realm.join("mira")
    assert realm.state_hash() == before and not realm.players
    realm.join("mira", with_role=True)
    realm.join("ada")
    assert realm.may_copy("mira", date(2032, 1, 2)) and not realm.may_copy("ada", date(2032, 1, 2))
    assert Realm.from_save(realm.to_save()).state_hash() == realm.state_hash()


# --- arks ---------------------------------------------------------------------------------------


def test_an_ark_holds_every_town_and_the_people_on_the_road(realm, one):
    checked = ark.check(one)
    assert checked.world.state_hash() == realm.state_hash()
    assert set(checked.world.towns) == {"harrow", "stonepit", "anvil"}
    assert checked.world.seat("ada").here is None  # still on the way to Stonepit
    assert checked.ark.name == "Lasting Valleys" and checked.ark.manifest["players"] == 2
    assert any("keys of 2 of its 2" in note for note in checked.notes)
    ark.drill(one)


def test_somebody_carries_a_realm_on(realm, one, tmp_path):
    how = {"keeper": "mira", "why": "The studio closed."}
    with pytest.raises(ActionError, match="sign of life"):
        ark.open_ark(one, tmp_path / "x", today="2032-01-20", **how)
    assert not (tmp_path / "x").exists()
    ark.open_ark(one, tmp_path / "x", today="2032-03-01", **how)
    theirs = Realm.load(tmp_path / "x" / "world.json")
    (keeper,) = theirs.standing.keepers
    assert keeper.who == "mira" and keeper.origin == realm.state_hash()
    assert theirs.promise(date(2032, 3, 2))["text"][0].startswith("mira promises")
    # It goes on with only what is in the folder.
    ran = subprocess.Popen(
        [sys.executable, "-I", str(tmp_path / "x" / "play.py"), "--port", "0"],
        stdout=subprocess.PIPE,
        text=True,
        cwd=tmp_path,
        env={**os.environ, "QUESTLESS_TOKEN": "the-host"},
    )
    with ran:
        try:
            url = next(line.split()[-1] for line in ran.stdout if "For code:" in line)
            step = urllib.request.Request(
                url.replace("realm", "step"),
                b'{"days": 2}',
                {"Authorization": "Bearer the-host", "Content-Type": "application/json"},
            )
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            with opener.open(step, timeout=60) as answer:
                assert json.load(answer)["day"] == 6
        finally:
            ran.terminate()
    later = Realm.load(tmp_path / "x" / "world.json")
    theirs.step(2)
    assert later.state_hash() == theirs.state_hash() and later.seat("ada").here == "stonepit"
    # And their copy can become an ark in turn, with its game.
    (tmp_path / "x" / "game").mkdir()
    (tmp_path / "x" / "game" / "index.html").write_text("<html>")
    two = ark.make(tmp_path / "x" / "world.json", tmp_path / "two.ark", game=tmp_path / "x")
    assert "game/game/index.html" in two.manifest["files"]
    assert not any("world.json" in f for f in two.manifest["files"] if f.startswith("game/"))
    assert [k.who for k in ark.check(two.path).world.standing.keepers] == ["mira"]


def test_a_changed_realm_is_refused(one):
    with zipfile.ZipFile(one) as inside:
        save = json.loads(inside.read(ark.WORLD))
        keys = json.loads(inside.read(ark.KEYS))
    good = one.read_bytes()
    bought = next(a for a in save["actions"] if a["action"] == "buy")
    bought["args"]["qty"] = 3
    rewrite(one, {ark.WORLD: json.dumps(save).encode()})
    with pytest.raises(ReplayMismatch):
        ark.check(one)
    one.write_bytes(good)
    keys["seal"] = {"key": "0" * 64, "founding": {}}  # for another world
    rewrite(one, {ark.KEYS: json.dumps(keys).encode()})
    with pytest.raises(ark.ArkError, match="seal key"):
        ark.check(one)


def test_an_address_in_any_town_is_pointed_out(data, tmp_path):
    out = copy.deepcopy(data)
    out["towns"]["anvil"]["world"]["scenario"]["description"] = "Write to smith@example.org"
    save = Realm(parse_realm(out)).save(tmp_path / "r.json")
    made = ark.make(save, tmp_path / "r.ark")
    assert any("email address" in note for note in ark.check(made.path).notes)


@pytest.mark.parametrize("most", ["MOST_TOWNS", "MOST_ROADS", "MOST_MEMORY"])
def test_a_crowded_realm_is_refused_before_it_is_built(one, tmp_path, monkeypatch, capsys, most):
    monkeypatch.setattr(ark, most, 1)
    save, two = str(tmp_path / "s" / "realm.json"), str(tmp_path / "two.ark")
    assert main(["ark", "make", save, "--out", two]) == 0
    assert "takes --large" in capsys.readouterr().out
    assert ark.check(one, large=True)

    def build(*args):
        raise AssertionError("it was built")

    monkeypatch.setattr(ark, "_from_save", build)
    with pytest.raises(ark.ArkError, match="--large"):
        ark.check(one)


def test_a_crowd_takes_memory_whatever_it_owns(data):
    many = copy.deepcopy(data)
    town = many["towns"]["harrow"]
    town["world"]["professions"]["farmer"]["count"] = 1000
    many["towns"] = {f"t{i}": town for i in range(100)}
    with pytest.raises(ark.ArkError, match="GB of memory.*--large"):
        ark._plausible({"realm": many, "tick": 60, "actions": []}, large=False)


def test_the_read_me_says_their_keys_still_work(one):
    with zipfile.ZipFile(one) as inside:
        assert "keys.json lets their old keys" in inside.read(ark.README).decode()


# --- the command line ---------------------------------------------------------------------------


def test_the_commands(one, realm, tmp_path, capsys):
    save = tmp_path / "s" / "realm.json"
    assert main(["promise", "lasting_valleys"]) == 0
    assert "Harbour Games promises" in capsys.readouterr().out
    assert main(["ark", "make", str(save), "--out", str(tmp_path / "two.ark")]) == 0
    assert main(["ark", "check", str(one)]) == 0
    out = capsys.readouterr().out
    assert "whole, and its history adds up" in out and "(--seal)" in out
    assert main(["ark", "drill", str(one)]) == 0
    assert main(["ark", "open", str(one), str(tmp_path / "y"), "--practice"]) == 0
    assert "Run it: python" in capsys.readouterr().out


def test_a_saved_realm_runs_on(realm, tmp_path, capsys):
    save = str(realm.save(tmp_path / "r.json"))
    assert main(["run", save, "--brief"]) == 0
    assert "day 5 now. Not saved" in capsys.readouterr().out
    assert Realm.load(save).day == 4
    assert main(["run", save, "--brief", "--days", "3", "--save", save]) == 0
    realm.step(3)
    assert Realm.load(save).state_hash() == realm.state_hash()
    assert main(["run", save, "--seed", "3"]) == 2
    assert main(["promise", save]) == 0
    broken = persistence.read_save(tmp_path / "r.json") | {"state_hash": "0" * 64}
    (tmp_path / "r.json").write_text(json.dumps(broken))
    assert main(["run", save]) == 1

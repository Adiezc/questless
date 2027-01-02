# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""The wilds: towns of a realm that are made when somebody first gets near (docs/REALMS.md)."""

import copy
import dataclasses
import json

import pytest

from questless import Realm, Simulation, ark, cli
from questless.api import UnknownIdError
from questless.bundled import realms
from questless.config import ConfigError
from questless.player import ActionError
from questless.realm import load_realm, parse_realm, realm_dict, with_seed
from questless.wilds import MOST, lay_out
from tests.unit.test_server import serving

LISTED = {"harrow", "stonepit", "anvil"}
FIRST = [("northlea", "mine"), ("silverhaven", "mine"), ("coldlea", "farms")]
FIRST_ROADS = [
    ("harrow", "northlea", 2),
    ("northlea", "silverhaven", 2),
    ("northlea", "coldlea", 1),
]


@pytest.fixture(scope="module")
def data():
    return realm_dict(load_realm(realms()["open_country"]))


def country(data, towns=30, *, quiet=None, **more):
    out = copy.deepcopy(data)
    out["wilds"] |= {"towns": towns, **more}
    return out | {"quiet": quiet or {"after": 120, "near": 1}}


def first_road(realm):
    """The town of the wilds beside the listed ones."""
    return next(t for r in realm._routes_of("harrow") for t in r.between if t in realm.config.wild)


def go(realm, to, **who):
    arrives = realm.travel(to, **who)
    realm.step(arrives - realm.day)


def further(realm, been):
    """A town of the wilds beside the player's that they haven't seen."""
    ahead = {r.other(realm.here) for r in realm._routes_of(realm.here)}
    return min((ahead & realm.config.wild) - set(been))


def test_every_town_can_be_reached_and_has_its_own_name(data):
    cfg = parse_realm(country(data, 2_000))
    beside = {t: set() for t in cfg.towns}
    for r in cfg.routes:
        beside[r.between[0]].add(r.between[1])
        beside[r.between[1]].add(r.between[0])
        if not LISTED.issuperset(r.between):
            assert 1 <= r.days <= 3 and r.carries == 60
    seen = edge = {"harrow"}
    while edge:
        edge = {t for e in edge for t in beside[e]} - seen
        seen = seen | edge
    assert len(seen) == len(cfg.towns) == 2_003
    assert len({c.name for c in cfg.towns.values()}) == 2_003
    assert len({r.id for r in cfg.routes}) == len(cfg.routes)
    assert max(len(b) for b in beside.values()) <= 5


def test_the_seed_lays_out_the_wilds_and_more_towns_leave_the_near_ones_alone(data):
    wilds = parse_realm(country(data, 300)).wilds
    near, roads = lay_out(wilds, 1, LISTED)
    more, more_roads = lay_out(dataclasses.replace(wilds, towns=900), 1, LISTED)
    assert more[:300] == near and more_roads[: len(roads)] == roads
    assert lay_out(wilds, 2, LISTED)[0] != near
    # Python's random numbers and this layout must stay as they are, or saves stop loading.
    assert [(p.id, p.kind) for p in near[:3]] == FIRST
    assert roads[:3] == FIRST_ROADS


def test_kinds_are_as_common_as_their_shares(data):
    places, _ = lay_out(parse_realm(country(data, 3_000)).wilds, 5, LISTED)
    count = {k: sum(p.kind == k for p in places) for k in ("farms", "market", "mine")}
    assert count["farms"] / 3_000 == pytest.approx(4 / 9, abs=0.03)
    assert count["mine"] / 3_000 == pytest.approx(2 / 9, abs=0.03)


def test_names_never_clash(data):
    few = country(data, 50, starts=["Har", "St. X".replace(". ", "-")], ends=["row", ""])
    cfg = parse_realm(few)
    assert len(cfg.towns) == 53 and cfg.towns["harrow"].name == "Harrow"
    assert "harrow_2" in cfg.towns and cfg.towns["harrow_2"].name == "Harrow 2"


def test_what_the_file_says_survives_a_round_trip_and_a_new_seed(data):
    cfg = parse_realm(country(data, 40, loops=0.0, days=[2, 2], starts=["Zed"], ends=["a", "b"]))
    assert parse_realm(json.loads(json.dumps(realm_dict(cfg)))) == cfg
    assert set(realm_dict(cfg)["towns"]) == LISTED, "a save keeps the settings, not the towns"
    other = with_seed(cfg, 7)
    assert len(other.towns) == len(cfg.towns) and other.wild != cfg.wild
    assert with_seed(other, cfg.seed) == cfg


def test_towns_are_made_only_when_somebody_is_near(data):
    realm = Realm(parse_realm(country(data)))
    assert set(realm.towns) == LISTED
    first = first_road(realm)
    with pytest.raises(UnknownIdError, match="nobody has been near"):
        realm.town(first)
    realm.step(3)
    assert set(realm.towns) == LISTED | {first}, "one road from the player"
    assert realm.unseen == realm.summary()["unseen"] == 29
    go(realm, first)
    around = {r.other(first) for r in realm._routes_of(first)}
    assert set(realm.towns) == LISTED | {first} | around
    assert realm.town(first).player()["coin"] > 0
    assert all(t.day == realm.day for t in realm.towns.values())


def test_a_town_has_a_past_that_nothing_else_changes(data):
    """It is the same whoever got there by whatever way, if it's on the same day."""
    straight, round_about = (Realm(parse_realm(country(data))) for _ in range(2))
    first = first_road(straight)
    go(round_about, "anvil")
    round_about.town("anvil").buy("food", 3)
    go(round_about, "harrow")
    straight.step(round_about.day)
    for realm in (straight, round_about):
        go(realm, first)
    assert straight.day == round_about.day
    new = {r.other(first) for r in straight._routes_of(first)} - {"harrow"}
    for town_id in new:  # made the day the journey began
        a, b = (r._new_town(town_id) for r in (straight, round_about))
        while a.day < straight.day:
            Simulation.step(a), Simulation.step(b)
        assert a.world.state_hash() == b.world.state_hash()
    third = min(new)
    mine, yours = (Realm(parse_realm(country(data))) for _ in range(2))
    mine.step(20), yours.step(5)
    go(yours, "stonepit")
    yours.step(20 - yours.day)
    for realm in (mine, yours):
        realm._make(third)
    assert mine.town(third).world.state_hash() == yours.town(third).world.state_hash()


def test_a_long_past_is_by_habit_but_ends_in_full(data):
    realm = Realm(parse_realm(country(data, quiet={"after": 35, "near": 0})))
    realm.step(100)
    assert set(realm.towns) == LISTED
    first = first_road(realm)
    realm._make(first)
    days = realm.town(first).world.stats
    assert len(days) == 100
    assert not any(d.quiet for d in days[:35]) and not any(d.quiet for d in days[70:])
    assert all(d.quiet for d in days[35:70])
    realm.town(first).world.ledger.check_conservation()


def test_a_new_town_tells_its_past_but_not_each_day(data):
    realm = Realm(parse_realm(country(data, quiet={"after": 35, "near": 0})))
    realm.step(100)
    first = first_road(realm)
    before = realm.events()
    go(realm, first)
    after = realm.events()
    assert after[: len(before)] == before, "numbers never change"
    ended = [e["day"] for e in after if e["town"] == first and e["type"] == "day.ended"]
    assert ended and min(ended) >= 100
    assert Realm.from_save(realm.to_save(), follow=True).events() == after


def test_roads_open_when_both_ends_are_there(data):
    realm = Realm(parse_realm(country(data)))
    first = first_road(realm)
    realm.step(40)
    used = {s.route for s in realm.shipments}
    assert any(first in r for r in used)
    made = set(realm.towns)
    assert all({s.origin, s.to} <= made for s in realm.shipments)


def test_a_realm_with_wilds_replays_from_its_save(data, tmp_path):
    realm = Realm(parse_realm(country(data)))
    been = [first_road(realm)]
    realm.step(10)
    go(realm, been[0])
    been.append(further(realm, been))
    go(realm, been[1])
    realm.town(been[1]).buy("food", 2)
    realm.step(5)
    again = Realm.load(realm.save(tmp_path / "r.json"))
    assert again.state_hash() == realm.state_hash() and set(again.towns) == set(realm.towns)
    assert [e["seq"] for e in again.events()] == [e["seq"] for e in realm.events()]


def test_quests_in_a_town_of_the_wilds_can_be_checked_alone(data):
    realm = Realm(parse_realm(country(data, 9, quiet={"after": 120, "near": 20})))
    posted = realm.step(90)
    found = [(t, c.id) for t, c in realm.contracts() if t in realm.config.wild]
    assert found, "near is wide, so all nine are there"
    assert all(c in posted[t] for t, c in found)
    town, quest = found[0]
    assert realm.town(town).verify(quest) == []


def test_the_quests_open_in_a_new_town_are_reported(data):
    realm = Realm(parse_realm(country(data, 9, quiet={"after": 120, "near": 0})))
    realm.step(90)
    wide = dataclasses.replace(realm.config.quiet, near=20)
    realm.config = dataclasses.replace(realm.config, quiet=wide)
    posted = realm.step()
    assert set(posted) == LISTED | realm.config.wild
    there = {t: [c.id for c in realm.town(t).contracts("open")] for t in realm.config.wild}
    assert any(there.values()) and there == {t: posted[t] for t in there}


def test_a_journey_to_nowhere_changes_nothing(data):
    realm = Realm(parse_realm(country(data)))
    far = next(t for t in realm.config.wild if t != first_road(realm))
    before = realm.state_hash()
    with pytest.raises(ActionError, match="no road leads"):
        realm.travel(far)
    with pytest.raises(UnknownIdError, match="unknown town"):
        realm.travel("nowhere")
    with pytest.raises(ActionError, match="both towns know"):
        realm.travel(first_road(realm), {"moon_cheese": 1})
    assert realm.state_hash() == before


def test_a_map_shows_what_each_player_knows(data):
    shared = country(data) | {"players": {"places": 3, "buy_share_each": 0.1}}
    realm = Realm(parse_realm(shared))
    realm.join("ada"), realm.join("ben")
    first = first_road(realm)
    assert realm.known("ada") == realm.known() == LISTED | {first}
    go(realm, first, player="ada")
    around = {r.other(first) for r in realm._routes_of(first)}
    assert realm.known("ada") == LISTED | {first} | around
    assert realm.known("ben") == LISTED | {first}, "where Ada went is her business"
    assert realm.known() > realm.known("ada"), "whoever runs it sees past the towns made"


def test_nobody_learns_from_an_answer_where_others_went(data):
    shared = country(data) | {"players": {"places": 3, "buy_share_each": 0.1}}
    realm = Realm(parse_realm(shared))
    realm.join("ada"), realm.join("ben")
    first = first_road(realm)
    further_on = min({r.other(first) for r in realm._routes_of(first)} - LISTED)

    def asked():
        with pytest.raises(UnknownIdError) as refused:
            realm.seat("ben").town(further_on)
        return str(refused.value)

    before = asked()
    go(realm, first, player="ada")
    assert further_on in realm.towns and asked() == before == f"'ben' hasn't been to {further_on}"
    again = Realm.from_save(json.loads(json.dumps(realm.to_save())))
    assert again.state_hash() == realm.state_hash(), "and it replays with several players"


def test_towns_made_on_one_day_come_in_a_fixed_order(data):
    realm = Realm(parse_realm(country(data, quiet={"after": 120, "near": 20})))
    realm.step()
    new = [t for t in realm.towns if t in realm.config.wild]
    assert len(new) == 30 and new == sorted(new)


def test_the_server_sends_the_known_part_of_the_map():
    with serving("open_country") as client:
        seen = client.get("/v1/realm")[1]
        ids = {t["id"] for t in seen["towns"]}
        assert len(ids) == 4 and seen["unknown"] == 4_996
        assert all(ids.issuperset(r["between"]) for r in seen["roads"]) and len(seen["roads"]) == 4
        new = (ids - LISTED).pop()
        assert client.get(f"/v1/world?town={new}")[0] == 404
        arrives = client.post("/v1/travel", {"to": new})[1]["arrives"]
        assert new in client.post("/v1/step", {"days": arrives})[1]["posted"]
        assert client.get("/v1/world")[1]["town"] == new
        assert len(client.get("/v1/realm")[1]["towns"]) > 4


def test_the_command_line_says_how_many_are_unseen(capsys):
    assert cli.main(["run", "open_country", "--days", "2", "--brief"]) == 0
    assert "other 4,996 towns" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"towns": 0}, "wilds.towns"),
        ({"towns": MOST + 1}, "at most 100,000"),
        ({"towns": True}, "wilds.towns"),
        ({"beside": "nowhere"}, "wilds.beside"),
        ({"kinds": {}}, "at least one"),
        ({"kinds": {"Bad Id": {}}}, "wilds.kinds"),
        ({"days": [3, 1]}, "shortest comes first"),
        ({"days": [0, 1]}, "wilds.days"),
        ({"days": 2}, "wilds.days"),
        ({"loops": 2}, "wilds.loops"),
        ({"starts": []}, "wilds.starts"),
        ({"starts": ["9th"]}, "starting with a letter"),
        ({"ends": ["a:b"]}, "wilds.ends"),
        ({"wat": 1}, "unknown keys"),
    ],
)
def test_mistakes_in_the_wilds_are_explained(data, change, message):
    with pytest.raises(ConfigError, match=message):
        parse_realm(country(data, **change))


def test_a_share_too_large_to_roll_is_refused(data):
    out = country(data)
    out["wilds"]["kinds"]["mine"]["share"] = 10**400
    with pytest.raises(ConfigError, match="wilds.kinds.mine.share: must be at most"):
        parse_realm(out)


def test_wilds_need_quiet_and_towns_that_can_be(data):
    with pytest.raises(ConfigError, match="needs a .quiet. table"):
        parse_realm({k: v for k, v in country(data).items() if k != "quiet"})
    out = country(data)
    out["wilds"]["kinds"]["mine"]["world"] |= {
        "claims": {"enabled": True},
        "mobility": {"enabled": False},
    }
    with pytest.raises(ConfigError, match="wilds.kinds.mine: it has institutions, claims"):
        parse_realm(out)


def test_a_copy_of_a_realm_with_wilds_counts_the_towns_somebody_can_have_seen(data, monkeypatch):
    save = Realm(parse_realm(country(data, 5_000))).to_save()
    assert ark._crowded(save) is None
    trips = [{"tick": 0, "action": "travel", "args": {"to": f"t{i}"}} for i in range(2_000)]
    assert "GB of memory" in ark._crowded(save | {"actions": trips})
    assert ark._crowded(save | {"actions": trips[:2] * 1_000}) is None, "the same two places"
    save["realm"]["quiet"]["near"] = 100
    assert "GB of memory" in ark._crowded(save)
    save["realm"]["quiet"]["near"] = 0
    monkeypatch.setattr(ark, "MOST_MEMORY", 60 * 1024**2)
    assert ark._crowded(save) is None
    save["realm"]["wilds"]["towns"] = 20_000
    assert ark._crowded(save) is not None, "towns take room before anybody sees them"


def test_a_copy_of_a_realm_with_wilds_opens(data, tmp_path):
    realm = Realm(parse_realm(country(data)))
    go(realm, first_road(realm))
    made = ark.make(realm.save(tmp_path / "r.json"), tmp_path / "r.ark")
    assert ark.check(made.path).world.state_hash() == realm.state_hash()

# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""Towns that stop when nobody has been near for long, and catch up later (docs/REALMS.md)."""

import json
from collections import Counter

import pytest

from questless import Realm
from questless.bundled import realms
from questless.config import ConfigError
from questless.player import ActionError
from questless.realm import Cause, load_realm, parse_realm, realm_dict
from questless.sim.entities import trader_account
from questless.sim.ledger import Asset
from tests.unit.test_realm import everything

ROAD = ("saltmere", "ferry", "anvil", "stonepit")


@pytest.fixture(scope="module")
def data():
    """The Long Road, where a town is quiet after 31 days and asleep after 35."""
    return realm_dict(load_realm(realms()["long_road"])) | {
        "quiet": {"after": 31, "near": 0, "asleep": 35}
    }


@pytest.fixture(scope="module")
def order(data):
    """The towns from one end of the road to the other."""
    along, left = ["saltmere"], [r["between"] for r in data["routes"]]
    while ahead := [r for r in left if along[-1] in r]:
        left.remove(ahead[0])
        along.append(next(t for t in ahead[0] if t != along[-1]))
    assert len(along) == 8
    return along


def go(realm, to, **who):
    arrives = realm.travel(to, **who)
    realm.step(arrives - realm.day)


def test_far_towns_stop_and_near_ones_do_not(data, order):
    realm = Realm(parse_realm(data))
    realm.step(50)
    assert set(realm.asleep) == set(order[2:]), "one road beyond what the player sees stays quiet"
    assert realm.town(order[1]).world.quiet and realm.town(order[1]).day == 50
    for town_id, asleep in realm.asleep.items():
        assert asleep.since == 35 and realm.town(town_id).day == 35
    sent = [s for s in realm.shipments if s.left > 35]
    assert all({s.origin, s.to} <= set(order[:2]) for s in sent)


def test_it_catches_up_and_nothing_is_lost(data, order):
    realm = Realm(parse_realm(data))
    realm.step(34)
    before = everything(realm)["coin"]
    realm.step(20)
    waiting = [s for s in realm.on_the_road if s.to in realm.asleep]
    assert waiting, "wagons that were under way"
    assert everything(realm)["coin"] == before
    go(realm, order[1])
    far = order[2]
    assert far not in realm.asleep and realm.slept[-1][0] == far
    town = realm.town(far)
    assert town.day == realm.day and len(town.world.stats) == realm.day
    assert all(s.to != far or s.arrives > realm.day for s in realm.on_the_road)
    came = {
        a["tick"] for a in town.world.actions if a["action"] == "wagon_in" and a["args"]["load"]
    }
    assert {s.arrives for s in waiting if s.to == far} <= came, "on the day they were due"
    assert everything(realm)["coin"] == before
    for s in waiting:
        if s.to == far:
            assert town.world.ledger.balance(trader_account(s.route), Asset.COIN) >= 0


def test_reading_a_sleeping_town_changes_nothing(data, order):
    realm, other = (Realm(parse_realm(data)) for _ in range(2))
    realm.step(45), other.step(45)
    far = order[5]
    assert "world" not in realm.town(far).__dict__, "packed away"
    here = realm.town(far)
    assert here.prices() == realm.prices()[far] and here.world.ledger.totals()
    assert here.events()
    assert realm.summary()["towns"][far]["asleep_since"] == 35
    realm.contracts(), realm.player(), realm.check()
    assert realm.state_hash() == other.state_hash()
    realm.step(15), other.step(15)
    assert "world" not in realm.town(far).__dict__, "and put away again"
    for r in (realm, other):
        for town_id in order[1:5]:
            go(r, town_id)
    assert realm.state_hash() == other.state_hash()


def test_nobody_can_act_on_a_sleeping_town(data, order):
    realm = Realm(parse_realm(data | {"players": {"places": 2, "buy_share_each": 0.1}}))
    realm.step(40)
    before = realm.state_hash()
    with pytest.raises(ActionError, match="asleep"):
        realm.town(order[4]).act(
            "shock", name="Flood", effect="site_output", factor=0.5, duration=3
        )
    assert realm.state_hash() == before


def test_a_realm_with_sleeping_towns_replays_from_its_save(data, order):
    realm = Realm(parse_realm(data))
    realm.step(42)
    for town_id in order[1:4]:
        go(realm, town_id)
    realm.step(36)
    assert realm.slept and realm.asleep
    again = Realm.from_save(json.loads(json.dumps(realm.to_save())), follow=True)
    assert again.asleep == realm.asleep and again.slept == realm.slept
    assert again.events() == realm.events()
    assert parse_realm(realm_dict(realm.config)) == realm.config


def test_events_are_in_order_and_each_day_is_told_once(data, order):
    realm = Realm(parse_realm(data))
    realm.follow()
    realm.step(50)
    before = realm.events()
    go(realm, order[1])
    after = realm.events()
    assert after[: len(before)] == before
    assert [e["seq"] for e in after] == list(range(1, len(after) + 1))
    days = Counter(e["day"] for e in after if (e["town"], e["type"]) == (order[2], "day.ended"))
    assert max(days.values()) == 1 and not set(days) & set(range(37, 50))


def test_what_players_left_in_a_sleeping_town_is_remembered(data, order):
    realm = Realm(parse_realm(data | {"players": {"places": 2, "buy_share_each": 0.1}}))
    realm.join("ada"), realm.join("ben")
    for town_id in order[1:4]:
        go(realm, town_id, player="ada")
    realm.seat("ada").town().buy("food", 1)
    for town_id in reversed(order[:3]):
        realm.travel(town_id, coin=10, player="ada")
        realm.step(4)
    left = realm.player("ada")["elsewhere"]
    realm.step(40)
    assert order[3] in realm.asleep
    assert realm.player("ada")["elsewhere"] == left and left[order[3]]["food"] == 1
    assert realm._visitors(order[3]) == ["ada"]
    assert realm.seat("ada").town(order[3]).player()["goods"] == {"food": 1}
    for town_id in order[1:4]:
        go(realm, town_id, player="ada")
    assert realm.seat("ada").town().player()["goods"]["food"] == 1


def test_goods_on_order_keep_a_town_from_sleeping(data, order):
    realm = Realm(parse_realm(data))
    go(realm, order[1])
    realm.step(33)
    world = realm.town(order[3]).world
    world.pending_caravans.append((99, "food", 1, None))
    realm.step(6)
    assert order[3] not in realm.asleep and order[4] in realm.asleep


def test_a_quest_says_that_the_town_it_relied_on_came_to_rest(data, order):
    realm = Realm.from_file(parse_realm(data), seed=6)
    realm.step(45)
    to, origin = order[1], order[2]
    used = Asset("tools")
    assert realm.sent(origin, to, used, 34, 14)
    found = realm._upstream(to, used, 36, 42, frozenset({to}), set())
    texts = [c.text for c in found if isinstance(c, Cause)]
    name = realm.config.towns[origin].name
    assert f"Day 35: {name} came to rest, with nobody near it." in texts
    assert realm._slept_since(origin, 34) is None
    go(realm, to)
    assert (
        realm._slept_since(origin, 42) == 35 and realm._slept_since(origin, realm.day + 9) is None
    )


@pytest.mark.parametrize("asleep", [0, 31, 10, True, "x"])
def test_asleep_comes_after_quiet(data, asleep):
    with pytest.raises(ConfigError, match="quiet.asleep"):
        parse_realm(data | {"quiet": {"after": 31, "asleep": asleep}})

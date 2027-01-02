# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""Realms: several towns that trade by road (docs/REALMS.md)."""

import copy
import dataclasses
import json
from collections import Counter

import pytest

from questless import Realm, Simulation, cli
from questless.api import UnknownIdError
from questless.bundled import realms
from questless.config import ConfigError, load_scenario, to_dict
from questless.contracts.causes import _imports_fell, _in_full, _Walk
from questless.contracts.model import Status
from questless.contracts.provenance import measure
from questless.metrics import timeseries
from questless.persistence import ReplayMismatch, replay
from questless.player import ActionError, apply_action
from questless.realm import FundConfig, Shipment, load_realm, parse_realm, realm_dict, with_seed
from questless.sim.entities import TOWN, trader_account
from questless.sim.ledger import Asset, ConservationError
from questless.sim.market import in_yards
from tests.conftest import SCENARIOS

THREE = SCENARIOS / "realms" / "three_valleys.toml"


@pytest.fixture(scope="module")
def data():
    return realm_dict(load_realm(THREE))


def changed(data, **tables):
    """A realm from the example with some of its tables replaced."""
    out = copy.deepcopy(data) | tables
    return parse_realm({k: v for k, v in out.items() if v is not None})


def road(a="harrow", b="stonepit", days=2, carries=60):
    return {"between": [a, b], "days": days, "carries": carries}


def snow(start=10, duration=20, factor=0.0):
    return {
        "name": "Snow",
        "between": ["stonepit", "harrow"],
        "start": start,
        "duration": duration,
        "factor": factor,
    }


def everything(realm):
    """All there is of each asset, in the towns and on the road."""
    held = Counter()
    for town in realm.towns.values():
        held.update({str(a): q for a, q in town.world.ledger.totals().items()})
    for s in realm.on_the_road:
        held.update(s.load)
    return held


@pytest.mark.parametrize("name", sorted(realms()))
def test_nothing_appears_or_vanishes_between_towns(name):
    realm = Realm.from_file(name)
    before = everything(realm)
    listed = set(realm.towns)
    realm.step(60)
    for new in realm.towns.keys() - listed:  # of the wilds, made since with what it began with
        ledger = realm._new_town(new).world.ledger
        before.update({str(a): q for a, q in ledger.totals().items()})
    after = everything(realm)
    assert after["coin"] == before["coin"]
    for good in set(after) - {"coin"}:
        made = sum(s.produced[Asset(good)] for t in realm.towns.values() for s in t.world.stats)
        flows = [t.world.ledger.flows() for t in realm.towns.values()]
        used = sum(f["consumed"].get(Asset(good), 0) for f in flows)
        assert after[good] == before[good] + made - used
    assert realm.shipments, "the roads were used"


def test_the_check_notices_goods_that_no_town_sent():
    realm = Realm.from_file(THREE)
    realm.step(5)
    ledger = realm.town("anvil").world.ledger
    ledger.arrive(TOWN, Asset.COIN, 1, tick=5, reason="forged")
    with pytest.raises(ConservationError, match="coin"):
        realm.check()


def test_the_check_notices_coin_slipped_into_a_town():
    realm = Realm.from_file(THREE)
    realm.town("anvil").world.ledger._balances[TOWN][Asset.COIN] += 50
    with pytest.raises(ConservationError, match="coin"):
        realm.check()


def test_the_same_realm_twice_and_from_a_save(tmp_path):
    first, second = Realm.from_file(THREE), Realm.from_file(THREE)
    for realm in (first, second):
        realm.step(8)
        realm.town("harrow").buy("food", 5)
        realm.step(20)
        realm.town("harrow").caravan("food", 2)
        realm.town("harrow").shock("site_output", 0.5, 10, "Blight", site="farms")
        realm.step(12)
    assert first.state_hash() == second.state_hash()
    again = Realm.load(first.save(tmp_path / "realm.json"))
    assert again.state_hash() == first.state_hash()
    assert again.actions == first.actions and len(again.actions) == 3
    again.step(5)
    first.step(5)
    assert again.state_hash() == first.state_hash()


def test_a_changed_save_is_noticed():
    realm = Realm.from_file(THREE)
    realm.step(5)
    save = json.loads(json.dumps(realm.to_save()))
    save["realm"]["trade"]["coin"] = 500
    with pytest.raises(ReplayMismatch):
        Realm.from_save(save)
    with pytest.raises(ValueError, match="not a questless-realm"):
        Realm.from_save({"format": "questless-save/1"})


def test_seed_changes_every_town_and_survives_a_save(data):
    a, b = Realm.from_file(THREE), Realm.from_file(THREE, seed=7)
    names = [{n.name for n in r.town("anvil").world.npcs.values()} for r in (a, b)]
    assert names[0] != names[1]
    assert Realm.from_save(b.to_save()).state_hash() == b.state_hash()


def test_a_config_given_another_seed_still_loads_from_its_save():
    cfg = load_realm(THREE)
    realm, same = Realm(dataclasses.replace(cfg, seed=7)), Realm(with_seed(cfg, 7))
    realm.step(2)
    same.step(2)
    assert Realm.from_save(realm.to_save()).state_hash() == realm.state_hash()
    assert realm.state_hash() == same.state_hash()


def test_unsold_goods_in_the_yards_bring_the_price_down():
    prices = []
    for stock in (0, 500):
        realm = Realm.from_file(THREE)
        realm.step(3)
        world = realm.town("anvil").world
        world.ledger.arrive(trader_account("harrow-anvil"), Asset.FOOD, stock, tick=3, reason="x")
        world.step()
        prices.append(world.prices[Asset.FOOD])
    assert prices[1] < prices[0]


def test_somebody_waiting_a_week_for_a_tool_still_needs_one_tool():
    realm = Realm.from_file(THREE)
    realm.step(7)
    world = realm.town("anvil").world
    for s in world.stats:
        for good in (Asset.TOOLS, Asset.FOOD):
            s.consumed[good], s.unmet[good] = 0, 4
    for house in world.config.traders:
        me = trader_account(house)
        for good, qty in world.ledger.holdings(me).items():
            world.ledger.leave(me, good, qty, tick=7, reason="x")
    realm.on_the_road.clear()
    assert realm._wanted("anvil", Asset.TOOLS) == 4
    assert realm._wanted("anvil", Asset.FOOD) == 4 * realm.config.trade.stock_days


def test_what_the_file_says_survives_a_round_trip(data):
    cfg = changed(data, shocks=[snow()], trade={"coin": 100, "margin": 0.3})
    assert parse_realm(json.loads(json.dumps(realm_dict(cfg)))) == cfg


def test_a_town_rolls_the_same_dice_whatever_its_neighbours(data):
    two = copy.deepcopy(data["towns"])
    del two["stonepit"]
    alone = changed(data, routes=[], common_fund=None)
    fewer = changed(data, towns=two, routes=[], common_fund=None)
    a, b = Realm(alone), Realm(fewer)
    a.step(10)
    b.step(10)
    assert a.town("anvil").world.state_hash() == b.town("anvil").world.state_hash()


def test_trade_brings_prices_together_and_feeds_the_mining_town(data):
    trading, apart = Realm(changed(data)), Realm(changed(data, routes=[], common_fund=None))
    trading.step(120)
    apart.step(120)

    def hungry(realm):
        return sum(s.hungry_npcs for s in realm.town("stonepit").world.stats)

    def gap(realm):
        ore = [p["iron_ore"] for p in realm.prices().values()]
        return max(ore) - min(ore)

    assert hungry(trading) < hungry(apart) / 2
    assert gap(trading) < gap(apart)


def test_wagons_take_their_time_and_carry_no_more_than_the_road_allows(data):
    realm = Realm(changed(data, routes=[road(days=3, carries=25)], common_fund=None))
    realm.step(40)
    sent = Counter()
    for s in realm.shipments:
        assert s.arrives == s.left + 3
        units = sum(q for a, q in s.load.items() if a != "coin")
        assert units <= 25
        sent[s.origin, s.left] += 1
    assert set(sent.values()) == {1}, "one wagon each way a day"
    assert max(sum(q for a, q in s.load.items() if a != "coin") for s in realm.shipments) == 25


def test_a_closed_road_sends_nothing_but_wagons_on_it_arrive(data):
    realm = Realm(changed(data, routes=[road()], shocks=[snow(10, 20)], common_fund=None))
    realm.step(10)
    assert any(s.arrives > 10 for s in realm.on_the_road)
    realm.step(5)
    assert not realm.on_the_road
    realm.step(25)
    days = {s.left for s in realm.shipments}
    assert not days & set(range(10, 30))
    assert days & set(range(30, 40)), "it opens again"


def test_a_house_buys_only_a_share_of_what_people_can_spare(data):
    realm = Realm(changed(data, trade={"buy_share": 0.0}))
    realm.step(20)
    assert not [s for s in realm.shipments if set(s.load) != {"coin"}]


def test_towns_trade_only_goods_both_know(data):
    towns = copy.deepcopy(data["towns"])
    towns["stonepit"] = {"world": to_dict(load_scenario(SCENARIOS / "station.toml"))}
    realm = Realm(changed(data, towns=towns, routes=[road()], common_fund=None))
    realm.step(15)
    assert not realm.shipments


def test_quests_in_a_trading_town_are_still_checked_from_its_own_log():
    realm = Realm.from_file(THREE)
    realm.step(80)
    checked = [p for town in realm.towns.values() for p in town.audit().values()]
    assert checked and not any(checked)
    for town in realm.towns.values():
        twin = replay(town.world.original, town.world.actions, town.world.tick)
        assert twin.state_hash() == town.world.state_hash()


def test_events_follow_a_town_from_the_start_or_later():
    early, late = Realm.from_file(THREE), Realm.from_file(THREE)
    early.town("harrow").events()
    for realm in (early, late):
        realm.step(12)
        realm.town("harrow").buy("food", 3)
        realm.step(3)
    events = early.town("harrow").events()
    assert events == late.town("harrow").events()
    assert sum(e["type"] == "day.ended" for e in events) == 15
    assert sum(e["type"] == "player.bought" for e in events) == 1


def test_the_player_acts_where_they_are_and_cannot_move_wagons():
    realm = Realm.from_file(THREE)
    realm.step(3)
    home, away = realm.town("harrow"), realm.town("anvil")
    assert home.player()["coin"] > 0 and away.player()["coin"] == 0
    with pytest.raises(ActionError, match="you are in harrow"):
        away.buy("food", 1)
    for action, args in (
        ("wagon_in", {"house": "harrow-anvil", "load": {"food": 9}}),
        ("wagon_out", {"house": "harrow-anvil", "buy": {"food": 9}}),
        ("fund", {"coin": 100}),
        ("set_off", {"to": "anvil", "load": {"coin": 1}}),
        ("arrive", {"origin": "anvil", "load": {"coin": 100}}),
    ):
        with pytest.raises(ActionError, match="only the realm"):
            home.act(action, **args)
    assert not realm.actions
    with pytest.raises(UnknownIdError):
        realm.town("nowhere")


def test_a_town_does_not_move_or_save_without_its_realm(tmp_path):
    realm = Realm.from_file(THREE)
    town = realm.town("harrow")
    for call in (
        town.step,
        lambda: town.save(tmp_path / "x.json"),
        lambda: town.save_snapshot(tmp_path / "x.json"),
        lambda: town.bug_report("x"),
        lambda: town.but_for("C-0001"),
        town.story_effect,
    ):
        with pytest.raises(ActionError):
            call()
    with pytest.raises(ConfigError, match="save or export the whole realm"):
        to_dict(town.world.original)


def test_goods_cannot_arrive_in_a_world_on_its_own():
    sim = Simulation.from_scenario("baseline")
    with pytest.raises(ActionError):
        sim.act("fund", coin=100)
    for action, args in (
        ("wagon_in", {"house": "a-b", "load": {"coin": 9}}),
        ("wagon_out", {"house": "a-b", "buy": {}}),
        ("fund", {"coin": 9}),
    ):
        with pytest.raises(ActionError):
            apply_action(sim.world, action, **args)


def test_the_fund_evens_out_treasuries_a_little_each_week(data):
    towns = copy.deepcopy(data["towns"])
    towns["harrow"]["world"]["town"]["treasury"] = 20_000
    even = Realm(changed(data, towns=towns, routes=[], common_fund={"every": 7, "share": 0.5}))
    apart = Realm(changed(data, towns=towns, routes=[], common_fund=None))
    before = everything(even)["coin"]
    for realm in (even, apart):
        realm.step(7)

    def treasury(realm, town_id):
        return realm.town(town_id).world.ledger.balance(TOWN, Asset.COIN)

    assert treasury(even, "harrow") < treasury(apart, "harrow")
    assert treasury(even, "stonepit") > treasury(apart, "stonepit")
    assert everything(even)["coin"] == before
    assert all(t.audit() is not None for t in even.towns.values())


def test_a_house_that_makes_a_profit_pays_the_haulers(data):
    realm = Realm(changed(data, common_fund=None))
    realm.step(60)
    paid = sum(
        e.qty
        for town in realm.towns.values()
        for e in town.world.ledger.journal
        if e.reason == "road wages"
    )
    assert paid > 0
    for town in realm.towns.values():
        for house in town.world.config.traders:
            assert town.world.ledger.balance(trader_account(house), Asset.COIN) >= 0


@pytest.mark.parametrize(
    ("tables", "message"),
    [
        ({"routes": [road(b="harrow")]}, "two different towns"),
        ({"routes": [road(b="atlantis")]}, "is not one of"),
        ({"routes": [road(), road("stonepit", "harrow")]}, "already have a road"),
        ({"routes": [road(days=0)]}, "must be > 0"),
        ({"routes": [road(carries=-1)]}, "must be >= 0"),
        ({"routes": [road(carries=10**400)]}, "at most 1,000,000"),
        ({"routes": {}}, "expected a list"),
        ({"routes": [road()], "shocks": [snow() | {"between": ["anvil", "harrow"]}]}, "no road"),
        ({"shocks": [snow(factor=1.5)]}, "between 0 and 1"),
        ({"trade": {"speed": 1}}, "unknown keys"),
        ({"trade": {"stock_days": 0}}, "must be > 0"),
        ({"common_fund": {"share": 2}}, "between 0 and 1"),
        ({"towns": {}}, "at least two"),
        ({"realm": {"name": "x", "seed": 1, "days": 1, "start": "atlantis"}}, "is not one of"),
        ({"realm": {"name": 3, "seed": 1, "days": 1}}, "some text"),
    ],
)
def test_mistakes_in_a_realm_file_are_explained(data, tables, message):
    with pytest.raises(ConfigError, match=message):
        changed(data, **tables)


def test_a_shared_world_cannot_be_a_town_yet(data):
    towns = copy.deepcopy(data["towns"])
    towns["anvil"]["world"] = to_dict(load_scenario(SCENARIOS / "shared_town.toml"))
    with pytest.raises(ConfigError, match=r"\[players\] belongs in the realm file"):
        changed(data, towns=towns)


def test_a_town_can_change_its_world_but_not_who_made_it(tmp_path):
    base = SCENARIOS / "baseline.toml"
    text = f"""
[realm]
name = "Pair"
seed = 1
days = 5
[towns.a]
world = "{base}"
[towns.b]
name = "Bee"
world = "{base}"
[towns.b.change.town]
guard_wage = 9
[[routes]]
between = ["a", "b"]
days = 1
carries = 10
"""
    path = tmp_path / "pair.toml"
    path.write_text(text)
    cfg = load_realm(path)
    assert cfg.start == "a" and cfg.fund is None
    assert (cfg.towns["b"].name, cfg.towns["b"].town.guard_wage) == ("Bee", 9)
    assert cfg.towns["a"].town.guard_wage != 9
    path.write_text(text + "[towns.a.change]\ncredits = []\n")
    with pytest.raises(ConfigError, match="credits"):
        load_realm(path)


def test_the_command_line_runs_and_replays_a_realm(tmp_path, capsys):
    save = tmp_path / "r.json"
    assert cli.main(["run", "two_stations", "--days", "20", "--save", str(save)]) == 0
    out = capsys.readouterr().out
    assert "Cryos Station sent Meridian Station" in out and "without oxygen" in out
    assert cli.main(["replay", str(save)]) == 0
    assert "2 towns" in capsys.readouterr().out
    assert cli.main(["run", str(THREE), "--days", "3", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["day"] == 3
    assert cli.main(["run", "two_stations", "--tales"]) == 2
    assert cli.main(["check", str(THREE)]) == 2
    assert "realm of several towns" in capsys.readouterr().err


def test_a_fund_with_nothing_to_even_out_does_nothing(data):
    realm = Realm(dataclasses.replace(changed(data), fund=FundConfig(every=1, share=0.0)))
    realm.step(3)
    assert not any(a["action"] == "fund" for t in realm.towns.values() for a in t.world.actions)


@pytest.fixture(scope="module")
def winter():
    realm = Realm.from_file("hard_winter")
    seen = {}
    for _ in range(120):
        realm.step(1)
        for town_id, c in realm.contracts():
            seen.setdefault((town_id, c.id), realm.causes(town_id, c.id))
    return realm, seen


def test_a_quest_names_the_trouble_in_the_town_that_used_to_send_the_goods(winter):
    realm, seen = winter
    found = [
        (key, causes)
        for key, causes in seen.items()
        if key[0] != "stonepit"
        and any(c.town == "stonepit" and "cave-in" in c.text.lower() for c in causes)
    ]
    assert found
    (town_id, contract_id), causes = found[0]
    lines = realm.explain(town_id, contract_id)
    assert any(line.startswith("Stonepit, Day 40: ") for line in lines)
    kinds = [c.evidence.kind if c.evidence else "road" for c in causes]
    assert "/day from" in realm.town(town_id).summarise(contract_id)
    assert kinds.index("shock") < kinds.index("road") < kinds.index("imports_fell")


def test_a_quest_names_the_closed_road(winter):
    _, seen = winter
    snowed = [causes for causes in seen.values() if any(c.shock for c in causes)]
    assert snowed
    causes = snowed[0]
    at = next(i for i, c in enumerate(causes) if c.shock)
    assert causes[at].text == (
        "Day 80: Snow on the pass: the road between Harrow and Stonepit closed."
    )
    assert "Harrow sent Stonepit 0 food a day" in " ".join(c.text for c in causes[at:])


def test_trouble_after_the_wagon_left_is_not_blamed(data):
    late = {"name": "Late", "effect": "site_output", "site": "mine", "duration": 15, "factor": 0.0}
    out = copy.deepcopy(data)
    out["towns"]["stonepit"]["world"]["shocks"] = [late | {"start": 87}]
    realm = Realm(parse_realm(out))
    realm.step(90)
    causes = realm.causes("harrow", "C-0001")  # short since day 85, asked on day 89
    sent = [c.text for c in causes if c.road == "harrow-stonepit"]
    assert sent and sent[0].startswith("Day 87: Stonepit sent Harrow ")  # two days on the road
    there = [c.evidence for c in causes if c.town == "stonepit"]
    assert there and all(ev.tick == 86 for ev in there)
    assert not any("Late" in c.text or "late" in c.text for c in causes)


def carried(realm, days, load, origin="stonepit", to="harrow"):
    """Pretend these wagons, and no others, have set off."""
    realm.shipments = [Shipment("harrow-stonepit", origin, to, d, d + 2, load) for d in days]


def test_a_closed_road_is_blamed_only_for_goods_that_still_used_it(data):
    realm = Realm(changed(data, routes=[road()], shocks=[snow(40, 10), snow(50, 10)]))
    route, (first, second) = realm.config.routes[0], realm.config.shocks
    tools = Asset("tools")

    def blamed(shock, until):
        return realm._held_up(shock, route, "stonepit", tools, until)

    carried(realm, range(20, 40), {"tools": 3})
    assert blamed(first, 40) and blamed(first, 45)
    assert not blamed(first, 39), "not closed yet"
    assert blamed(second, 55), "the first closure had already stopped them"
    assert not realm._held_up(first, route, "harrow", tools, 45), "never sent that way"
    carried(realm, range(20, 30), {"tools": 3})
    assert not blamed(first, 45), "none had set off for ten days"


@pytest.mark.parametrize(("factor", "blamed"), [(1.0, True), (0.9, True), (0.0, False)])
def test_a_harmless_slowdown_does_not_hide_a_closed_road(data, factor, blamed):
    """The road had wagons in the week before it closed, unless it was closed all along."""
    realm = Realm(changed(data, routes=[road()], shocks=[snow(2, 100, factor), snow(40, 10)]))
    carried(realm, range(20, 40), {"tools": 3})
    route, closure = realm.config.routes[0], realm.config.shocks[1]
    assert realm._held_up(closure, route, "stonepit", Asset("tools"), 45) is blamed


def test_a_neighbour_who_sends_as_much_as_ever_is_not_named(data):
    realm = Realm(changed(data, routes=[road()]))
    realm.step(50)
    tools = Asset("tools")

    def named():
        return realm._upstream("harrow", tools, 40, 49, frozenset({"harrow"}), set())

    carried(realm, range(50), {"tools": 3})
    assert not named()
    carried(realm, range(44), {"tools": 3})
    assert [c.text for c in named() if c.road] == [
        "Day 47: Stonepit sent Harrow 0 tools a day (normal 3)."
    ]


@pytest.mark.parametrize(
    ("unsold", "made", "cited"),
    [(0, 0, True), (9, 0, True), (10, 0, False), (0, 80, True), (0, 100, False)],
)
def test_when_fewer_wagons_count_as_a_cause(data, unsold, made, cited):
    """Not while a usual day's goods wait in the yards, or if the road never brought a tenth."""
    realm = Realm(changed(data))
    realm.step(40)
    world, tools = realm.town("anvil").world, Asset("tools")
    for day, stats in enumerate(world.stats):
        stats.landed[tools] = stats.came_in[tools] = 10 if day <= 35 else 0
        stats.produced[tools] = made
    world.stats[0].came_in[tools] -= unsold
    assert bool(_imports_fell(_Walk(world, 35, 36), tools)) is cited


def test_what_landed_is_what_wagons_brought_and_is_sold_or_in_the_yards():
    realm = Realm.from_file("three_valleys", seed=2)
    realm.step(120)
    for town_id, town in realm.towns.items():
        stats = town.world.stats
        for good in map(Asset, ("food", "tools", "iron_ore")):
            days = [*stats, town.world]  # this morning's wagons count towards the next day
            here = sum(s.landed[good] - s.came_in[good] for s in days)
            assert here == in_yards(town.world, good)
            landed = sum(
                s.load.get(str(good), 0)
                for s in realm.shipments
                if s.to == town_id and s not in realm.on_the_road
            )
            assert sum(s.landed[good] for s in days) == landed
        for c in town.contracts():
            for ev in c.provenance.chain:
                if ev.kind == "imports_fell":
                    good = Asset(ev.subject.removeprefix("market:"))
                    assert ev.value < 0.85 * ev.baseline
                    so_far = stats[: ev.tick + 1]
                    assert sum(s.landed[good] - s.came_in[good] for s in so_far) < ev.baseline


def test_a_shortage_of_goods_by_road_leads_to_a_neighbour(winter):
    _, seen = winter
    fell = [cs for cs in seen.values() if any(c.text.count("came by road") for c in cs)]
    assert fell
    assert all(any(c.road for c in cs) for cs in fell)
    assert all(len(cs) == len(set(cs)) for cs in seen.values()), "nothing is said twice"


def test_causes_read_the_same_later_and_can_be_measured_again(winter):
    realm, seen = winter
    assert all(realm.causes(*key) == causes for key, causes in seen.items())
    for causes in seen.values():
        for c in causes:
            if c.evidence is not None and c.evidence.measure is not None:
                world = realm.town(c.town).world
                assert measure(world, *c.evidence.measure) == c.evidence.value
    for town_id in realm.towns:
        assert not any(realm.town(town_id).audit().values())


def test_looking_for_causes_changes_nothing(winter):
    realm, _ = winter
    quiet = Realm.from_file("hard_winter")
    quiet.step(120)
    assert quiet.state_hash() == realm.state_hash()


def test_a_slowed_road_with_room_to_spare_is_not_blamed(data):
    route = road(carries=1000)
    realm = Realm(changed(data, routes=[route], shocks=[snow(5, 60, factor=0.9)]))
    realm.step(60)
    config = realm.config.routes[0]
    assert not any(
        realm._held_up(realm.config.shocks[0], config, origin, Asset("food"), day)
        for origin in config.between
        for day in range(5, 60)
    )


def test_a_realm_can_extend_another(tmp_path):
    base, winter = load_realm(THREE), load_realm(realms()["hard_winter"])
    assert winter.routes == base.routes
    assert winter.name == "Hard Winter"
    (tmp_path / "a.toml").write_text('[realm]\nextends = "b.toml"\n')
    (tmp_path / "b.toml").write_text('[realm]\nextends = "a.toml"\n')
    with pytest.raises(ConfigError, match="circular"):
        load_realm(tmp_path / "a.toml")
    (tmp_path / "a.toml").write_text("[realm]\nextends = 3\n")
    with pytest.raises(ConfigError, match="path of a file"):
        load_realm(tmp_path / "a.toml")


def test_a_traveller_takes_coin_and_goods_along(tmp_path):
    realm = Realm.from_file(THREE)
    realm.step(5)
    before = everything(realm)
    home, away = realm.town("harrow"), realm.town("stonepit")
    home.buy("food", 12)
    coin = home.player()["coin"]
    assert realm.travel("stonepit", {"food": 9}) == 7  # two days on the road
    assert realm.player() == {
        "town": None,
        "with_you": {"coin": coin, "food": 9},
        "elsewhere": {"harrow": {"food": 3}},
        "to": "stonepit",
        "arrives": 7,
    }
    for town in (home, away):
        with pytest.raises(ActionError, match="on the road to stonepit"):
            town.buy("food", 1)
    with pytest.raises(ActionError, match="already on the road"):
        realm.travel("harrow")
    realm.check()
    halfway = realm.save(tmp_path / "halfway.json")
    assert Realm.load(halfway).player() == realm.player()
    realm.step(1)
    assert realm.here is None
    realm.step(1)
    assert realm.here == "stonepit" and realm.journey is None
    assert away.player()["coin"] == coin and away.player()["goods"] == {"food": 9}
    with pytest.raises(ActionError, match="you are in stonepit"):
        home.buy("food", 1)
    realm.travel("anvil", coin=0)
    realm.step(3)
    assert realm.player()["with_you"] == {}
    assert realm.player()["elsewhere"]["stonepit"]["food"] == 9
    assert everything(realm)["coin"] == before["coin"]
    again = Realm.load(realm.save(tmp_path / "there.json"))
    assert again.state_hash() == realm.state_hash() and again.here == "anvil"
    for town in realm.towns.values():
        assert not any(town.audit().values())
        town._replayed()  # each from its own log, wagons and traveller included


@pytest.mark.parametrize(
    ("args", "message"),
    [
        ({"to": "harrow"}, "no road"),
        ({"to": "stonepit"}, "closed"),
        ({"to": "anvil", "goods": {"food": 21}}, "at most 20"),
        ({"to": "anvil", "goods": {"food": 2}}, "you have 0"),
        ({"to": "anvil", "goods": {"food": 0}}, "above 0"),
        ({"to": "anvil", "goods": {"food": True}}, "above 0"),
        ({"to": "anvil", "goods": {"coin": 5}}, "both towns know"),
        ({"to": "anvil", "goods": {"moonrock": 5}}, "both towns know"),
        ({"to": "anvil", "coin": 10**9}, "you have"),
        ({"to": "anvil", "coin": -1}, "you have"),
        ({"to": "anvil", "goods": ["food"]}, "units by good"),
        ({"to": "anvil", "goods": {1: 2, "food": 1}}, "both towns know"),
        ({"to": ["anvil"]}, "a town's id"),
    ],
)
def test_journeys_that_cannot_be_made_change_nothing(data, args, message):
    realm = Realm(changed(data, shocks=[snow(0, 9)]))
    realm.step(2)
    before = realm.state_hash()
    with pytest.raises(ActionError, match=message):
        realm.travel(**args)
    assert realm.state_hash() == before and not realm.actions


def test_a_road_that_closes_does_not_stop_somebody_already_on_it(data):
    realm = Realm(changed(data, shocks=[snow(3, 9)]))
    realm.step(2)
    realm.travel("stonepit")
    realm.step(2)
    assert realm.here == "stonepit"
    with pytest.raises(ActionError, match="closed"):
        realm.travel("harrow")


def test_events_tell_of_a_journey():
    realm = Realm.from_file(THREE)
    news = [realm.town(t).events() for t in ("harrow", "stonepit")]
    realm.travel("stonepit")
    realm.step(2)
    told = [
        [e["text"] for e in realm.town(t).events()[len(n) :] if e["type"].startswith("player.")]
        for t, n in zip(("harrow", "stonepit"), news, strict=True)
    ]
    assert told == [["The player left for stonepit."], ["The player arrived from harrow."]]


def test_what_a_traveller_can_carry_is_kept_in_a_save(data):
    realm = Realm(changed(data, travel={"carries": 3}))
    realm.town("harrow").buy("food", 4)
    with pytest.raises(ActionError, match="at most 3"):
        realm.travel("stonepit", {"food": 4})
    realm.travel("stonepit", {"food": 3})
    again = Realm.from_save(json.loads(json.dumps(realm.to_save())))
    assert again.config.travel.carries == 3


def test_goods_that_the_other_town_does_not_know_stay_home(data):
    out = copy.deepcopy(data)
    station = realm_dict(load_realm(realms()["two_stations"]))["towns"]["meridian"]
    out["towns"]["stonepit"] = station
    out["routes"] = [road()]
    out["shocks"] = []
    realm = Realm(
        parse_realm({**out, "towns": {t: out["towns"][t] for t in ("harrow", "stonepit")}})
    )
    unknown = next(
        g for g in realm.town("harrow").prices() if g not in realm.town("stonepit").prices()
    )
    realm.town("harrow").buy(unknown, 1)
    with pytest.raises(ActionError, match="both towns know"):
        realm.travel("stonepit", {unknown: 1})


def test_where_the_player_is_counts_in_the_hash():
    realm = Realm.from_file(THREE)
    home = realm.state_hash()
    realm.people[None].here = "anvil"
    away = realm.state_hash()
    realm.people[None].trip = Shipment("harrow-anvil", "harrow", "anvil", 0, 3, {"coin": 1})
    assert len({home, away, realm.state_hash()}) == 3


def test_a_job_waits_for_a_player_who_travels(data):
    realm = Realm(changed(data, realm=data["realm"] | {"start": "stonepit"}))
    town = realm.town("stonepit")
    for _ in range(150):
        realm.step(1)
        jobs = [c for c in town.contracts("open") if c.deadline_tick - realm.day > 5]
        if jobs:
            break
    job = jobs[0]
    town.accept(job.id)
    realm.travel("harrow")
    realm.step(2)
    with pytest.raises(ActionError, match="you are in harrow"):
        town.deliver(job.id)
    realm.travel("stonepit")
    realm.step(2)
    assert town.player()["accepted"] == [job.id]
    town.abandon(job.id)


SAVED = "bca58c567976f6f8"  # of three_valleys, day 30, one purchase


def test_a_realm_plays_as_it_did_when_saves_were_first_made():
    """If this changes, realm saves people already have stop loading."""
    realm = Realm.from_file(THREE)
    realm.town("harrow").buy("food", 1)
    realm.step(30)
    assert realm.state_hash()[:16] == SAVED


# --- several players ------------------------------------------------------------------------------


def shared(data, **players):
    return Realm(changed(data, players={"places": 4, "buy_share_each": 0.1, **players}))


def test_players_join_once_and_travel_with_what_is_theirs(data, tmp_path):
    realm = shared(data)
    ada, ben = realm.join("ada"), realm.join("ben")
    wallet = ada.player()["with_you"]["coin"]
    before = everything(realm)
    with pytest.raises(ActionError, match="already joined"):
        realm.join("ada")
    ada.town().buy("food", 2)
    ada.travel("stonepit", {"food": 2})
    with pytest.raises(ActionError, match="on the road"):
        ada.town("harrow").buy("food", 1)
    with pytest.raises(ActionError, match="you are on the road"):
        ada.town()
    ben.town().buy("food", 1)  # nobody else is held up
    halfway = Realm.load(realm.save(tmp_path / "halfway.json"))
    assert halfway.seat("ada").player() == ada.player()
    realm.step(2)
    assert (ada.here, ben.here) == ("stonepit", "harrow")
    here = ada.town().player()
    assert here["goods"] == {"food": 2} and here["coin"] < wallet, "no second starting coin"
    with pytest.raises(ActionError, match="you are in stonepit"):
        ada.town("harrow").buy("food", 1)
    with pytest.raises(UnknownIdError):
        ben.town("stonepit")
    assert everything(realm)["coin"] == before["coin"]
    again = Realm.load(realm.save(tmp_path / "there.json"))
    assert again.state_hash() == realm.state_hash()
    halfway.step(2)
    assert halfway.state_hash() == realm.state_hash()
    for town in realm.towns.values():
        assert not any(town.audit().values())


def test_only_the_host_acts_without_a_name(data):
    realm = shared(data)
    ada = realm.join("ada")
    with pytest.raises(ActionError, match="say which player"):
        realm.town("harrow").buy("food", 1)
    with pytest.raises(ActionError, match="say who"):
        realm.travel("stonepit")
    with pytest.raises(ActionError, match="join the whole realm"):
        realm.town("stonepit").join("ben")
    with pytest.raises(ActionError, match="join the whole realm"):
        realm.town("stonepit").act("join", player_id="ben")
    with pytest.raises(ActionError, match="only whoever runs"):
        ada.town().act(
            "shock", effect="site_output", site="farms", factor=0.5, duration=5, name="x"
        )
    with pytest.raises(ActionError, match="what-if"):
        ada.town().but_for("C-0001")
    for player_id in ("cy", None, 3, ["ada"]):
        with pytest.raises(UnknownIdError):
            realm.seat(player_id)
    for bad in (["x"], None, "Not An Id", "chance"):
        with pytest.raises(ActionError):
            realm.join(bad)
    realm.town("anvil").act(  # whoever runs it isn't anywhere
        "shock", effect="site_output", site="farms", factor=0.5, duration=5, name="Rain"
    )
    with pytest.raises(ActionError, match="one player"):
        Realm(changed(data)).join("ada")


def test_a_full_realm_takes_nobody_else(data):
    realm = shared(data, places=1)
    realm.join("ada").travel("stonepit")
    with pytest.raises(ActionError, match="full"):
        realm.join("ben")


def with_jobs(realm, *town_ids):
    """Step until each of these towns has a job open that lasts a while."""
    for _ in range(150):
        realm.step(1)
        jobs = {
            t: [c for c in realm.town(t).contracts("open") if c.deadline_tick - realm.day > 6]
            for t in town_ids
        }
        if all(jobs.values()):
            return {t: found[0] for t, found in jobs.items()}
    raise AssertionError("no jobs")


def test_another_town_is_no_way_around_the_limit_on_jobs(data):
    realm = shared(data, turn_days=0)
    ada = realm.join("ada")
    job = with_jobs(realm, "harrow")["harrow"]
    ada.town().accept(job.id)
    ada.travel("stonepit")
    realm.step(2)
    record = realm.town("stonepit").world.players["ada"]
    assert (record.jobs, record.elsewhere, record.took) == (1, 1, realm.day - 2)
    mine = with_jobs(realm, "stonepit")["stonepit"]
    assert job.status is Status.ACCEPTED
    with pytest.raises(ActionError, match="1 of them in other towns"):
        ada.town().accept(mine.id)
    while job.status is Status.ACCEPTED:
        realm.step(1)
    realm.step(1)
    assert (record.jobs, record.elsewhere) == (0, 0)
    next_job = with_jobs(realm, "stonepit")["stonepit"]
    assert record.second_chance > realm.day
    with pytest.raises(ActionError, match="too many jobs down"):
        ada.town().accept(next_job.id)
    ada.travel("harrow")
    realm.step(2)
    back = realm.town("harrow").world.players["ada"]
    assert back.jobs == 0 and back.second_chance == record.second_chance, "paid for once"


def test_a_job_that_runs_out_on_the_road_counts_on_arrival(data):
    realm = shared(data, turn_days=0)
    ada = realm.join("ada")
    job = with_jobs(realm, "harrow")["harrow"]
    ada.town().accept(job.id)
    realm.step(job.deadline_tick - realm.day)
    assert job.status is Status.ACCEPTED
    ada.travel("anvil")
    realm.step(3)
    assert job.status is Status.EXPIRED
    record = realm.town("anvil").world.players["ada"]
    assert (record.jobs, record.elsewhere) == (0, 0)


def test_starting_coin_cannot_be_passed_on_in_another_town(data):
    realm = shared(data, may_give=True)
    ada, ben, cy = (realm.join(p) for p in ("ada", "ben", "cy"))
    ada.travel("stonepit")
    ben.travel("stonepit")
    realm.step(2)
    with pytest.raises(ActionError, match="only give away what you've gained"):
        ada.town().give("ben", "coin", 1)
    ben.travel("harrow")
    with pytest.raises(ActionError, match="isn't in town"):
        ada.town().give("ben", "coin", 1)
    with pytest.raises(ActionError, match="no player"):
        ada.town().give("cy", "coin", 1)
    assert cy.here == "harrow"


def test_journeys_are_private(data):
    realm = shared(data)
    ada, ben = realm.join("ada"), realm.join("ben")
    ben_saw = len(ben.town().events())
    ada.town().events()
    ada.travel("stonepit")
    ben.travel("stonepit")
    realm.step(2)
    assert [e["type"] for e in ada.town("harrow").events() if e["type"] == "player.left"]
    told = ben.town("harrow").events()[ben_saw:]
    assert [e["player"] for e in told if e["type"] == "player.left"] == ["ben"]
    in_town = {p["id"]: p["in_town"] for p in ben.town("harrow").players()}
    assert in_town == {"ada": False, "ben": False}


def test_a_shared_realm_file(data):
    realm = Realm.from_file("shared_valleys")
    assert parse_realm(realm_dict(realm.config)) == realm.config
    out = copy.deepcopy(data) | {"players": {"places": 2, "buy_share_each": 0.1}}
    out["towns"]["anvil"]["world"]["player"].pop("max_buy_share")
    with pytest.raises(ConfigError, match="towns.anvil.*max_buy_share"):
        parse_realm(out)
    with pytest.raises(ConfigError, match="players"):
        changed(data, players={"places": 0, "buy_share_each": 0.1})


def voting(data, **tables):
    out = copy.deepcopy(data)
    for town in out["towns"].values():
        town["world"] = to_dict(load_scenario(SCENARIOS / "voting_town.toml"))
    return Realm(parse_realm(out | tables))


ASK = {"by": "ada", "rule": "town.market_tax", "value": 0.1, "why": "To pay the guards."}


def test_speaking_in_a_name_needs_somebody_in_town(data):
    alone = voting(data)
    with pytest.raises(ActionError, match="you are in harrow"):
        alone.town("anvil").act("propose_rule", **ASK)
    alone.town("harrow").act("propose_rule", **ASK)
    alone.travel("anvil")
    with pytest.raises(ActionError, match="on the road"):
        alone.town("harrow").act("propose_rule", **ASK)

    realm = voting(data, players={"places": 4, "buy_share_each": 0.1})
    realm.join("ada")
    with pytest.raises(ActionError, match="you are in harrow"):
        realm.town("anvil").act("propose_rule", **ASK)
    realm.town("harrow").act("propose_rule", **ASK)
    assert Realm.from_save(realm.to_save()).state_hash() == realm.state_hash()


def test_a_part_in_steering_any_town_is_given_on_purpose(data):
    out = copy.deepcopy(data) | {"players": {"places": 4, "buy_share_each": 0.1}}
    campaign = to_dict(load_scenario(SCENARIOS / "campaign_town.toml"))  # Maren is its game master
    out["towns"]["anvil"]["world"] = campaign
    realm = Realm(parse_realm(out))
    with pytest.raises(ActionError, match="'maren' has a part in steering anvil"):
        realm.join("maren")
    with pytest.raises(ActionError, match="true or false"):
        realm.join("maren", with_role="yes")
    assert realm.join("maren", with_role=True).here == "harrow"


def test_what_a_shared_realm_remembers_is_in_its_hash(data):
    realm = shared(data)
    ada = realm.join("ada")
    assert not realm.town("anvil").world.ledger.balance("newcomers", Asset.COIN)
    news = len(realm.town("stonepit").events())
    ada.travel("stonepit")
    realm.step(2)
    types = [e["type"] for e in realm.town("stonepit").events()[news:]]
    assert "player.arrived" in types and "player.joined" not in types
    seen = {realm.state_hash()}
    realm.people["ada"].told += 1
    seen.add(realm.state_hash())
    realm.town("stonepit").world.players["ada"].elsewhere += 1
    seen.add(realm.state_hash())
    assert len(seen) == 3
    for bad in (["ada"], 3):
        with pytest.raises(ActionError, match="no player"):
            realm.travel("harrow", player=bad)


# --- quiet towns ----------------------------------------------------------------------------------


def asleep(realm):
    return {t for t, town in realm.towns.items() if town.world.quiet is not None}


def quiet_realm(data, after=30, near=0, **tables):
    return Realm(changed(data, quiet={"after": after, "near": near}, **tables))


def test_towns_nobody_is_near_run_by_habit_and_lose_nothing(data):
    realm = quiet_realm(data)
    before = everything(realm)
    realm.step(29)
    assert asleep(realm) == set()
    realm.step(1)
    assert asleep(realm) == {"stonepit", "anvil"}
    held = {n.account for n in realm.town("anvil").world.npcs.values()}
    assert not any(realm.town("anvil").world.ledger.holdings(a) for a in held)
    realm.step(60)
    traded = 0
    for town in realm.towns.values():
        assert len(town.world.stats) == 90 and not any(town.audit().values())
        traded += sum(sum(s.came_in.values()) for s in town.world.stats if s.quiet)
    assert traded > 0  # houses go on trading with them
    after = everything(realm)
    assert after["coin"] == before["coin"]
    assert (
        "quiet" in realm.town("anvil").summary() and "quiet" not in realm.town("harrow").summary()
    )


def test_a_town_stays_awake_while_an_institution_somebody_founded_is_open(data):
    """Its savers, wages and debts would all stand still, and so would its failure."""
    realm = quiet_realm(data)
    bank = {
        "name": "Bank",
        "treasury": 300,
        "staff": {"title": "clerk", "seats": 1, "wage": 1},
        "deposits": {"fee_share": 0.5},
        "loans": {"limit": 100, "fee": 0.1, "days": 20, "repay_share": 0.5, "keep_share": 0.3},
        "if_it_fails": {"grace_days": 5, "pay_first": ["savers"], "remainder": "founder"},
    }
    town = realm.town("harrow")
    town.found("bank", bank)
    realm.step(5)
    realm.travel("stonepit")
    realm.step(45)
    assert "harrow" not in asleep(realm) and "anvil" in asleep(realm)
    del town.world.institutions["bank"]
    realm.step(1)
    assert "harrow" in asleep(realm)


def test_a_town_wakes_before_the_player_gets_there_and_everybody_has_things_again(data):
    realm = quiet_realm(data)
    realm.step(50)
    world = realm.town("stonepit").world
    realm.travel("stonepit")
    realm.step(1)
    assert asleep(realm) == {"anvil"}
    assert not world.ledger.holdings("townsfolk")
    owners = sum(bool(world.ledger.holdings(n.account)) for n in world.npcs.values())
    assert owners > len(world.npcs) * 0.9
    realm.step(40)
    assert asleep(realm) == {"harrow", "anvil"}  # Harrow has had nobody since
    assert world.stats[-1].by_profession and not world.stats[-1].quiet


def test_falling_quiet_and_waking_move_things_but_change_no_total(data):
    realm = Realm(changed(data))
    realm.step(40)
    town = realm.town("stonepit")
    before = town.world.ledger.totals()
    own = {n.id: town.npc(n.id) for n in town.world.npcs.values()}
    town._apply(None, "fall_quiet", {})
    assert town.world.ledger.totals() == before
    town._apply(None, "wake", {})
    assert town.world.ledger.totals() == before
    for npc_id, had in own.items():  # nothing happened meanwhile, so it is all as it was
        now = town.npc(npc_id)
        assert [now[k] for k in ("goods", "at_site", "hunger")] == [
            had[k] for k in ("goods", "at_site", "hunger")
        ]


def test_a_player_keeps_towns_near_them_and_on_their_way_in_full(data):
    realm = quiet_realm(data, near=1, routes=[road(), road("stonepit", "anvil", days=5)])
    realm.step(35)
    assert asleep(realm) == {"anvil"}
    realm.travel("stonepit")
    realm.step(1)  # Anvil is one road from where they are going
    assert asleep(realm) == set()


def test_a_realm_with_quiet_towns_replays_from_its_save(data):
    realm = quiet_realm(data, common_fund={"every": 7, "share": 0.5})
    realm.step(40)
    realm.travel("anvil", {}, 10)
    realm.step(45)
    again = Realm.from_save(json.loads(json.dumps(realm.to_save())))
    assert again.state_hash() == realm.state_hash() and asleep(again) == asleep(realm)
    for town in realm.towns.values():
        kinds = {a["action"] for a in town.world.actions}
        assert "fall_quiet" in kinds
        assert not any(town.audit().values())
    assert realm.state_hash() != Realm.from_file(THREE).state_hash()


def test_a_town_with_a_job_taken_stays_in_full(data):
    realm = quiet_realm(data)
    while not (jobs := realm.town("harrow").contracts("open")):
        realm.step(1)
    realm.town("harrow").accept(jobs[0].id)
    realm.travel("stonepit")
    realm.step(1)
    town = realm.town("harrow")
    town._apply(None, "shock", {"effect": "site_output", "site": "farms", "factor": 0.5,
                                "duration": 3, "name": "Blight"})  # fmt: skip
    with pytest.raises(ActionError, match="doing a job|days in full"):
        town._apply(None, "fall_quiet", {})
    with pytest.raises(ActionError, match="isn't quiet"):
        town._apply(None, "wake", {})


def test_open_quests_are_withdrawn_and_none_are_posted_while_quiet(data):
    realm = quiet_realm(data, after=500)
    realm.step(30)
    town = realm.town("stonepit")
    while not (jobs := town.contracts("open")):
        realm.step(1)
    coin, day = town.world.ledger.totals()[Asset.COIN], realm.day
    town._apply(None, "fall_quiet", {})
    assert town.contract(jobs[0].id).status is Status.CANCELLED
    assert town.world.ledger.totals()[Asset.COIN] == coin
    realm.step(60)
    assert not town.contracts("open")
    assert all(c.created_tick < day for c in town.contracts())
    assert not any(town.audit().values())


def test_trouble_still_reaches_a_quiet_town(data):
    calm, hurt = quiet_realm(data), quiet_realm(data)
    for realm in (calm, hurt):
        realm.step(35)
    hurt.town("stonepit")._apply(
        None,
        "shock",
        {"effect": "site_output", "site": "mine", "factor": 0.0, "duration": 20, "name": "Cave-in"},
    )
    made = {}
    for name, realm in (("calm", calm), ("hurt", hurt)):
        realm.step(20)
        assert "stonepit" in asleep(realm)
        days = realm.town("stonepit").world.stats[-15:]
        made[name] = sum(s.produced["iron_ore"] for s in days)
    assert made["calm"] > 50 and made["hurt"] == 0


def test_nobody_can_do_anything_else_in_a_quiet_town(data):
    realm = quiet_realm(data)
    realm.step(30)
    with pytest.raises(ActionError, match="runs by habit"):
        realm.town("anvil")._apply(None, "buy", {"good": "food", "qty": 1})
    with pytest.raises(ActionError, match="only the realm"):
        realm.town("harrow").act("fall_quiet")


def test_somebody_who_joins_wakes_the_town_they_start_in(data):
    realm = quiet_realm(data, players={"places": 4, "buy_share_each": 0.1})
    realm.step(40)
    assert asleep(realm) == set(realm.towns)
    ada = realm.join("ada")
    assert asleep(realm) == {"stonepit", "anvil"}
    assert ada.town().buy("food", 1)
    realm.step(5)
    assert Realm.from_save(realm.to_save()).state_hash() == realm.state_hash()


def test_quiet_is_checked_and_survives_a_round_trip(data):
    cfg = changed(data, quiet={})
    assert (cfg.quiet.after, cfg.quiet.near) == (120, 1)
    assert parse_realm(realm_dict(cfg)) == cfg and "quiet" not in data
    for bad, message in (({"after": 0}, "> 0"), ({"near": -1}, ">= 0"), ({"x": 1}, "unknown")):
        with pytest.raises(ConfigError, match=message):
            changed(data, quiet=bad)


def test_a_quiet_town_stays_close_to_what_it_was(data):
    """Not a promise about any one day: food, over a season, within a tenth."""
    full, quiet = Realm(changed(data)), quiet_realm(data, after=120)
    for realm in (full, quiet):
        realm.step(210)
    for town_id in ("stonepit", "anvil"):
        eaten, made = [], []
        for realm in (full, quiet):
            days = realm.town(town_id).world.stats[-90:]
            eaten.append(sum(s.consumed["food"] for s in days))
            made.append(sum(s.produced["food"] for s in days))
        assert eaten[1] == pytest.approx(eaten[0], rel=0.1)
        assert made[1] == pytest.approx(made[0], rel=0.15)


def test_a_refused_join_changes_nothing(data):
    realm = quiet_realm(data, players={"places": 1, "buy_share_each": 0.1})
    realm.step(30)
    before = realm.state_hash()
    for name in ("Not An Id", "chance"):
        with pytest.raises(ActionError):
            realm.join(name)
    assert realm.state_hash() == before and asleep(realm) == set(realm.towns)
    realm.join("ada").travel("stonepit")
    realm.step(45)
    assert "harrow" in asleep(realm)
    before = realm.state_hash()
    with pytest.raises(ActionError, match="full"):
        realm.join("ben")
    assert realm.state_hash() == before
    assert Realm.from_save(realm.to_save()).state_hash() == before


def test_a_town_hit_by_trouble_waits_to_fall_quiet(data):
    realm = quiet_realm(data)
    args = {"effect": "site_output", "site": "mine", "factor": 0.0, "duration": 45, "name": "Flood"}
    realm.town("stonepit")._apply(None, "shock", args)
    realm.step(74)
    assert asleep(realm) == {"anvil"}
    realm.step(1)
    town = realm.town("stonepit").world
    assert town.quiet is not None and town.quiet.habits.makes["mine"]


def test_quests_after_waking_compare_with_days_in_full(data):
    realm = quiet_realm(data)
    realm.step(60)
    args = {"effect": "site_output", "site": "mine", "factor": 0.0, "duration": 60, "name": "Flood"}
    town = realm.town("stonepit")
    town._apply(None, "shock", args)
    realm.step(5)
    realm.travel("stonepit")
    realm.step(45)
    quiet_days = {s.tick for s in town.world.stats if s.quiet}
    assert quiet_days == set(range(30, 66))
    baselines = [
        ev.baseline_measure
        for c in town.contracts()
        for ev in c.provenance.chain
        if ev.kind in ("production_drop", "imports_fell", "input_shortage", "price_spike")
        and c.created_tick > 66
    ]
    assert baselines and all(tick < 30 for _, tick in baselines)
    assert "Flood" in str([s.name for s in town.world.modifiers.shocks])
    assert not any(town.audit().values())


def test_normal_is_never_a_time_of_older_trouble(data):
    realm = quiet_realm(data, after=500)
    realm.step(50)
    town = realm.town("stonepit")
    args = {"effect": "site_output", "site": "mine", "factor": 0.0, "duration": 10, "name": "Flood"}
    town._apply(None, "shock", args)
    realm.step(41)
    town._apply(None, "fall_quiet", {})
    realm.step(20)
    town._apply(None, "wake", {})
    realm.step(3)
    assert _in_full(town.world, 40) == 40
    assert _in_full(town.world, 90) == 90  # as for a town that never was quiet
    assert _in_full(town.world, 100) == 90
    shocks = town.world.modifiers.shocks
    shocks[-1] = dataclasses.replace(shocks[-1], end=70)
    assert _in_full(town.world, 100) == 49


def test_a_withdrawn_quest_and_the_figures_say_the_town_is_quiet(data):
    realm = quiet_realm(data, after=500)
    town = realm.town("stonepit")
    town.events()  # follow it from here
    realm.step(30)
    while not town.contracts("open"):
        realm.step(1)
    gini = town.world.stats[-1].coin_gini
    town._apply(None, "fall_quiet", {})
    realm.step(2)
    assert any("gone quiet" in e["text"] for e in town.events())
    shown = timeseries(town.world)
    assert shown["transport"]["capacity"][-1] is None and shown["transport"]["capacity"][0] > 0
    assert town.world.stats[-1].coin_gini == gini > 0


def test_near_can_be_more_than_there_are_roads(data):
    realm = quiet_realm(data, near=10**9)
    realm.step(31)
    assert asleep(realm) == set()

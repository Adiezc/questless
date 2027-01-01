# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""Linked worlds: a port, its limits and its price brake (docs/LINKED_WORLDS.md)."""

import copy
import json
import random
from dataclasses import replace

import pytest

from questless import Simulation, link
from questless.config import ConfigError, load_scenario, parse_scenario, to_dict
from questless.persistence import from_save, replay, to_save
from questless.player import ActionError
from questless.realm import load_realm, parse_realm, realm_dict
from questless.sim import port
from questless.sim.ledger import Asset
from questless.sim.port import GENEROUS, HOLD, PORT, PortConfig, parse_port
from tests.conftest import SCENARIOS

KEY = "a" * 64
GOODS = ["food", "iron_ore", "tools", "weapons"]


def world(name, scenario="baseline", seed=1, **rules):
    cfg = load_scenario(SCENARIOS / f"{scenario}.toml")
    return Simulation.from_scenario(replace(cfg, port=PortConfig(name, **rules)), seed=seed)


@pytest.fixture(scope="module")
def settled():
    """Two towns on day 40, saved, so each test can start from there."""
    out = {}
    for name, scenario, seed in (("harbour", "baseline", 5), ("valley", "drought", 6)):
        sim = world(name, scenario, seed)
        sim.step(40)
        out[name] = json.dumps(to_save(sim.world))
    return out


def opened(settled, name):
    return Simulation(from_save(json.loads(settled[name])))


@pytest.fixture
def pair(settled):
    a, b = opened(settled, "harbour"), opened(settled, "valley")
    a.act("open_link", partner="valley", goods=GOODS)
    b.act("open_link", partner="harbour", goods=GOODS)
    return a, b


@pytest.fixture
def valley(settled):
    """Valley alone, linked to a partner that the test plays."""
    sim = opened(settled, "valley")
    sim.act("open_link", partner="harbour", goods=GOODS)
    return sim


def the_link(sim, partner="harbour"):
    return sim.world.port.links[partner]


def say(sim, number, goods=None, asks=None, prices=None, series=1, partner="harbour", key=KEY):
    """A letter from the partner, as it would reach ``sim``."""
    letter = {"series": series, "number": number, "goods": goods or {}, "asks": asks or {}}
    letter["prices"] = prices or dict.fromkeys(GOODS, 10)
    envelope = link.seal(partner, link.name_of(sim), letter, key)
    return link.receive(sim, partner, envelope, KEY)


def cheap(sim, *goods):
    """Prices that make ``goods`` look like a bargain."""
    return {g: p * (0.05 if g in goods else 20) for g, p in sim.prices().items()}


def trade(a, b, days):
    for _ in range(days):
        a.step()
        b.step()
        link.exchange(a, b, KEY)


def replays(sim):
    w = sim.world
    return replay(w.original, w.actions, w.tick).state_hash() == w.state_hash()


# --- the table ----------------------------------------------------------------------------------


def test_the_table_survives_a_round_trip_and_bad_ones_are_refused():
    cfg = world("harbour", share=0.2, trust=50).world.original
    assert parse_scenario(to_dict(cfg)) == cfg
    for bad in (
        {},
        {"name": "Harbour"},
        {"name": "a", "brake": 0},
        {"name": "a", "share": 2},
        {"name": "a", "trust": 0},
        {"name": "a", "coin": 10**9},
        {"name": "a", "trust": float("nan")},
        {"name": "a", "tax": 1},
    ):
        with pytest.raises(ConfigError):
            parse_port(bad)


def test_a_town_in_a_realm_has_no_port():
    data = realm_dict(load_realm(SCENARIOS / "realms" / "three_valleys.toml"))
    data["towns"]["harrow"]["world"]["port"] = {"name": "harrow"}
    with pytest.raises(ConfigError, match="realm can't have a"):
        parse_realm(data)


def test_a_world_without_a_port_keeps_its_hash_and_cant_link():
    sim = Simulation.from_scenario(SCENARIOS / "baseline.toml")
    assert "abroad" not in sim.world.state_dict()
    with pytest.raises(ActionError, match="no \\[port\\]"):
        sim.act("open_link", partner="valley", goods=GOODS)
    with pytest.raises(ActionError, match="no \\[port\\]"):
        sim.port()


def people(sim):
    return [sim.world.ledger.holdings(n.account) for n in sim.world.npcs_in_order()]


def test_a_port_nobody_uses_changes_nothing_for_people(settled):
    """Promise 1, and test 1 of the design."""
    plain = Simulation.from_scenario(SCENARIOS / "drought.toml", seed=6)
    unused, silent = opened(settled, "valley"), opened(settled, "valley")
    silent.act("open_link", partner="harbour", goods=GOODS)
    plain.step(100)
    for sim in (unused, silent):
        sim.step(60)
        assert people(sim) == people(plain)
        assert sim.prices() == plain.prices()


# --- trade --------------------------------------------------------------------------------------


def test_two_worlds_trade_and_each_replays_alone(pair):
    a, b = pair
    trade(a, b, 120)
    here, there = the_link(a, "valley"), the_link(b)
    assert here.sent and here.taken
    for sim in pair:
        sim.world.check_invariants()
        assert replays(sim)
        crossed = sim.world.ledger.crossings()
        assert Asset.COIN not in crossed["left"] and Asset.COIN not in crossed["arrived"]
    # Whatever one world says it took, the other has sent or still holds as sent.
    for taker, giver in ((here, there), (there, here)):
        on_the_way = giver.sent + giver.held
        assert all(taker.taken[g] <= on_the_way[g] for g in GOODS)
    assert {e["type"] for e in a.events()} >= {"link.opened", "link.sent", "link.arrived"}


def test_goods_wait_in_the_hold_until_the_answer_comes(valley):
    valley.step()
    say(valley, 1, asks={"iron_ore": 50, "tools": 50}, prices=cheap(valley, "food"))
    valley.step()
    x = the_link(valley)
    assert x.held and not x.sent
    held = dict(x.held)
    assert {str(g): q for g, q in valley.world.ledger.holdings(HOLD).items()} == held
    say(valley, 3)
    assert dict(x.sent) == held and not valley.world.ledger.holdings(HOLD)


@pytest.mark.parametrize("day", [1, 2, 3, 7, 12, 25])
def test_cutting_the_link_on_any_day_brings_home_what_wasnt_answered(pair, day):
    a, b = pair
    trade(a, b, day)
    for sim, other in ((a, "valley"), (b, "harbour")):
        held, yard = dict(the_link(sim, other).held), sim.world.ledger.holdings(PORT)
        sim.act("close_link", partner=other, why="a storm")
        now = sim.world.ledger.holdings(PORT)
        assert all(now[Asset(g)] - yard.get(Asset(g), 0) == q for g, q in held.items())
        assert not sim.world.ledger.holdings(HOLD)
        sim.step(20)
        sim.world.check_invariants()
        assert replays(sim)
    with pytest.raises(link.LinkError):
        link.receive(b, "harbour", link.seal("harbour", "valley", None, "b" * 64), KEY)


def test_different_names_for_the_same_good(settled):
    sim = opened(settled, "valley")
    sim.act("open_link", partner="station", goods={"rations": "food", "alloy": "tools"})
    sim.step()
    assert link.read(link.outgoing(sim, "station", KEY), "station", "valley", KEY) is None
    say(sim, 1, partner="station", prices={"rations": 0.1, "alloy": 900, "plasma": 3})
    assert the_link(sim, "station").prices == {"food": 0.1, "tools": 900}
    sim.step()
    mine = link.read(link.outgoing(sim, "station", KEY), "station", "valley", KEY)
    assert set(mine["asks"]) == {"food"} and set(mine["prices"]) == {"food", "tools"}
    # It asks by its own name, so the partner brings that under theirs.
    got = mine["asks"]["food"]
    say(sim, 3, goods={"rations": got}, partner="station")
    assert the_link(sim, "station").taken["food"] == got


def test_one_shared_good_gives_nothing_to_compare_so_nothing_to_trade(settled):
    sim = opened(settled, "valley")
    sim.act("open_link", partner="harbour", goods=["food"])
    for number in range(1, 20, 2):
        say(sim, number, asks={"food": 100}, prices={"food": 0.01})
        sim.step()
        assert not the_link(sim).asked and not the_link(sim).held


# --- what a partner can't do --------------------------------------------------------------------


def test_forged_repeated_and_late_letters_change_nothing(valley):
    valley.step()
    say(valley, 1)
    valley.step()
    before, log = valley.world.state_hash(), len(valley.world.actions)
    with pytest.raises(link.LinkError, match="signature"):
        say(valley, 3, key="b" * 64)
    assert say(valley, 1) == "nothing new"
    for number, series in ((5, 1), (3, 2), (4, 1)):
        with pytest.raises(link.LinkError):
            say(valley, number, series=series)
    assert valley.world.state_hash() == before and len(valley.world.actions) == log


def test_a_letter_is_for_one_world_and_from_one(valley):
    letter = {"series": 1, "number": 1, "goods": {}, "asks": {}, "prices": {}}
    for sender, to in (("harbour", "anvil"), ("valley", "harbour"), ("anvil", "valley")):
        with pytest.raises(link.LinkError):
            link.receive(valley, "harbour", link.seal(sender, to, letter, KEY), KEY)
    good = link.seal("harbour", "valley", letter, KEY)
    for field in good:
        with pytest.raises(link.LinkError):
            link.receive(valley, "harbour", {**good, field: good[field] + "0"}, KEY)
    with pytest.raises(link.LinkError):
        link.receive(valley, "harbour", {**good, "extra": "x"}, KEY)


def test_a_signature_that_cant_be_compared_is_refused(valley):
    good = link.seal("harbour", "valley", None, KEY)
    for field in good:
        with pytest.raises(link.LinkError):
            link.receive(valley, "harbour", {**good, field: "\ud800"}, KEY)
    with pytest.raises(link.LinkError, match="key"):
        link.exchange(valley, valley, "short")


@pytest.mark.parametrize(
    "change",
    [
        {"goods": {"coin": 5}},
        {"goods": {"food": -1}},
        {"goods": {"food": 1.5}},
        {"goods": {"food": True}},
        {"goods": {"food": 10**9}},
        {"goods": {f"g{i}": 1 for i in range(99)}},
        {"goods": [["food", 1]]},
        {"prices": {"food": 0}},
        {"prices": {"food": 5e-324}},
        {"prices": {"food": float("nan")}},
        {"prices": {"food": float("inf")}},
        {"prices": {"food": "4"}},
        {"asks": {"Food\n": 1}},
        {"asks": {"a" * 500: 1}},
        {"number": 0},
        {"number": 1.0},
        {"series": "1"},
        {"rules": {"trust": 10**6}},
    ],
)
def test_letters_in_the_wrong_form_change_nothing(valley, change):
    valley.step()
    letter = {"series": 1, "number": 1, "goods": {}, "asks": {}, "prices": {}} | change
    before = valley.world.state_hash()
    envelope = link.seal("harbour", "valley", letter, KEY)
    try:
        status = link.receive(valley, "harbour", envelope, KEY)
    except link.LinkError:
        assert valley.world.state_hash() == before
    else:  # coin has a good name, but nobody asked for any
        assert status == "frozen" and change == {"goods": {"coin": 5}}
    assert valley.world.ledger.balance(PORT, Asset.COIN) == 400


def test_bringing_what_wasnt_asked_for_freezes_the_link(valley):
    valley.step()
    assert say(valley, 1, goods={"food": 5}) == "frozen"
    x = the_link(valley)
    assert x.status == "frozen" and "5 food" in x.why and not x.taken
    assert valley.world.actions[-1]["args"]["letter"]["goods"] == {"food": 5}  # kept as evidence
    valley.step(5)
    with pytest.raises(link.LinkError, match="frozen"):
        say(valley, 1)
    with pytest.raises(ActionError):
        valley.act("resume_link", partner="harbour")
    valley.act("close_link", partner="harbour", why="they cheated")
    valley.act("open_link", partner="harbour", goods=GOODS)
    assert x is not the_link(valley) and the_link(valley).series == 2
    with pytest.raises(link.LinkError):
        say(valley, 1, series=1)
    assert replays(valley)


def attack(sim, days, kind, partners=("harbour",), check=lambda: None, bait=lambda: "food"):
    """Partners who answer at once, every day, and say whatever gets them most."""
    for _ in range(days):
        for p in partners:
            x = the_link(sim, p)
            if x.my_turn or x.status != "open":
                continue
            goods = dict(x.asked) if kind != "taker" else {}
            asks = dict.fromkeys(GOODS, 10**6) if kind != "faker" else {}
            prices = cheap(sim, bait())
            say(sim, x.number + 1, goods=goods, asks=asks, prices=prices, partner=p)
            check()
        sim.step()
        check()


@pytest.mark.parametrize("partners", [("harbour",), ("harbour", "anvil", "mill", "quarry", "zoo")])
@pytest.mark.parametrize("kind", ["taker", "faker"])
def test_however_many_partners_cheat_the_loss_stays_within_what_was_trusted(
    settled, kind, partners
):
    sim = opened(settled, "valley")
    dice = random.Random(3)
    for p in partners:
        sim.act("open_link", partner=p, goods=GOODS)
    rules, p = sim.world.config.port, sim.world.port
    worth = {g: port._worth(p, g) for g in GOODS}
    a_week = {g: p.usual[g] * rules.share * 7 for g in GOODS}

    def check():
        links = p.links.values()
        out = [x.gave + sum(worth[g] * q for g, q in x.held.items()) - x.got for x in links]
        ahead = [x.got - GENEROUS * x.gave for x in links]
        assert sum(max(v, 0) for v in out) <= rules.trust
        assert sum(max(v, 0) for v in ahead) <= rules.trust
        assert all(v <= rules.trust * rules.trial_share for v in (*out, *ahead))
        for way in ("in", "out"):
            for g in GOODS:
                recent = [q for d, w, h, q in p.lately if (w, h) == (way, g) and d > sim.day - 7]
                assert sum(recent) <= a_week[g]

    attack(sim, 90, kind, partners, check, lambda: dice.choice(GOODS))
    crossed = sim.world.ledger.crossings()["left" if kind == "taker" else "arrived"]
    got = sum(worth[str(g)] * q for g, q in crossed.items())
    assert 0 < got <= rules.trust
    sim.world.check_invariants()
    assert replays(sim)


def test_closing_and_opening_again_doesnt_forget_a_debt(valley):
    sim = valley
    attack(sim, 30, "taker")
    lost = the_link(sim).gave
    assert lost > 0
    sim.act("close_link", partner="harbour", why="they only take")
    sim.act("open_link", partner="harbour", goods=GOODS)
    assert the_link(sim).gave == lost
    sim.act("settle_link", partner="harbour", why="a fresh start")
    assert the_link(sim).gave == 0
    assert the_link(sim).sent  # the record stays


def test_the_strangest_prices_dont_stop_a_world_with_many_goods():
    """Found in review: with enough goods, one tiny price was too much for the arithmetic."""
    data = to_dict(load_scenario(SCENARIOS / "baseline.toml"))
    many = [f"g{i}" for i in range(46)]
    cheapest = {"base_price": 1, "price_floor": 0.001, "price_ceiling": 1.0}
    data["goods"] |= dict.fromkeys(many, cheapest)
    data["port"] = {"name": "valley"}
    sim = Simulation.from_scenario(parse_scenario(data))
    sim.step(31)
    sim.act("open_link", partner="harbour", goods=GOODS + many)
    for g in many:
        sim.world.prices[Asset(g)] = 0.001
    for odd in (1e-307, 0.01, 1e6):
        for rest in (0.01, 1e6):
            x = the_link(sim)
            x.number, x.my_turn, x.asked = 0, False, {}
            prices = dict.fromkeys(GOODS + many, rest) | {"food": odd}
            try:
                say(sim, 1, prices=prices)
            except link.LinkError:
                assert odd == 1e-307
            sim.step()


def test_nothing_is_measured_again_while_goods_are_on_the_way(valley):
    valley.step()
    say(valley, 1, asks={"iron_ore": 50, "tools": 50}, prices=cheap(valley, "food"))
    valley.step()
    assert the_link(valley).held
    while valley.day - valley.world.port.last < 31:
        valley.step()
    with pytest.raises(ActionError, match="isn't answered"):
        valley.act("take_stock")
    valley.act("close_link", partner="harbour", why="they went silent")


def test_food_isnt_sent_away_on_a_day_when_it_ran_out(settled):
    sim = opened(settled, "harbour")
    sim.act("open_link", partner="valley", goods=GOODS)
    for _ in range(150):
        x = the_link(sim, "valley")
        if not x.my_turn:
            say(sim, x.number + 1, asks={"food": 99}, prices=cheap(sim, "tools"), partner="valley")
        before = sim.world.stats[-1].market[Asset.FOOD]
        held = the_link(sim, "valley").held["food"]
        sim.step()
        if the_link(sim, "valley").held["food"] > held:
            assert not before.unfilled


# --- the price brake ----------------------------------------------------------------------------


def test_the_brake_slows_trade_as_a_price_leaves_normal_and_then_stops_it(valley):
    w, rules = valley.world, valley.world.config.port
    normal = w.port.normal["food"]
    seen = []
    for off in (0.3, 0.0, -0.05, -0.1, -0.15, -0.4):
        w.prices[Asset.FOOD] = normal * (1 + off)
        seen.append([round(port._brake(w, rules, w.port, "food", way), 2) for way in ("in", "out")])
    assert seen == [[1, 0], [1, 1], [0.67, 1], [0.33, 1], [0, 1], [0, 1]]


def flooded(settled, brake):
    """Units traded while it pushed a price further from normal than 15%, and units traded in all,
    with every other limit wide open and a partner who brings and takes all they can."""
    data = json.loads(settled["harbour"])
    wide = {"share": 1.0, "trust": 10**6, "trial_share": 1.0, "coin": 50_000, "brake": brake}
    data["scenario"]["port"] |= wide
    sim = Simulation(replay(parse_scenario(data["scenario"]), data["actions"], 40))
    sim.act("open_link", partner="valley", goods=GOODS)
    past = traded = 0
    for _ in range(120):
        before = sim.prices()
        attack(sim, 1, "both", ("valley",))
        for g, normal in sim.world.port.normal.items():
            off, day = before[g] / normal - 1, sim.world.stats[-1]
            past += day.came_in[g] * (off <= -0.15) + day.went_out[g] * (off >= 0.15)
            traded += day.came_in[g] + day.went_out[g]
    return past, traded


def test_no_trade_pushes_a_price_past_the_brake(settled):
    """Test 8 of the design."""
    past, traded = flooded(settled, 0.15)
    assert past == 0 and traded > 100
    past, traded = flooded(settled, 1.0)
    assert past > 100  # without the brake it does


# --- the owner's decisions ----------------------------------------------------------------------


def test_who_may_be_let_in(settled):
    young = world("harbour")
    young.step(10)
    with pytest.raises(ActionError, match="30 days"):
        young.act("open_link", partner="valley", goods=GOODS)
    sim = opened(settled, "harbour")
    for args in (
        {"partner": "harbour", "goods": GOODS},
        {"partner": "Valley", "goods": GOODS},
        {"partner": "valley", "goods": []},
        {"partner": "valley", "goods": "food"},
        {"partner": "valley", "goods": ["coin"]},
        {"partner": "valley", "goods": {"food": "coin"}},
        {"partner": "valley", "goods": ["plasma"]},
        {"partner": "valley", "goods": {"a": "food", "b": "food"}},
        {"partner": "valley", "goods": GOODS, "series": 0},
    ):
        before = sim.world.state_hash()
        with pytest.raises(ActionError):
            sim.act("open_link", **args)
        assert sim.world.state_hash() == before
    sim.act("open_link", partner="valley", goods=GOODS)
    with pytest.raises(ActionError, match="close it first"):
        sim.act("open_link", partner="valley", goods=GOODS)
    for i in range(port.MOST_LINKS - 1):
        sim.act("open_link", partner=f"w{i}", goods=GOODS)
    with pytest.raises(ActionError, match="at most"):
        sim.act("open_link", partner="one_more", goods=GOODS)


def test_a_trial_ends_only_after_a_while_with_goods_both_ways(pair):
    a, b = pair
    with pytest.raises(ActionError, match="30 more days"):
        b.act("trust_link", partner="harbour")
    lonely = Simulation(from_save(json.loads(json.dumps(to_save(b.world)))))
    lonely.step(31)
    with pytest.raises(ActionError, match="both ways"):
        lonely.act("trust_link", partner="harbour")
    trade(a, b, 60)
    assert the_link(b).gave and the_link(b).got
    b.act("trust_link", partner="harbour")
    assert not the_link(b).trial


def test_paused_means_nothing_is_heard_or_sent(valley):
    valley.step()
    valley.act("pause_link", partner="harbour", why="to think")
    with pytest.raises(link.LinkError, match="paused"):
        say(valley, 1)
    valley.step(3)
    assert the_link(valley).letter is None
    valley.act("resume_link", partner="harbour")
    assert say(valley, 1) == "heard"  # the partner kept sending it


def test_what_is_normal_is_measured_without_trade(pair):
    a, b = pair
    normal = dict(b.world.port.normal)
    trade(a, b, 60)
    assert b.world.port.normal == normal
    with pytest.raises(ActionError, match="no trade"):
        b.act("take_stock")
    b.act("close_link", partner="harbour", why="to measure")
    while b.world.ledger.holdings(PORT).keys() - {Asset.COIN} and b.day < 400:
        b.step()
    b.step(30)
    b.act("take_stock")
    assert b.world.port.normal != normal
    assert replays(b)


def test_players_cant_run_the_port_and_nobody_can_write_a_letter_by_hand(valley):
    letter = {"series": 1, "number": 1, "goods": {}, "asks": {}, "prices": {}}
    with pytest.raises(ActionError, match="signed letter"):
        valley.act("hear_link", partner="harbour", letter=letter)
    cfg = load_scenario(SCENARIOS / "shared_town.toml")
    sim = Simulation.from_scenario(replace(cfg, port=PortConfig("town")))
    ada = sim.join("ada")
    sim.step(31)
    for action in sorted(port.ACTIONS - port.LETTERS):
        with pytest.raises(ActionError, match="only whoever runs"):
            ada.act(action)
    sim.act("open_link", partner="valley", goods=["food"])
    assert ada.port()["links"]["valley"]["trial"]


def test_what_if_replays_are_refused_once_letters_have_crossed(pair):
    a, b = pair
    trade(a, b, 30)
    quest = next(iter(b.contracts()), None)
    assert quest is not None
    assert b.verify(quest.id) == []
    with pytest.raises(ActionError, match="what-if"):
        b.but_for(quest.id)


def test_the_status_says_how_it_stands(pair):
    a, b = pair
    trade(a, b, 50)
    now = b.port()
    assert json.loads(json.dumps(now)) == now
    assert now["links"]["harbour"]["taken"] == dict(sorted(the_link(b).taken.items()))
    assert 0 <= now["goods"]["food"]["from_abroad"] < 0.5
    assert 0 <= now["goods"]["food"]["may_come_in"] <= 1


def test_a_letter_names_nobody(pair):
    """Test 7 of the design."""
    a, b = pair
    trade(a, b, 30)
    for sim, other in ((a, "valley"), (b, "harbour")):
        letter = the_link(sim, other).letter
        assert set(letter) == {"series", "number", "goods", "asks", "prices"}
        names = {*letter["goods"], *letter["asks"], *letter["prices"]}
        assert names <= set(GOODS)


def test_the_log_keeps_its_own_copy_of_a_letter(valley):
    valley.step()
    say(valley, 1, asks={"tools": 3})
    kept = copy.deepcopy(valley.world.actions)
    valley.step(3)
    assert valley.world.actions == kept

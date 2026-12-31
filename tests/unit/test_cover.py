# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""Insurers: premiums in, claims out, and what happens when everyone claims at once."""

import pytest

from questless import Simulation
from questless.charter import CharteringConfig, parse_charter
from questless.config import ConfigError, load_raw, parse_scenario
from questless.persistence import from_save, to_save
from questless.sim import institutions as kit
from questless.sim.entities import DailyRecord
from questless.sim.world import build_world
from tests.conftest import SCENARIOS
from tests.unit.test_institutions import charter, wallet

MUTUAL = {
    "name": "Player Mutual",
    "treasury": 100,
    "staff": {"title": "underwriter", "seats": 1, "wage": 1},
    "cover": {"premium": 2, "pays": 6, "most_days": 3, "wait_days": 0},
    "if_it_fails": {"grace_days": 3, "pay_first": ["members"], "remainder": "founder"},
}


def town(**changes) -> Simulation:
    raw = load_raw(SCENARIOS / "baseline.toml")
    raw["institutions"] = {"mutual": charter(MUTUAL, **changes)}
    return Simulation(build_world(parse_scenario(raw)))


def worked(sim: Simulation, index: int, *made: int, slack: bool = False):
    """Give someone a history: 20 days at 4 units a day, then ``made``."""
    npc = sim.world.npcs_in_order()[index]
    trade = sim.world.config.professions[npc.profession]
    good = next(iter((*trade.output, *trade.recipes)))
    npc.history.clear()
    for n in [4] * 20 + list(made):
        npc.history.append(DailyRecord(0, produced={good: n} if n else {}, slack=slack))
    return npc


def insured(sim: Simulation, npc) -> kit.Institution:
    inst = sim.world.institutions["mutual"]
    inst.members[npc.id] = kit.Member(0, str(npc.profession))
    return inst


def idle(sim: Simulation, *made: int, slack: bool = False) -> bool:
    npc = worked(sim, 0, *made, slack=slack)
    return kit.out_of_work(sim.world, npc, kit.usual_work(sim.world, npc))


def test_only_a_real_drop_in_work_counts():
    sim = town()
    assert not idle(sim, *[4] * 7)
    assert not idle(sim, *[2] * 7)
    assert idle(sim, *[1] * 7)
    assert not idle(sim, *[0] * 7, slack=True)  # chose to hold back
    npc = sim.world.npcs_in_order()[0]
    npc.history.clear()
    assert not kit.usual_work(sim.world, npc)


def test_claims_are_paid_for_at_most_so_many_days():
    sim = town()
    npc = worked(sim, 0, *[0] * 7)
    inst = insured(sim, npc)
    before = wallet(sim.world, npc.id)
    for _ in range(5):
        kit._insure(sim.world, inst)
    assert wallet(sim.world, npc.id) == before + 3 * 6


def test_nobody_can_claim_before_the_wait_is_over():
    sim = town(cover__wait_days=1)
    npc = worked(sim, 0, *[0] * 7)
    inst = insured(sim, npc)
    before = wallet(sim.world, npc.id)
    kit._insure(sim.world, inst)
    assert wallet(sim.world, npc.id) == before


def test_whoever_cant_pay_the_premium_loses_cover():
    sim = town()
    npc = worked(sim, 0, *[4] * 7)
    inst = insured(sim, npc)
    sim.world.tick = 7
    other = sim.world.npcs_in_order()[1].id
    kit.pay(sim.world, npc.id, other, wallet(sim.world, npc.id) - 2, "test")
    kit._collect_premiums(sim.world, inst)
    assert npc.id in inst.members and wallet(sim.world, npc.id) == 0
    sim.world.tick = 14
    kit._collect_premiums(sim.world, inst)
    assert npc.id not in inst.members


def test_claims_it_cant_pay_are_owed_and_come_first_if_it_fails():
    sim = town(treasury=8)
    npc = worked(sim, 0, *[0] * 7)
    inst = insured(sim, npc)
    kit._insure(sim.world, inst)
    kit._insure(sim.world, inst)
    assert inst.unpaid_claims == {npc.id: 4}
    assert kit.own_money(sim.world, inst) == -4
    kit.check(sim.world)
    kit.wind_up(sim.world, inst, "failed")
    assert inst.owed == 4


def test_a_new_trade_or_a_long_bad_spell_doesnt_change_what_usual_means():
    sim = town(cover__most_days=100)
    npc = worked(sim, 0, *[0] * 7)
    inst = insured(sim, npc)
    for _ in range(40):  # longer than anyone's history, which holds only the bad days by then
        kit._insure(sim.world, inst)
        npc.history.append(DailyRecord(0))
    assert inst.members[npc.id].claimed == 40
    trades = list(sim.world.config.professions)
    npc.profession = next(t for t in trades if t != npc.profession)
    kit._insure(sim.world, inst)
    assert inst.members[npc.id].claimed == 0


def test_a_claim_counts_once_however_long_it_waits():
    sim = town(treasury=100)
    inst = insured(sim, worked(sim, 0, *[0] * 7))
    kit.pay(sim.world, inst.account, "town", kit.cash(sim.world, inst), "test")
    for _ in range(3):
        kit._insure(sim.world, inst)
        assert inst.today["claims_made"] == 6
    assert sum(inst.unpaid_claims.values()) == 18


def test_a_premium_is_taken_off_what_the_member_is_owed():
    sim = town()
    npc = worked(sim, 0, *[0] * 7)
    inst = insured(sim, npc)
    inst.unpaid_claims[npc.id] = 5
    before = wallet(sim.world, npc.id)
    sim.world.tick = 7
    kit._collect_premiums(sim.world, inst)
    assert inst.unpaid_claims == {npc.id: 3} and wallet(sim.world, npc.id) == before


def test_a_founder_cant_pocket_premiums():
    def played(cover: dict | None) -> int:
        raw = load_raw(SCENARIOS / "baseline.toml")
        sim = Simulation(build_world(parse_scenario(raw)))
        sim.step(21)
        if cover:
            sim.found("mine", {**MUTUAL, "cover": cover})
        sim.step(60)
        if cover:
            joined = sum(s.institutions["mine"].premiums for s in sim.world.stats[21:])
            assert bool(joined) == (cover["pays"] == 6)
            sim.close("mine")
        return wallet(sim.world, "player")

    honest = played({"premium": 1, "pays": 6, "most_days": 30, "wait_days": 14})
    greedy = played({"premium": 30, "pays": 10**6, "most_days": 1, "wait_days": 365})
    assert max(honest, greedy) <= played(None)


@pytest.mark.parametrize("kind", ["failed", "closing"])
def test_unused_premiums_go_back_however_it_ends(kind):
    sim = town(treasury=100)
    npc = worked(sim, 0, *[4] * 7)
    inst = insured(sim, npc)
    inst.members[npc.id].paid_in, inst.members[npc.id].received = 50, 10
    inst.unpaid_claims[npc.id] = 15
    before = wallet(sim.world, npc.id)
    kit.wind_up(sim.world, inst, kind)
    assert wallet(sim.world, npc.id) == before + 15 + 25
    assert "refunded" in [e.kind for e in sim.world.institution_events]


@pytest.mark.parametrize("cash", [0, 3])
def test_a_refund_is_reported_only_as_far_as_it_was_paid(cash):
    sim = town(treasury=100)
    inst = sim.world.institutions["mutual"]
    for npc in sim.world.npcs_in_order()[:10]:
        inst.members[npc.id] = kit.Member(0, str(npc.profession), paid_in=5)
    kit.pay(sim.world, inst.account, "town", kit.cash(sim.world, inst) - cash, "test")
    kit.wind_up(sim.world, inst, "failed")
    told = [e.facts for e in sim.world.institution_events if e.kind == "refunded"]
    assert len(told) == bool(cash)
    if told:
        assert told[0]["coin"] == cash and told[0]["due"] == 50 and told[0]["count"] <= cash


def test_a_member_whose_cover_is_used_up_pays_nothing():
    sim = town()
    npc = worked(sim, 0, *[0] * 7)
    inst = insured(sim, npc)
    inst.members[npc.id].idle, inst.members[npc.id].claimed = True, 3
    before = wallet(sim.world, npc.id)
    sim.world.tick = 7
    kit._collect_premiums(sim.world, inst)
    assert npc.id in inst.members and wallet(sim.world, npc.id) == before


def test_people_pick_the_best_value():
    raw = load_raw(SCENARIOS / "baseline.toml")
    dear = {**MUTUAL, "cover": {"premium": 1, "pays": 5, "most_days": 30, "wait_days": 0}}
    good = {**MUTUAL, "cover": {"premium": 1, "pays": 6, "most_days": 30, "wait_days": 0}}
    raw["institutions"] = {"a": dear, "b": good}
    sim = Simulation(build_world(parse_scenario(raw)))
    sim.step(25)
    a, b = (sim.world.institutions[i] for i in "ab")
    assert len(b.members) > 10 > len(a.members)


def test_a_mine_collapse_breaks_the_insurer_and_it_asks_for_help_first():
    sim = Simulation.from_scenario(SCENARIOS / "insured_town.toml")
    sim.step(60)
    assert sim.institutions()["mutual"]["books"]["own_money"] > 300  # richer than it began
    sim.step(40)
    inst = sim.world.institutions["mutual"]
    assert not inst.is_open
    appeal = sim.appeals()[0]
    assert (
        60
        < appeal.posted
        < next(e.tick for e in sim.world.institution_events if e.kind == "failed")
    )
    assert "in premiums" in " ".join(sim.why_failed("mutual"))
    assert sim.verify_failure("mutual") == [] == sim.verify_appeal(appeal.id)
    assert from_save(to_save(sim.world)).state_hash() == sim.world.state_hash()


def test_an_underwriter_who_refuses_the_trades_at_risk_keeps_the_insurer_open():
    sim = Simulation.from_scenario(SCENARIOS / "insured_town.toml")
    sim.take_post("mutual")
    asked = 0
    for _ in range(120):
        for q in sim.agenda():
            asked += 1
            if q["facts"]["job"] in ("miner", "blacksmith"):
                sim.decide(q["id"], "refuse")
        sim.step()
    inst = sim.world.institutions["mutual"]
    assert asked > 20 and inst.is_open and inst.members
    assert sim.post_record("mutual").by_the_book["standing"] != "open"


def test_a_cover_charter_is_checked():
    law = CharteringConfig()
    for changes, message in (
        ({"cover__premium": 0}, "premium"),
        ({"cover__most_days": 366}, "at most 365"),
        ({"if_it_fails__pay_first": []}, "members"),
    ):
        with pytest.raises(ConfigError, match=message):
            parse_charter(charter(MUTUAL, **changes), "charter", law)

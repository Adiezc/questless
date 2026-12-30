# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""Posts: a player holds an institution's job, inside the limits of its charter."""

import pytest

from questless import Simulation
from questless.config import load_raw, parse_scenario
from questless.persistence import from_save, to_save
from questless.player import ActionError
from questless.sim import institutions as kit
from questless.sim.entities import PLAYER
from questless.sim.world import build_world
from tests.conftest import SCENARIOS
from tests.unit.test_institutions import BANK, COURT, UNIVERSITY, charter, wallet


def town(**changes) -> Simulation:
    raw = load_raw(SCENARIOS / "baseline.toml")
    raw["institutions"] = {
        "bank": BANK,
        "court": COURT,
        "school": charter(UNIVERSITY, courses__places=1),
    }
    raw.update(changes)
    return Simulation(build_world(parse_scenario(raw)))


def until_waiting(sim: Simulation, kind: str) -> dict:
    for _ in range(200):
        for q in sim.agenda():
            if q["kind"] == kind and q["person"] and not q["barred"]:
                return q
        sim.step()
    raise AssertionError(f"no {kind} to decide")


def in_court(sim: Simulation, held: int = 100, owed: int = 50) -> str:
    """One case waiting for the judge, against a borrower holding ``held`` coin."""
    world = sim.world
    borrower = world.npcs_in_order()[0].id
    other = world.npcs_in_order()[1].id
    have = wallet(world, borrower)
    kit.pay(world, borrower, other, max(have - held, 0), "test")
    kit.pay(world, other, borrower, max(held - have, 0), "test")
    world.institutions["bank"].loans["l"] = kit.Loan(
        "l", borrower, owed, 0, 0, kit.LoanStatus.IN_COURT, "court"
    )
    return borrower


def test_a_seat_that_is_never_used_changes_nothing():
    idle, plain = town(), town()
    idle.take_post("bank")
    idle.step(40)
    plain.step(40)
    assert idle.player() == plain.player()
    assert [s.hungry_npcs for s in idle.world.stats] == [s.hungry_npcs for s in plain.world.stats]
    assert idle.institutions()["bank"]["books"] == plain.institutions()["bank"]["books"]


def test_the_player_is_paid_only_on_days_a_decision_is_carried_out():
    sim = town()
    sim.take_post("bank")
    q = until_waiting(sim, "loan")
    before = sim.player()["coin"]
    sim.decide(q["id"], "lend")
    sim.step()
    assert sim.player()["coin"] == before + 1
    sim.step(3)
    assert sim.player()["coin"] == before + 1
    assert sim.post_record("bank").days_worked == 1


def test_a_refused_borrower_gets_nothing_from_this_bank():
    sim = town()
    sim.take_post("bank")
    q = until_waiting(sim, "loan")
    twin = Simulation(from_save(to_save(sim.world)))
    sim.decide(q["id"], "refuse")
    sim.step()
    twin.step()

    def borrowers(s: Simulation) -> set[str]:
        return {b.borrower for b in s.world.institutions["bank"].loans.values()}

    assert q["person"] in borrowers(twin)
    assert q["person"] not in borrowers(sim)
    assert any("refused" in line for line in sim.institution_news("bank"))


def test_a_judge_can_be_gentler_than_the_usual_rule_but_not_harsher():
    sim = town()
    borrower = in_court(sim)
    sim.take_post("court")
    (q,) = sim.agenda()
    assert q["usual"] == {"choice": "rule", "pay_now": 50, "days": 10}
    assert q["facts"]["could_pay_now"] == 50 and q["facts"]["filed"]
    for pay_now, days in ((51, 5), (-1, 5), (10, 0), (10, 11), (True, 5), (1.5, 5)):
        with pytest.raises(ActionError, match="whole number"):
            sim.decide(q["id"], "rule", pay_now=pay_now, days=days)
    sim.decide(q["id"], "rule", pay_now=20, days=4)
    kit._hear(sim.world, sim.world.institutions["court"])
    loan = sim.world.institutions["bank"].loans["l"]
    assert (loan.owed, loan.due, loan.status) == (30, 4, kit.LoanStatus.ORDERED)
    assert wallet(sim.world, borrower) == 75  # 20 towards the debt, 5 in costs
    assert "The player, judging at Player Court" in sim.institution_news("court")[-1]


@pytest.mark.parametrize("stake", ["founder", "rescuer"])
def test_a_judge_with_a_stake_must_leave_it_to_the_deputy(stake):
    sim = town()
    in_court(sim)
    bank = sim.world.institutions["bank"]
    if stake == "founder":
        bank.founder = PLAYER
    else:
        bank.rescues.append(kit.Rescue(PLAYER, 10, 10, 2, 30))
    sim.take_post("court")
    q = next(q for q in sim.agenda() if q["kind"] == "case")
    assert q["barred"]
    with pytest.raises(ActionError, match="can't decide this one"):
        sim.decide(q["id"], "rule")


def test_a_teacher_chooses_who_gets_the_place():
    sim = town()
    sim.take_post("school")
    until_waiting(sim, "place")
    questions = [q for q in sim.agenda() if q["kind"] == "place"]
    first, second = questions[:2]
    assert (first["usual"]["choice"], second["usual"]["choice"]) == ("admit", "turn_away")
    sim.decide(first["id"], "turn_away")
    sim.decide(second["id"], "admit")
    sim.step()
    assert list(sim.world.institutions["school"].students) == [second["person"]]


def test_decisions_last_one_day_and_replay_exactly():
    sim = town()
    sim.take_post("bank")
    q = until_waiting(sim, "loan")
    sim.decide(q["id"], "refuse")
    assert from_save(to_save(sim.world)).state_hash() == sim.world.state_hash()
    sim.step()
    assert not sim.world.institutions["bank"].desk.decisions
    sim.step(5)
    assert from_save(to_save(sim.world)).state_hash() == sim.world.state_hash()
    record = sim.post_record("bank")
    assert (record.decisions, record.days_worked, record.earned) == (1, 1, 1)
    assert record.conclusive


def test_one_post_at_a_time_and_only_where_there_is_one():
    sim = town()
    with pytest.raises(ActionError, match="don't hold a post"):
        sim.decide("loan:x", "lend")
    with pytest.raises(ActionError, match="don't hold a post"):
        sim.leave_post()
    assert sim.agenda() == []
    assert sim.take_post("court") == "judge"
    with pytest.raises(ActionError, match="already hold a post"):
        sim.take_post("bank")
    with pytest.raises(ActionError, match="isn't waiting"):
        sim.decide("loan:x", "lend")
    assert sim.leave_post() == "court"
    sim.take_post("bank")
    kit.wind_up(sim.world, sim.world.institutions["bank"], "failed")
    assert sim.agenda() == []  # the seat went with the bank


def test_a_world_can_keep_its_jobs_for_its_own_people():
    sim = town(chartering={"players_may_work": False})
    with pytest.raises(ActionError, match="doesn't let players hold posts"):
        sim.take_post("bank")


def test_a_stake_that_comes_up_after_deciding_voids_the_decision():
    sim = town()
    in_court(sim)
    sim.take_post("court")
    before = sim.player()["coin"]
    sim.decide("case:l", "rule", pay_now=0)
    sim.world.institutions["bank"].rescues.append(kit.Rescue(PLAYER, 10, 10, 2, 30))
    sim.step()
    assert not any("The player, judging" in line for line in sim.institution_news("court"))
    assert any("ruled that" in line for line in sim.institution_news("court"))
    assert sim.player()["coin"] == before


def test_a_gentle_ruling_never_moves_the_lenders_coin_to_the_court():
    sim = town()
    borrower = in_court(sim, held=60, owed=100)
    sim.take_post("court")
    sim.decide("case:l", "rule", pay_now=0)
    court = sim.world.institutions["court"]
    before = kit.cash(sim.world, court)
    kit._hear(sim.world, court)
    assert kit.cash(sim.world, court) == before
    assert wallet(sim.world, borrower) == 60


def test_leaving_the_numbers_out_means_the_usual_ruling_even_if_the_borrower_earns_more():
    sim = town()
    borrower = in_court(sim, held=40, owed=100)
    sim.take_post("court")
    sim.decide("case:l", "rule")
    kit.pay(sim.world, sim.world.npcs_in_order()[1].id, borrower, 60, "test")
    kit._hear(sim.world, sim.world.institutions["court"])
    assert sim.world.institutions["bank"].loans["l"].owed == 30


def test_a_judge_sees_every_case_before_ruling():
    sim = Simulation.from_scenario(SCENARIOS / "chartered_town.toml", seed=0)
    sim.take_post("court")
    seen = ruled = 0
    for _ in range(200):
        names = {q["person"] for q in sim.agenda()}
        old = len(sim.world.institution_events)
        sim.step()
        for e in sim.world.institution_events[old:]:
            if e.kind == "ruling":
                ruled += 1
                seen += e.facts["borrower"] in names
    assert ruled > 5
    assert seen == ruled


def test_refusing_everyone_else_stops_loans_nobody_listed():
    sim = town()
    sim.take_post("bank")
    for _ in range(60):
        for q in sim.agenda():
            sim.decide(q["id"], "refuse")
        sim.step()
    assert sim.world.institutions["bank"].lent == 0
    assert 0 < sim.post_record("bank").days_worked < 60  # no pay for days when nobody asked


def test_turning_away_someone_with_no_chance_of_a_place_earns_nothing():
    sim = town()
    sim.take_post("school")
    until_waiting(sim, "place")
    last = [q for q in sim.agenda() if q["kind"] == "place"][-1]
    assert last["usual"]["choice"] == "turn_away"
    before = sim.player()["coin"]
    sim.decide(last["id"], "turn_away")
    assert next(q for q in sim.agenda() if q["id"] == last["id"])["decided"]
    sim.step()
    assert sim.player()["coin"] == before


def test_a_deputy_in_court_keeps_the_protected_coin_after_handing_over_the_wage():
    sim = town()
    borrower = in_court(sim, held=30, owed=100)
    court = sim.world.institutions["court"]
    court.staff = [borrower]
    sim.take_post("court")
    sim.decide("case:l", "rule")
    kit._pay_staff(sim.world, court)
    kit._hear(sim.world, court)
    kit._pay_player(sim.world, court)
    assert wallet(sim.world, borrower) == 30
    assert court.player_pay == 1

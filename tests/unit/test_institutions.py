# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""The institution kit: banks, courts and universities built from one charter format, each of
which must be able to fail without anyone's coin going missing."""

import copy
import dataclasses

import pytest

from questless import Simulation
from questless.charter import CharteringConfig, charter_dict, parse_charter
from questless.config import ConfigError, load_raw, load_scenario, parse_scenario, to_dict
from questless.persistence import from_save, to_save
from questless.player import ActionError
from questless.sim import institutions as kit
from questless.sim.entities import TOWN
from questless.sim.institutions import Loan, LoanStatus, Standing
from questless.sim.ledger import Asset
from questless.sim.world import World, build_world
from tests.conftest import SCENARIOS

COIN = Asset.COIN

BANK = {
    "name": "Player Bank",
    "treasury": 200,
    "staff": {"title": "teller", "seats": 1, "wage": 1},
    "deposits": {"fee_share": 0.5},
    "loans": {"limit": 200, "fee": 0.1, "days": 20, "repay_share": 0.5, "keep_share": 0.4},
    "if_it_fails": {"grace_days": 3, "pay_first": ["savers"], "remainder": "founder"},
}
COURT = {
    "name": "Player Court",
    "treasury": 100,
    "staff": {"title": "judge", "seats": 1, "wage": 1},
    "hearings": {"per_day": 1, "fee": 5, "protects": 30, "order_days": 10},
    "if_it_fails": {"grace_days": 3, "remainder": "founder"},
}
UNIVERSITY = {
    "name": "Player University",
    "treasury": 100,
    "staff": {"title": "lecturer", "seats": 1, "wage": 1},
    "courses": {
        "tuition": 30,
        "days": 10,
        "skill_gain": 0.1,
        "places": 3,
        "study_share": 0.5,
    },
    "if_it_fails": {"grace_days": 3, "pay_first": ["students"], "remainder": "founder"},
}


def charter(base: dict, **changes) -> dict:
    out = copy.deepcopy(base)
    for path, value in changes.items():
        table = out
        *parents, key = path.split("__")
        for p in parents:
            table = table[p]
        table[key] = value
    return out


def town(**institutions: dict) -> World:
    """The baseline town with the given institutions, founded by the town."""
    raw = load_raw(SCENARIOS / "baseline.toml")
    raw["institutions"] = institutions
    return build_world(parse_scenario(raw))


def wallet(world: World, who: str) -> int:
    return world.ledger.balance(who, COIN)


def set_wallet(world: World, who: str, coin: int) -> None:
    """Give ``who`` exactly ``coin``, with the town making up the difference."""
    gap = coin - wallet(world, who)
    src, dst = (TOWN, who) if gap > 0 else (who, TOWN)
    world.ledger.transfer(src, dst, COIN, abs(gap), tick=world.tick, reason="test")


def owe(world: World, bank: str, who: str, coin: int, due: int = 0) -> Loan:
    """A loan already made, with the coin already spent."""
    inst = world.institutions[bank]
    loan = Loan(f"{bank}-test-{who}", who, coin, 0, due)
    inst.loans[loan.id] = loan
    world.ledger.transfer(inst.account, TOWN, COIN, coin, tick=world.tick, reason="test")
    return loan


def evening(world: World) -> None:
    start = {n.id: wallet(world, n.id) for n in world.npcs_in_order()}
    kit.evening(world, start, {})


# --- charters ------------------------------------------------------------------------------------


@pytest.mark.parametrize("base", [BANK, COURT, UNIVERSITY])
def test_a_charter_round_trips(base):
    law = CharteringConfig()
    parsed = parse_charter(base, "c", law)
    assert parse_charter(charter_dict(parsed), "c", law) == parsed


def test_one_institution_can_have_every_duty():
    both = {**BANK, **{k: UNIVERSITY[k] for k in ("courses",)}, "hearings": COURT["hearings"]}
    both["if_it_fails"] = {
        "grace_days": 3,
        "pay_first": ["students", "savers"],
        "remainder": "town",
    }
    world = town(everything=both)
    world.step(60)
    assert world.institutions["everything"].charter.duties == (
        "deposits",
        "loans",
        "hearings",
        "courses",
    )
    assert world.institutions["everything"].savings


@pytest.mark.parametrize(
    ("base", "changes", "message"),
    [
        (BANK, {"if_it_fails__pay_first": []}, "everyone whose money it holds"),
        (BANK, {"if_it_fails__pay_first": ["savers", "savers"]}, "everyone whose money"),
        (BANK, {"if_it_fails__remainder": "me"}, "remainder"),
        (BANK, {"loans__fee": 0.9}, "allows at most 0.25"),
        (BANK, {"staff__wage": 0}, "at least 1"),
        (COURT, {"hearings__protects": 0}, "at least 20"),
        (UNIVERSITY, {"courses__skill_gain": 0.5}, "teach at most 0.1"),
        (UNIVERSITY, {"courses__places": 500}, "at most 10"),
        (BANK, {"vault": 3}, "unknown keys"),
        (BANK, {"name": " "}, "expected some text"),
    ],
)
def test_bad_charters_are_refused(base, changes, message):
    with pytest.raises(ConfigError, match=message):
        parse_charter(charter(base, **changes), "c", CharteringConfig())


def test_a_charter_must_say_what_happens_if_it_fails():
    silent = {k: v for k, v in BANK.items() if k != "if_it_fails"}
    with pytest.raises(ConfigError, match="if_it_fails"):
        parse_charter(silent, "c", CharteringConfig())


def test_a_charter_needs_a_duty():
    idle = {k: v for k, v in COURT.items() if k != "hearings"}
    with pytest.raises(ConfigError, match="at least one duty"):
        parse_charter(idle, "c", CharteringConfig())


def test_the_town_pays_for_the_institutions_it_founds():
    plain, chartered = town(), town(bank=BANK, court=COURT)
    assert chartered.ledger.total(COIN) == plain.ledger.total(COIN)
    assert wallet(chartered, TOWN) == wallet(plain, TOWN) - 300
    with pytest.raises(ConfigError, match=r"town\.treasury"):
        town(bank=charter(BANK, treasury=10**6))


def test_the_scenario_round_trips_with_its_law():
    raw = load_raw(SCENARIOS / "chartered_town.toml")
    raw["chartering"] = {"max_per_player": 1}
    cfg = parse_scenario(raw)
    assert parse_scenario(to_dict(cfg)) == cfg
    assert cfg.law.max_per_player == 1


def test_any_world_can_have_them():
    raw = load_raw(SCENARIOS / "station.toml")
    raw["institutions"] = {"credit": BANK, "tribunal": COURT, "academy": UNIVERSITY}
    world = build_world(parse_scenario(raw))
    world.step(60)
    assert any(e.kind == "graduated" for e in world.institution_events)
    assert world.institutions["credit"].savings


# --- the shipped town ----------------------------------------------------------------------------


def test_a_year_in_the_chartered_town():
    """Every duty gets used, all three survive, and the run replays exactly."""
    sim = Simulation.from_scenario(SCENARIOS / "chartered_town.toml")
    sim.step(365)
    world = sim.world
    assert {i.standing for i in world.institutions.values()} == {Standing.OPEN}
    kinds = {e.kind for e in world.institution_events}
    assert {"graduated", "ruling"} <= kinds
    assert world.institutions["bank"].savings
    assert world.institutions["bank"].lent > 50
    assert from_save(to_save(world)).state_hash() == world.state_hash()


# --- the bank ------------------------------------------------------------------------------------


def test_wages_never_come_out_of_savings():
    world = town(bank=charter(BANK, treasury=0))
    bank = world.institutions["bank"]
    saver = world.npcs_in_order()[0].id
    set_wallet(world, saver, 0)
    world.ledger.transfer(TOWN, bank.account, COIN, 50, tick=0, reason="test")
    bank.savings[saver] = 50
    evening(world)
    assert wallet(world, bank.account) >= 50
    assert bank.working == 0
    assert bank.trouble_days == 1


def test_lending_keeps_the_promised_share_of_savings():
    world = town(bank=charter(BANK, treasury=0, loans__keep_share=1.0))
    bank = world.institutions["bank"]
    world.ledger.transfer(TOWN, bank.account, COIN, 500, tick=0, reason="test")
    bank.savings[world.npcs_in_order()[0].id] = 500
    for npc in world.npcs_in_order():  # everyone's kit is broken and nobody can replace it
        npc.tool_condition = 0.0
        held = world.ledger.holdings(npc.id)
        equipment = world.config.professions[npc.profession].equipment
        if equipment in held:
            world.ledger.consume(npc.id, equipment, held[equipment], tick=0, reason="test")
        set_wallet(world, npc.id, 0)
    assert not kit.lend(world)
    bank.charter = dataclasses.replace(
        bank.charter, loans=dataclasses.replace(bank.charter.loans, keep_share=0.4)
    )
    lent = kit.lend(world)
    assert lent
    assert wallet(world, bank.account) >= 200


def test_savings_still_count_for_the_levy_and_inequality():
    """Otherwise a bank would be a place to hide from the levy."""
    world = town(bank=BANK)
    npc = world.npcs_in_order()[0].id
    set_wallet(world, npc, 500)
    before = world._coin_owned()
    bank = world.institutions["bank"]
    world.ledger.transfer(npc, bank.account, COIN, 400, tick=0, reason="test")
    bank.savings[npc] = 400
    assert world._coin_owned() == before


def test_loan_fees_reach_savers():
    world = town(bank=BANK)
    bank = world.institutions["bank"]
    a, b = (n.id for n in world.npcs_in_order()[:2])
    world.ledger.transfer(TOWN, bank.account, COIN, 400, tick=0, reason="test")
    bank.savings = {a: 300, b: 100}
    kit._share_fee(world, bank, 8)  # half of it is theirs
    assert bank.savings == {a: 303, b: 101}


def test_a_bank_run_ends_the_bank_and_every_coin_is_accounted_for():
    sim = Simulation.from_scenario(SCENARIOS / "bank_run.toml")
    sim.step(240)  # check_invariants runs every day
    world, bank = sim.world, sim.world.institutions["bank"]
    kinds = [e.kind for e in world.institution_events if e.institution == "bank"]
    assert kinds.index("written_off") < kinds.index("run") <= kinds.index("refused")
    assert kinds.index("refused") < kinds.index("failed") < kinds.index("closed")
    failed = next(e for e in world.institution_events if e.kind == "failed")
    assert bank.repaid + bank.owed == failed.facts["owed"]
    assert bank.owed > 0  # savers really lost something
    assert bank.owed <= bank.lost  # and no more than went on bad loans
    assert wallet(world, bank.account) == 0
    # The others outlive it.
    assert world.institutions["court"].is_open
    assert world.institutions["university"].is_open


def test_why_it_failed_is_read_from_the_books_and_forgery_is_caught():
    sim = Simulation.from_scenario(SCENARIOS / "bank_run.toml")
    sim.step(150)
    why = sim.why_failed("bank")
    assert any("bad loans" in line for line in why)
    assert "failed after 5 days" in why[-1]
    assert sim.verify_failure("bank") == []
    bank = sim.world.institutions["bank"]
    bank.why = (dataclasses.replace(bank.why[0], value=bank.why[0].value + 1), *bank.why[1:])
    assert sim.verify_failure("bank")


def test_a_gift_stops_a_run():
    """The same bank on the same day, saved by far less than its savers are asking for."""
    sim = Simulation.from_scenario(SCENARIOS / "bank_run.toml")
    while not any(e.kind == "run" for e in sim.world.institution_events):
        sim.step()
    asked = next(e for e in sim.world.institution_events if e.kind == "run").facts["wanted"]
    assert sim.player()["coin"] == 600 < asked / 5
    sim.support("bank", 400)
    sim.step(20)
    assert sim.world.institutions["bank"].is_open
    assert sim.world.institutions["bank"].trouble_days == 0


def test_what_is_left_is_paid_in_the_charters_order():
    mixed = charter(BANK, treasury=0)
    mixed["courses"] = UNIVERSITY["courses"]
    for first, second in (("savers", "students"), ("students", "savers")):
        mixed["if_it_fails"]["pay_first"] = [first, second]
        world = town(both=mixed)
        inst = world.institutions["both"]
        a, b = (n.id for n in world.npcs_in_order()[:2])
        world.ledger.transfer(TOWN, inst.account, COIN, 40, tick=0, reason="test")
        inst.savings = {a: 30}
        inst.students = {b: kit.Student(30, 10, 10)}
        kit.wind_up(world, inst, "failed")
        assert inst.owed == 20
        assert inst.claims[first] == {}
        assert sum(inst.claims[second].values()) == 20


# --- the court -----------------------------------------------------------------------------------


def test_a_ruling_uses_what_the_borrower_holds_and_protects_the_rest():
    world = town(bank=BANK, court=COURT)
    who = world.npcs_in_order()[0].id
    set_wallet(world, who, 100)
    loan = owe(world, "bank", who, 60)
    loan.status = LoanStatus.OVERDUE
    evening(world)
    ruling = next(e for e in world.institution_events if e.kind == "ruling")
    assert (ruling.facts["held"], ruling.facts["paid"], ruling.facts["left"]) == (100, 60, 0)
    assert wallet(world, who) == 35  # 100 - the debt - 5 costs
    assert loan.id not in world.institutions["bank"].loans


def test_someone_with_little_keeps_it_and_the_rest_is_forgiven_in_time():
    world = town(bank=BANK, court=COURT)
    who = world.npcs_in_order()[0].id
    set_wallet(world, who, 30)
    loan = owe(world, "bank", who, 60)
    loan.status = LoanStatus.OVERDUE
    evening(world)
    assert wallet(world, who) == 30
    assert loan.status is LoanStatus.ORDERED
    assert loan.due == world.tick + 10
    world.tick = loan.due
    evening(world)
    assert not world.institutions["bank"].loans
    assert world.institutions["bank"].lost == 60


def test_a_court_never_judges_a_case_it_brought():
    lender = {**BANK, "hearings": COURT["hearings"]}
    world = town(both=lender)
    who = world.npcs_in_order()[0].id
    set_wallet(world, who, 100)
    loan = owe(world, "both", who, 60)
    loan.status = LoanStatus.OVERDUE
    evening(world)
    assert loan.status is LoanStatus.OVERDUE
    assert not [e for e in world.institution_events if e.kind == "ruling"]


def test_a_court_without_money_closes_and_its_cases_go_back():
    world = town(bank=BANK, court=charter(COURT, treasury=0))
    who = world.npcs_in_order()[0].id
    loan = owe(world, "bank", who, 60, due=0)
    loan.status, loan.court = LoanStatus.IN_COURT, "court"
    world.step(3)
    court = world.institutions["court"]
    assert court.standing is Standing.CLOSED
    assert [e.kind for e in court.why] == ["staff_unpaid", "institution_failed"]
    world.step()
    assert loan.court is None
    assert loan.status is LoanStatus.OVERDUE


def test_the_court_goes_unpaid_when_the_town_is_short():
    world = town(court=charter(COURT, treasury=0, town_grant=1))
    npc = world.npcs_in_order()[0].id
    world.ledger.transfer(TOWN, npc, COIN, wallet(world, TOWN), tick=0, reason="test")
    evening(world)
    assert world.institutions["court"].trouble_days == 1


# --- the university ------------------------------------------------------------------------------


def test_a_course_costs_working_time_and_leaves_a_skill_behind():
    world = town(university=UNIVERSITY)
    world.step(3)
    student = next(iter(world.institutions["university"].students))
    npc = world.npcs[student]
    skill = npc.traits.skill
    assert kit.study_share(world, student) == 0.5
    world.step(10)
    assert npc.traits.skill == pytest.approx(skill + 0.1)
    world.step(400)
    assert max(n.traits.skill for n in world.npcs.values()) <= world.config.law.max_skill


def test_nobody_pays_for_a_course_that_cannot_pay_off():
    world = town(
        university=charter(UNIVERSITY, courses__skill_gain=0.0, courses__tuition=1, treasury=20)
    )
    world.step(40)
    university = world.institutions["university"]
    assert university.standing is Standing.CLOSED
    assert "income_short" in [e.kind for e in university.why]


def test_students_get_untaught_tuition_back():
    world = town(university=UNIVERSITY)
    world.step(5)
    university = world.institutions["university"]
    owed = {n: s.untaught for n, s in university.students.items()}
    assert owed
    before = {n: wallet(world, n) for n in owed}
    kit.wind_up(world, university, "failed")
    assert {n: wallet(world, n) - before[n] for n in owed} == owed


# --- players -------------------------------------------------------------------------------------


@pytest.fixture
def sim() -> Simulation:
    return Simulation.from_scenario(SCENARIOS / "baseline.toml")


def test_a_player_can_found_run_and_close_a_bank(sim):
    sim.found("mine", BANK)
    assert sim.player()["coin"] == 400
    sim.step(40)
    assert sim.institutions()["mine"]["owed_to_customers"] > 0
    sim.close("mine")
    sim.step(60)
    assert sim.institutions()["mine"]["standing"] == "closed"
    assert sim.institutions()["mine"]["owed_to_customers"] == 0
    assert sim.player()["coin"] > 400  # what was left came back
    assert from_save(to_save(sim.world)).state_hash() == sim.world.state_hash()


def test_the_log_keeps_the_charter_as_it_was(sim):
    mine = copy.deepcopy(BANK)
    sim.found("mine", mine)
    mine["staff"]["wage"] = 99
    assert sim.world.actions[0]["args"]["charter"]["staff"]["wage"] == 1


@pytest.mark.parametrize(
    ("inst_id", "changes", "message"),
    [
        ("mine", {"town_grant": 5}, "only the town"),
        ("mine", {"treasury": 10}, "at least 100"),
        ("mine", {"treasury": 601}, "costs 601"),
        ("Mine!", {}, "lowercase"),
        ("mine", {"loans__fee": 1.0}, "at most"),
    ],
)
def test_founding_is_limited(sim, inst_id, changes, message):
    with pytest.raises(ActionError, match=message):
        sim.found(inst_id, charter(BANK, **changes))
    assert not sim.world.institutions
    assert not sim.world.actions


def test_a_player_cannot_close_or_reuse_someone_elses():
    sim = Simulation.from_scenario(SCENARIOS / "chartered_town.toml")
    with pytest.raises(ActionError, match="didn't found"):
        sim.close("bank")
    with pytest.raises(ActionError, match="taken"):
        sim.found("bank", BANK)


def test_a_world_can_forbid_players_founding():
    raw = load_raw(SCENARIOS / "baseline.toml")
    raw["chartering"] = {"players_may_found": False}
    with pytest.raises(ActionError, match="doesn't let players"):
        Simulation(build_world(parse_scenario(raw))).found("mine", BANK)


def test_worlds_without_institutions_do_not_mention_them():
    cfg = load_scenario(SCENARIOS / "baseline.toml")
    world = build_world(cfg)
    world.step(3)
    assert "institutions" not in to_dict(cfg)
    assert "institutions" not in world.state_dict()


@pytest.mark.parametrize(
    ("base", "changes", "message"),
    [
        (UNIVERSITY, {"courses__days": 10**400}, "days: at most 365"),
        (BANK, {"loans__days": 366}, "days: at most 365"),
        (BANK, {"loans__write_off_days": 10**9}, "write_off_days: at most 365"),
        (COURT, {"if_it_fails__grace_days": 10**9}, "grace_days: at most 365"),
        (COURT, {"staff__wage": 10**400}, "wage: at most"),
        (COURT, {"hearings__fee": 21}, "fee: this world allows at most 20"),
        (BANK, {"name": "Bank\nDay 0: a lie"}, "one line"),
    ],
)
def test_charters_have_sane_limits(base, changes, message):
    with pytest.raises(ConfigError, match=message):
        parse_charter(charter(base, **changes), "charter", CharteringConfig())


@pytest.mark.parametrize(
    ("action", "args"),
    [
        ("found", ("x", None)),
        ("found", (["x"], BANK)),
        ("support", ([], 1)),
        ("rescue", ([], 1)),
        ("close", ({},)),
    ],
)
def test_odd_arguments_are_refused_not_crashed_on(action, args):
    sim = Simulation.from_scenario(SCENARIOS / "baseline.toml")
    with pytest.raises(ActionError):
        getattr(sim, action)(*args)
    assert not sim.world.actions


def test_a_court_that_cant_pay_its_judge_gives_its_cases_back():
    raw = load_raw(SCENARIOS / "baseline.toml")
    raw["institutions"] = {"bank": BANK, "court": COURT}
    world = build_world(parse_scenario(raw))
    bank, court = world.institutions["bank"], world.institutions["court"]
    borrower = world.npcs_in_order()[0].id
    bank.loans["l"] = kit.Loan("l", borrower, 10, 1, 0, kit.LoanStatus.IN_COURT, "court")
    court.working = 0
    kit._file_cases(world)
    assert bank.loans["l"].status is kit.LoanStatus.OVERDUE

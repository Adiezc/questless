# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""Appeals: an institution in trouble asks for help, and answering is a real risk."""

import dataclasses

import pytest

from questless import Simulation
from questless.config import load_raw, parse_scenario
from questless.persistence import from_save, to_save
from questless.player import ActionError
from questless.sim import institutions as kit
from questless.sim.appeals import AppealStatus
from questless.sim.entities import PLAYER
from questless.sim.ledger import Asset
from questless.sim.world import build_world
from tests.conftest import SCENARIOS
from tests.unit.test_institutions import BANK, COURT, UNIVERSITY, charter, wallet

COIN = Asset.COIN


def world_with(institutions: dict, **law) -> Simulation:
    raw = load_raw(SCENARIOS / "baseline.toml")
    raw["institutions"] = institutions
    raw["chartering"] = law
    return Simulation(build_world(parse_scenario(raw)))


def until_appeal(sim: Simulation, days: int = 200):
    for _ in range(days):
        if found := sim.appeals("open"):
            return found[0]
        sim.step()
    raise AssertionError("no appeal")


@pytest.fixture(scope="module")
def run_save() -> dict:
    """The bank run on the day the bank asks for help."""
    sim = Simulation.from_scenario(SCENARIOS / "bank_run.toml", seed=3)
    until_appeal(sim)
    return to_save(sim.world)


@pytest.fixture
def sim(run_save) -> Simulation:
    return Simulation(from_save(run_save))


def test_nobody_asks_for_help_in_a_calm_year():
    sim = Simulation.from_scenario(SCENARIOS / "chartered_town.toml")
    sim.step(365)
    assert sim.appeals() == []


def test_an_appeal_comes_before_the_failure_and_its_reasons_hold(sim):
    appeal = sim.appeals("open")[0]
    assert appeal.id == "bank-1"
    assert "bad loans" in " ".join(sim.explain_appeal("bank-1"))
    assert sim.verify_appeal("bank-1") == []
    sim.step(appeal.expected_failure - sim.day + 1)
    assert not sim.world.institutions["bank"].is_open
    assert appeal.status is AppealStatus.FAILED
    assert sim.verify_appeal("bank-1") == []
    appeal.why = (dataclasses.replace(appeal.why[0], value=1.5), *appeal.why[1:])
    assert sim.verify_appeal("bank-1")


@pytest.mark.parametrize(
    ("base", "changes"),
    [(COURT, {}), (UNIVERSITY, {"courses__tuition": 0, "courses__study_share": 0.5})],
)
def test_courts_and_universities_ask_before_their_money_runs_out(base, changes):
    sim = world_with({"it": charter(base, treasury=30, **changes)})
    appeal = until_appeal(sim)
    assert sim.world.institutions["it"].trouble_days == 0
    assert sim.verify_appeal(appeal.id) == []
    kinds = [e.kind for e in appeal.why]
    assert kinds == ["income_short", "appeal"]
    failed = until_closed(world_with({"it": charter(base, treasury=30, **changes)}))
    sim.rescue(appeal.id, appeal.left)
    assert until_closed(sim) > failed


def until_closed(sim: Simulation) -> int:
    while sim.world.institutions["it"].is_open:
        sim.step()
    return sim.day


def test_help_changes_what_happens_and_the_replay_without_it_shows_how(sim):
    appeal = sim.appeals("open")[0]
    assert sim.rescue("bank-1", appeal.asked) == 0
    assert appeal.status is AppealStatus.ANSWERED
    sim.step(20)
    fate = sim.without_help("bank")
    assert fate.failed is None
    assert fate.failed_without is not None
    assert fate.customers_lost_without > 0 == fate.customers_lost
    assert fate.helped_with == appeal.asked
    assert fate.conclusive
    assert from_save(to_save(sim.world)).state_hash() == sim.world.state_hash()


def test_a_rescued_bank_lends_again_but_only_carefully(sim):
    bank = sim.world.institutions["bank"]
    lent = bank.lent
    for _ in range(60):
        for appeal in sim.appeals("open"):
            if coin := min(appeal.left, sim.player()["coin"]):
                sim.rescue(appeal.id, coin)
        careful, before = bank.careful, bank.lent
        sim.step()
        if careful:
            assert bank.lent == before
    assert bank.is_open
    assert not bank.careful
    assert bank.lent > lent


def test_an_open_appeal_asks_for_what_the_books_say_today(sim):
    appeal = sim.appeals("open")[0]
    bank, books = sim.world.institutions["bank"], sim.world.stats
    sim.rescue("bank-1", 1)
    assert appeal.left == appeal.asked - 1
    while appeal.status is AppealStatus.OPEN and bank.is_open:
        sim.step()
        if appeal.status is AppealStatus.OPEN:
            today = books[-1].institutions["bank"].needed
            assert today and appeal.left == today + 10 * bank.wage_bill


def test_an_appeal_ends_once_the_books_are_sound_even_with_rescuers_unpaid(sim):
    appeal = sim.appeals("open")[0]
    sim.rescue("bank-1", 1)
    sim.support("bank", 599)  # a gift that fills the hole
    sim.step()
    bank = sim.world.institutions["bank"]
    assert bank.rescues and not sim.world.stats[-1].institutions["bank"].needed
    assert appeal.status is AppealStatus.ANSWERED
    with pytest.raises(ActionError, match="answered"):
        sim.rescue("bank-1", 1)


def test_a_court_with_a_grant_repays_but_keeps_ten_days_of_wages():
    sim = world_with({"court": charter(COURT, treasury=60, town_grant=5, staff__wage=5)})
    court = sim.world.institutions["court"]
    court.rescues.append(kit.Rescue(PLAYER, 105, 105, 21, 0))
    sim.step(30)
    assert court.rescues[0].principal < 105
    assert kit.own_money(sim.world, court) >= 45


def test_without_help_knows_a_closed_institution_from_an_open_one():
    sim = Simulation.from_scenario(SCENARIOS / "baseline.toml")
    sim.found("mine", charter(BANK, treasury=200))
    sim.support("mine", 50)
    sim.step(5)
    sim.close("mine")
    fate = sim.without_help("mine")
    assert (fate.fate, fate.fate_without) == ("closed", "closed")
    assert "closed by its founder" in fate.render("Mine")
    assert "open" not in fate.render("Mine")


def test_rescues_are_limited(sim):
    appeal = sim.appeals("open")[0]
    actions = len(sim.world.actions)
    for appeal_id, coin, message in (
        ("bank-9", 1, "no appeal"),
        ("bank-1", 0, "positive"),
        ("bank-1", appeal.asked + 1, "needs only"),
    ):
        with pytest.raises(ActionError, match=message):
            sim.rescue(appeal_id, coin)
    assert len(sim.world.actions) == actions
    sim.rescue("bank-1", appeal.asked)
    with pytest.raises(ActionError, match="answered, not open"):
        sim.rescue("bank-1", 1)


def rescued(coin: int = 100) -> Simulation:
    sim = world_with({"bank": BANK}, rescue_days=5)
    bank = sim.world.institutions["bank"]
    bank.rescues.append(kit.Rescue(PLAYER, coin, coin, coin // 5, 5))
    return sim


def test_a_rescuer_is_paid_back_with_thanks_once_there_is_coin_to_spare():
    sim = rescued()
    before = sim.player()["coin"]
    sim.step(5)
    assert sim.player()["coin"] == before  # not before rescue_days
    sim.step(3)
    assert sim.player()["coin"] == before + 120
    assert kit.own_money(sim.world, sim.world.institutions["bank"]) >= 30  # a month of wages


def test_repaying_a_rescuer_never_touches_the_month_of_wages():
    sim = rescued(1000)
    before = sim.player()["coin"]
    sim.step(8)
    assert before < sim.player()["coin"] < before + 200
    assert kit.own_money(sim.world, sim.world.institutions["bank"]) >= 25
    assert sim.world.institutions["bank"].rescues


def test_when_it_fails_customers_come_before_rescuers():
    sim = rescued()
    world, bank = sim.world, sim.world.institutions["bank"]
    saver = world.npcs_in_order()[0].id
    bank.savings[saver] = 150  # its 200 coin covers this and half the rescue
    before, player = wallet(world, saver), wallet(world, PLAYER)
    kit.wind_up(world, bank, "failed")
    assert wallet(world, saver) == before + 150
    assert wallet(world, PLAYER) == player + 50
    assert any("lost 50 coin" in line for line in sim.institution_news("bank"))


def test_closing_your_own_bank_ends_its_appeal():
    raw = load_raw(SCENARIOS / "baseline.toml")
    sim = Simulation(build_world(parse_scenario(raw)))
    sim.found("mine", charter(UNIVERSITY, courses__tuition=0, treasury=100, staff__wage=5))
    until_appeal(sim)
    sim.close("mine")
    assert sim.appeals()[0].status is AppealStatus.WITHDRAWN

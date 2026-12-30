# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""Tales: the most dramatic true stories in a run, each checkable against its quests."""

import json

import pytest

from questless import Simulation, story
from questless.cli import main
from questless.tales import QUIET_DAYS
from tests.conftest import SCENARIOS


def run(name: str, days: int = 120) -> Simulation:
    sim = Simulation.from_scenario(SCENARIOS / f"{name}.toml")
    sim.step(days)
    return sim


@pytest.fixture(scope="module")
def disaster() -> Simulation:
    return run("mine_disaster")


@pytest.fixture(scope="module")
def station() -> Simulation:
    return run("reactor_failure")


@pytest.fixture(params=["disaster", "station"])
def sim(request) -> Simulation:
    return request.getfixturevalue(request.param)


def test_every_quest_is_in_exactly_one_tale(sim):
    quests = [q for t in sim.tales(limit=1000) for q in t.quests]
    assert sorted(quests) == [c.id for c in sim.contracts()]


def test_drama_is_the_days_people_waited(sim):
    told = sim.tales()
    assert [t.drama for t in told] == sorted((t.drama for t in told), reverse=True)
    for t in told:
        waits = set()
        for c in map(sim.contract, t.quests):
            assert c.good == t.good
            end = sim.day if c.closed_tick is None else c.closed_tick
            waits |= {(npc, d) for npc in c.beneficiaries for d in range(c.created_tick, end)}
        assert t.drama == len(waits)
        served = {npc for q in t.quests for npc in sim.contract(q).beneficiaries}
        assert set(t.people) == served


def test_a_quiet_week_ends_a_tale(sim):
    by_good: dict[str, list] = {}
    for t in sorted(sim.tales(limit=1000), key=lambda t: t.first_day):
        by_good.setdefault(t.good, []).append(t)
    for told in by_good.values():
        for a, b in zip(told, told[1:], strict=False):
            assert a.last_day is not None and b.first_day > a.last_day + QUIET_DAYS


def test_a_tale_names_its_cause_even_at_one_remove(station):
    """The station's parts shortage cites no shock itself. It followed the oxygen shortage, and
    that began with the reactor."""
    parts = next(t for t in station.tales() if t.good == "parts")
    quests = [station.contract(q) for q in parts.quests]
    assert not any(e.kind == "shock" for c in quests for e in c.provenance.chain)
    assert parts.lines[0] == (
        "Day 15: Reactor failure. The reactor deck was left at 40% of normal."
    )
    assert "It followed from a shortage of oxygen." in parts.lines


def test_a_world_with_no_outside_cause_claims_none():
    (tale,) = run("baseline").tales()
    assert tale.lines[0] == "No outside cause is on record."
    assert tale.last_day is None  # its quest is still open


def test_a_storytellers_hand_shows():
    sim = Simulation.from_scenario(SCENARIOS / "storytellers_town.toml")
    sim.play(story.load_plan(SCENARIOS / "stories" / "first_frost.toml"), 45)
    assert "A storyteller chose this." in sim.tales()[0].lines[0]


def test_a_rescue_on_the_last_day_is_told():
    sim = Simulation.from_scenario(SCENARIOS / "drought.toml")
    quest = sim.run_until_contract()
    assert quest is not None
    c = sim.contract(quest)
    sim.accept(quest)
    sim.caravan(str(c.good), c.qty)
    sim.step(c.deadline_tick - sim.day - 1)
    sim.deliver(quest)
    lines = next(t for t in sim.tales() if quest in t.quests).lines
    assert f"Day {sim.day}: {quest} was delivered on its last possible day." in lines
    assert any("1 answered" in line for line in lines)


def test_telling_changes_nothing_and_repeats_exactly(disaster):
    before = disaster.world.state_hash()
    assert disaster.tales() == disaster.tales()
    assert disaster.world.state_hash() == before
    assert len(disaster.tales(limit=2)) == 2
    with pytest.raises(ValueError, match="at least 1"):
        disaster.tales(limit=0)


def test_a_calm_world_has_no_tales():
    assert run("baseline", days=5).tales() == []


def test_the_command_line_tells_tales(capsys):
    args = ["run", str(SCENARIOS / "drought.toml"), "--days", "50", "--tales"]
    assert main(args) == 0
    out = capsys.readouterr().out
    assert "1. The food shortage, day 22" in out and "waited longest for food" in out
    assert main([*args, "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["tales"][0]["good"] == "food"
    assert main(["run", str(SCENARIOS / "baseline.toml"), "--days", "5", "--tales"]) == 0
    assert "nobody needed help" in capsys.readouterr().out

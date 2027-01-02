# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""Tales: the most dramatic true stories in a run, each checkable against its quests."""

import dataclasses
import json
import re
from collections import Counter
from types import SimpleNamespace

import pytest

from questless import Simulation, story
from questless.cli import main
from questless.contracts.model import ContractKind, Status
from questless.tales import _episodes, _lines, _waiting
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


@pytest.fixture(scope="module")
def bandits() -> Simulation:
    return run("bandits")


@pytest.fixture(params=["disaster", "station", "bandits"])
def sim(request) -> Simulation:
    return request.getfixturevalue(request.param)


# --- grouping and drama -------------------------------------------------------------------------


def test_every_quest_is_in_exactly_one_tale(sim):
    quests = [q for t in sim.tales(limit=1000) for q in t.quests]
    assert sorted(quests) == [c.id for c in sim.contracts()]


def waits(sim, tale) -> Counter:
    """Days each person had a quest open, counted a day at a time."""
    quests = [sim.contract(q) for q in tale.quests]
    out: Counter[str] = Counter()
    for npc in sim.world.npcs:
        out[npc] = sum(
            any(
                npc in c.beneficiaries
                and c.created_tick <= day
                and (c.closed_tick is None or day < c.closed_tick)
                for c in quests
            )
            for day in range(sim.day)
        )
    return +out


def test_drama_is_the_days_people_had_a_quest_open(sim):
    told = sim.tales()
    assert [t.drama for t in told] == sorted((t.drama for t in told), reverse=True)
    for t in told:
        assert t.drama == sum(waits(sim, t).values())
        assert set(t.people) == {n for q in t.quests for n in sim.contract(q).beneficiaries}


def test_owners_of_stuck_goods_are_never_told_as_short_of_them(bandits):
    told = bandits.tales()
    assert {t.stuck for t in told} == {True, False}
    for t in told:
        hauls = {bandits.contract(q).kind is ContractKind.TRANSPORT for q in t.quests}
        assert hauls == {t.stuck}
        assert t.title.endswith("stuck on the way" if t.stuck else "shortage")
        assert any("waiting to be hauled" in line for line in t.lines) == t.stuck


def test_seven_quiet_days_do_not_end_a_tale_and_eight_do(disaster):
    model = disaster.contracts()[0]

    def told(*spans) -> list[int]:
        """How many quests each tale gets, for quests open over these (first, last) days."""
        quests = {
            f"C-{i}": dataclasses.replace(model, id=f"C-{i}", created_tick=a, closed_tick=b)
            for i, (a, b) in enumerate(spans)
        }
        world = SimpleNamespace(contracts=SimpleNamespace(contracts=quests), tick=100)
        return [len(e) for e in _episodes(world)]

    assert told((10, 20), (27, 30)) == [2]
    assert told((10, 20), (28, 30)) == [1, 1]
    assert told((10, 40), (12, 15), (45, 50)) == [3]  # the longest quest keeps it going


# --- every sentence, checked against the records ------------------------------------------------


def test_who_waited_longest(sim):
    for t in sim.tales():
        days = waits(sim, t)
        longest = max(days.values())
        tied = [npc for npc, n in days.items() if n == longest]
        (line,) = [x for x in t.lines if "had a quest open" in x]
        assert line.startswith(f"{len(days)} {'person' if len(days) == 1 else 'people'} ")
        assert f"{longest} day" in line
        named = [n for n in sim.world.npcs.values() if f"{n.name} (" in line]
        assert len(named) == 1 and named[0].id in tied
        if len(tied) == len(days) > 1:
            assert "Each had" in line
        elif len(tied) > 1:
            assert f"{len(tied)} of them" in line
        else:
            assert "among them" not in line


def test_one_person_who_waited_longest_is_named_alone(disaster):
    first = disaster.contracts()[0]
    line = _waiting(disaster.world, first, Counter({"npc_001": 2, "npc_002": 5, "npc_003": 1}))
    name = disaster.world.npcs["npc_002"].name
    assert re.fullmatch(
        rf"3 people needed iron ore\. {name} \([a-z ]+\) had a quest open the longest, 5 days\.",
        line,
    )


def test_how_the_quests_ended(sim):
    words = {
        Status.FULFILLED: "delivered",
        Status.EXPIRED: "ran out of time",
        Status.CANCELLED: "withdrawn",
        Status.OPEN: "still open",
    }
    for t in sim.tales():
        ends = Counter(sim.contract(q).status for q in t.quests)
        (line,) = [x for x in t.lines if " in all: " in x]
        assert line.startswith(f"{len(t.quests)} quest")
        for status, text in words.items():
            assert (f"{ends[status]} {text}" in line) == bool(ends[status])
            assert (text in line) == bool(ends[status])


def test_how_many_quests_trace_back(sim):
    for t in sim.tales():
        quests = [sim.contract(q) for q in t.quests]
        goods = Counter(sim.contract(c.parent_id).good for c in quests if c.parent_id)
        goods.pop(t.good, None)
        said = [x for x in t.lines if " back to trouble with " in x]
        assert len(said) == len(goods)
        for good, n in goods.items():
            all_of_them = "Every quest traces" if n > 1 else "The quest traces"
            who = all_of_them if n == len(quests) else f"{n} of the {len(quests)} quests"
            what = good.replace("_", " ")
            assert any(x.startswith(who) and x.endswith(f" {what}.") for x in said)


def test_a_cause_at_one_remove_is_told_as_one(station):
    """The station's parts shortage cites no shock itself. Some of it traces to the oxygen
    shortage, and that began with the reactor."""
    parts = next(t for t in station.tales() if t.good == "parts")
    quests = [station.contract(q) for q in parts.quests]
    assert not any(e.kind == "shock" for c in quests for e in c.provenance.chain)
    assert parts.lines[0].startswith(f"Day {parts.first_day}: ")
    assert (
        "Behind that earlier trouble: Day 15: Reactor failure. "
        "The reactor deck: output at 40% of normal."
    ) in parts.lines


def test_a_cause_is_found_however_far_back(disaster):
    """Through a parent's parent, when neither the quest nor its parent names a shock."""
    model = disaster.contracts()[0]
    plain = dataclasses.replace(
        model.provenance, chain=tuple(e for e in model.provenance.chain if e.kind != "shock")
    )
    a = dataclasses.replace(model, id="A", good="tools")
    b = dataclasses.replace(model, id="B", good="food", provenance=plain, parent_id="A")
    c = dataclasses.replace(model, id="C", provenance=plain, parent_id="B")
    board = SimpleNamespace(
        contracts={"A": a, "B": b, "C": c}, ancestors=lambda i: {"C": ["B", "A"]}[i]
    )
    world = SimpleNamespace(
        contracts=board, npcs=disaster.world.npcs, display_names=disaster.world.display_names
    )
    assert any(x.startswith("Behind that earlier trouble: Day 15") for x in _lines(world, [c], {}))


def test_causes_come_in_the_order_they_happened():
    cfg = SCENARIOS / "storytellers_town.toml"
    sim = Simulation.from_scenario(cfg)
    sim.play(story.load_plan(SCENARIOS / "stories" / "first_frost.toml"), 60)
    lines = next(t for t in sim.tales() if t.first_day < 35).lines
    days = [int(x.split(":")[0][4:]) for x in lines if x.startswith("Day ")]
    assert days == sorted(days) and {20, 35} <= set(days)
    assert sum("A storyteller chose this." in x for x in lines) == 2


def test_a_world_with_no_outside_cause_claims_none():
    (tale,) = run("baseline").tales()
    assert "No outside cause is on record." in tale.lines
    assert tale.last_day is None  # its quest is still open


def rescue(scenario: str, spare: int) -> tuple[Simulation, str]:
    """Deliver a world's first quest with ``spare`` days left after today."""
    sim = Simulation.from_scenario(SCENARIOS / f"{scenario}.toml")
    quest = sim.run_until_contract()
    assert quest is not None
    c = sim.contract(quest)
    sim.accept(quest)
    if c.kind is not ContractKind.TRANSPORT:
        sim.caravan(str(c.good), c.qty)
    sim.step(c.deadline_tick - sim.day - 1 - spare)
    sim.deliver(quest)
    return sim, quest


@pytest.mark.parametrize("spare, close", [(0, True), (1, False)])
def test_only_a_rescue_on_the_last_day_is_told_as_one(spare, close):
    sim, quest = rescue("drought", spare)
    lines = next(t for t in sim.tales() if quest in t.quests).lines
    assert (f"Day {sim.day}: {quest} was delivered on its last possible day." in lines) == close
    assert any("1 delivered" in line for line in lines)


def test_a_haul_that_fell_short_is_told_as_one():
    sim, quest = rescue("bandits", 1)
    c = sim.contract(quest)
    for hauled, words in ((c.qty, "1 delivered"), (c.qty - 1, "1 delivered in part")):
        c.outcome["hauled"] = hauled
        line = next(x for t in sim.tales() if quest in t.quests for x in t.lines if "in all" in x)
        assert re.search(rf"{words}( and|,|\.)", line)


# --- using it -----------------------------------------------------------------------------------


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
    assert "1. The food shortage, day 22" in out and "people needed food" in out
    assert main([*args, "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["tales"][0]["good"] == "food"
    assert main(["run", str(SCENARIOS / "baseline.toml"), "--days", "5", "--tales"]) == 0
    assert "nobody needed help" in capsys.readouterr().out

# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""Tested causes: real shocks are found, cited or not, and harmless ones are not blamed."""

from collections import Counter
from concurrent.futures import ProcessPoolExecutor

import pytest

from questless.api import Simulation
from questless.attribution import WINDOW, CauseTester, Verdict
from questless.audit import NotReplayable
from questless.bots import ScriptedPlayer
from questless.config import ShockConfig, ShockEffect, load_scenario
from questless.sim.entities import Site
from questless.sim.ledger import Asset
from tests.conftest import SCENARIOS, bandits, drought, mine_collapse, with_shocks

NEEDED, TOGETHER, NOT_NEEDED, CANT_TELL = Verdict
LIVE = 42  # a day on which seed 101 has quests from the collapse that are still open


def farm(factor: float, start: int = 20, duration: int = 30, name: str = "Placebo") -> ShockConfig:
    return ShockConfig(name, ShockEffect.SITE_OUTPUT, start, duration, factor, Site.FARMS)


def _run(*shocks, days: int, seed: int = 101) -> Simulation:
    cfg = with_shocks(load_scenario(SCENARIOS / "baseline.toml"), *shocks)
    sim = Simulation.from_scenario(cfg, seed=seed)
    sim.step(days)
    return sim


def _tally(sim: Simulation) -> Counter:
    tester = CauseTester(sim.world)
    return Counter((t.name, t.verdict, t.cited) for c in sim.contracts() for t in tester.test(c))


@pytest.mark.parametrize("start", [0, 2, 3])
def test_a_shock_in_the_first_days_is_found_although_no_chain_cites_it(start):
    tally = _tally(_run(mine_collapse(start=start), days=45))
    assert tally["Mine collapse", NEEDED, False] >= 0.9 * tally.total() > 0
    assert not any(cited for _, _, cited in tally)


def test_drought_quests_that_cite_no_shock_are_traced_to_the_drought():
    sim = Simulation.from_scenario(SCENARIOS / "drought.toml")
    sim.step(120)
    tally = _tally(sim)
    assert tally["Drought", NEEDED, False] >= 1
    assert not any(verdict is NOT_NEEDED for _, verdict, _ in tally)


def test_a_road_shock_that_delays_nothing_is_never_needed():
    tally = _tally(_run(mine_collapse(), bandits(factor=0.99), days=60))
    road = {v for name, v, _ in tally if name == "Bandits on the road"}
    assert NOT_NEEDED in road and not road & {NEEDED, TOGETHER}


def test_two_collapses_are_needed_together_and_a_harmless_third_shock_is_not():
    flood = ShockConfig("Flooded shaft", ShockEffect.SITE_OUTPUT, 20, 30, 0.1, Site.MINE)
    sim = _run(mine_collapse(factor=0.1), flood, bandits(factor=0.99), days=45)
    tester = CauseTester(sim.world)
    seen = Counter()
    for c in sim.contracts():
        for t in tester.test(c):
            seen[t.name, t.verdict] += 1
            if t.verdict is TOGETHER:
                assert set(t.together_with) == {"Mine collapse", "Flooded shaft"} - {t.name}
    for name in ("Mine collapse", "Flooded shaft"):
        assert seen[name, TOGETHER] > 0
        assert seen[name, NOT_NEEDED] == 0
    assert seen["Bandits on the road", TOGETHER] == seen["Bandits on the road", NEEDED] == 0


def test_a_helpful_shock_can_be_needed_too():
    """A bumper harvest cuts food prices, and the farmers' income with them."""
    tally = _tally(_run(farm(1.5, name="Bumper harvest", duration=60), days=100))
    assert tally["Bumper harvest", NEEDED, False] > 0


@pytest.mark.parametrize("extra", [(), (farm(0.4),)], ids=["one shock", "two shocks"])
def test_a_live_quest_gets_the_verdict_it_would_get_after_waiting(extra):
    """With two shocks, quests are posted without the first one, some of them after today."""
    live = _run(mine_collapse(), *extra, days=LIVE)
    later = _run(mine_collapse(), *extra, days=LIVE + WINDOW + 10)
    quests = [c for c in live.contracts() if c.created_tick > LIVE - WINDOW]
    assert quests
    for c in quests:
        assert live.tested_causes(c.id) == later.tested_causes(c.id)
        if not extra:
            assert live.tested_causes(c.id)[0].verdict is NEEDED


def test_a_shock_that_has_not_started_is_neither_named_nor_felt():
    """The schedule is hidden from players (#93), so a verdict must not depend on it."""
    plain = _run(mine_collapse(), days=LIVE)
    hiding = _run(mine_collapse(), farm(0.1, start=LIVE + 2, name="Secret"), days=LIVE)
    ids = [c.id for c in plain.contracts()]
    assert ids == [c.id for c in hiding.contracts()] and ids
    for cid in ids:
        assert hiding.tested_causes(cid) == plain.tested_causes(cid)


def test_a_shock_the_player_added_is_tested_like_a_scheduled_one():
    scheduled = _run(mine_collapse(start=20), days=45)
    added = _run(days=20)
    added.shock("site_output", 0.2, 30, "Mine collapse", "mine")
    added.step(25)
    ids = [c.id for c in scheduled.contracts()]
    assert ids and ids == [c.id for c in added.contracts()]
    for cid in ids:
        assert added.tested_causes(cid) == scheduled.tested_causes(cid)


def test_once_the_player_acts_later_quests_get_no_verdict():
    sim = Simulation.from_scenario(SCENARIOS / "mine_disaster.toml")
    bot = ScriptedPlayer(sim, "local")
    for _ in range(60):
        bot.act()
        sim.step()
    first = min(a["tick"] for a in sim.world.actions)
    before = [c for c in sim.contracts() if c.created_tick < first]
    after = [c for c in sim.contracts() if c.created_tick >= first]
    assert before and after
    assert all(sim.tested_causes(c.id)[0].quests_without is not None for c in before)
    for c in after:
        (t,) = sim.tested_causes(c.id)
        assert t.verdict is CANT_TELL and "player" in t.reason and t.quests_without is None


@pytest.mark.parametrize(("offset", "known"), [(0, False), (1, True)])
def test_an_action_on_the_quests_own_day_counts_as_before_it(offset, known):
    """Actions are applied before the day runs, so one on that day could have shaped the quest."""
    first = min(c.created_tick for c in _run(mine_collapse(), days=LIVE).contracts())
    sim = _run(mine_collapse(), days=first + offset)
    sim.caravan("food", 1)
    sim.step(2)
    quest = next(c for c in sim.contracts() if c.created_tick == first)
    (cause,) = sim.tested_causes(quest.id)
    assert (cause.quests_without is not None) is known


def test_no_shock_no_verdicts():
    sim = _run(days=160, seed=42)
    assert sim.contracts()
    assert all(sim.tested_causes(c.id) == [] for c in sim.contracts())


def test_more_shocks_than_can_be_combined_are_still_tested_alone():
    extra = [bandits(factor=0.99), bandits(factor=0.98), bandits(factor=0.97)]
    sim = _run(mine_collapse(), *extra, days=LIVE)
    c = sim.contracts()[0]
    mine, *roads = sim.tested_causes(c.id)
    assert mine.verdict is NEEDED
    assert all(t.verdict is CANT_TELL and "combinations" in t.reason for t in roads)


def test_testing_changes_nothing_and_a_tampered_world_is_refused():
    sim = _run(mine_collapse(), days=LIVE)
    before, shocks = sim.world.state_hash(), list(sim.world.modifiers.shocks)
    cid = sim.contracts()[0].id
    chain = sim.explain(cid)
    assert sim.tested_causes(cid)
    assert (sim.world.state_hash(), sim.world.modifiers.shocks) == (before, shocks)
    assert sim.explain(cid) == chain
    sim.world.ledger.transfer("town", "outside", Asset.COIN, 1, tick=sim.day, reason="test")
    with pytest.raises(NotReplayable):
        sim.tested_causes(cid)


def test_every_verdict_reads_as_a_sentence():
    sim = _run(mine_collapse(), bandits(factor=0.99), days=LIVE)
    mine, road = (t.render() for t in sim.tested_causes(sim.contracts()[0].id))
    assert mine.startswith("Mine collapse: needed. Without it, nobody posts a quest")
    assert road.startswith("Bandits on the road: not needed. Without it, ")


def test_shocks_that_share_a_name_are_told_apart():
    sim = _run(mine_collapse(factor=0.1), mine_collapse(factor=0.1), days=LIVE)
    causes = [t for c in sim.contracts() for t in sim.tested_causes(c.id)]
    assert {t.name for t in causes} == {"Mine collapse #1", "Mine collapse #2"}
    joint = [t for t in causes if t.verdict is TOGETHER]
    assert joint and all(t.name not in t.together_with for t in joint)


# --- error rates on seeds not used to choose the window or the nudges ---------------------------

PLACEBOS = {
    "farm 99% beside a mine disaster": (mine_collapse(), farm(0.99)),
    "farm 99% from day 5": (mine_collapse(), farm(0.99, start=5)),
    "mine 99% beside a drought": (
        drought(),
        ShockConfig("Placebo", ShockEffect.SITE_OUTPUT, 20, 30, 0.99, Site.MINE),
    ),
}


def _rates(args) -> tuple[str, Counter]:
    name, seed = args
    return name, Counter(
        ("placebo" if shock == "Placebo" else "real", verdict)
        for (shock, verdict, _), n in _tally(_run(*PLACEBOS[name], days=100, seed=seed)).items()
        for _ in range(n)
    )


@pytest.mark.slow
def test_harmless_shocks_are_almost_never_blamed_and_real_ones_mostly_found():
    jobs = [(name, seed) for name in PLACEBOS for seed in range(101, 107)]
    totals: dict[str, Counter] = {name: Counter() for name in PLACEBOS}
    with ProcessPoolExecutor(4) as pool:
        for name, tally in pool.map(_rates, jobs):
            blamed = tally["placebo", NEEDED] + tally["placebo", TOGETHER]
            n = sum(v for (kind, _), v in tally.items() if kind == "placebo")
            assert blamed <= max(2, 0.1 * n), (name, tally)  # no single seed may hide in the pool
            totals[name] += tally
    for name, tally in totals.items():
        blamed = tally["placebo", NEEDED] + tally["placebo", TOGETHER]
        n = sum(v for (kind, _), v in tally.items() if kind == "placebo")
        assert blamed <= 0.02 * n, (name, tally)
        # The floor: always answering "can't tell" must not pass.
        real = sum(v for (kind, _), v in tally.items() if kind == "real")
        assert tally["real", NEEDED] >= 0.5 * real, (name, tally)

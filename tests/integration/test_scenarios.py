# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""Scenarios A and B are reproducible across seeds, not just on the demo seed."""

import dataclasses

import pytest

from questless.api import Simulation
from questless.contracts.model import ContractKind
from questless.contracts.validation import obtainable
from questless.sim.ledger import Asset
from questless.sim.world import build_world
from tests.conftest import SCENARIOS, bandits, mine_collapse, with_shocks

SEEDS = [1, 2, 3, 4, 5]
SHOCK_DAY = 15


def _run(name, seed, days=60):
    sim = Simulation.from_scenario(SCENARIOS / f"{name}.toml", seed=seed)
    sim.step(days)
    return sim


@pytest.mark.parametrize("seed", SEEDS)
def test_scenario_a_iron_shortage(seed):
    sim = _run("iron_shortage", seed)
    iron = [c for c in sim.contracts() if c.good is Asset.IRON_ORE]
    assert iron, "no iron contract"
    first = min(c.created_tick for c in iron)
    assert SHOCK_DAY < first <= SHOCK_DAY + 15
    assert any(c.funder == "guild:blacksmiths" for c in iron)
    root = sim.contract(min(iron, key=lambda c: c.created_tick).id).provenance.roots()[0]
    assert root.kind == "shock" and root.subject == "site:mine"


@pytest.mark.parametrize("seed", SEEDS)
def test_scenario_b_drought(seed):
    sim = _run("drought", seed)
    food = [c for c in sim.contracts() if c.good is Asset.FOOD]
    assert food, "no food contract"
    first = min(c.created_tick for c in food)
    assert SHOCK_DAY < first <= SHOCK_DAY + 15
    pooled = {c.kind for c in food} & {ContractKind.TOWN_SUPPLY, ContractKind.GUILD_SUPPLY}
    assert pooled, "no pooled emergency supply"
    assert any(e.subject == "site:farms" for c in food for e in c.provenance.roots())


@pytest.mark.parametrize("seed", SEEDS)
def test_reactor_failure(seed):
    sim = _run("reactor_failure", seed)
    oxygen = [c for c in sim.contracts() if c.good == "oxygen"]
    assert oxygen, "no oxygen contract"
    first = min(c.created_tick for c in oxygen)
    assert SHOCK_DAY < first <= SHOCK_DAY + 15
    assert {c.kind for c in oxygen} & {ContractKind.TOWN_SUPPLY, ContractKind.GUILD_SUPPLY}
    assert any(e.subject == "site:reactor_deck" for c in oxygen for e in c.provenance.roots())


@pytest.mark.parametrize("seed", SEEDS)
def test_station_stays_quiet(seed):
    assert len(_run("station", seed, days=60).contracts()) == 0


@pytest.mark.parametrize("seed", SEEDS)
def test_baseline_stays_quiet(seed):
    sim = _run("baseline", seed, days=120)
    assert len(sim.contracts()) <= 4


def test_a_broke_guild_posts_nothing_when_haulage_is_free(baseline):
    """With no haulage fee the reward floor of 1 coin exceeds an empty treasury. That used to
    crash the tick; the job goes unposted, as any other unfunded one."""
    guilds = {
        gid: dataclasses.replace(g, treasury=0, dues_rate=0.0) if gid == "merchants" else g
        for gid, g in baseline.guilds.items()
    }
    cfg = dataclasses.replace(
        baseline,
        guilds=guilds,
        transport=dataclasses.replace(baseline.transport, fee_rate=0.0),
        contracts=dataclasses.replace(baseline.contracts, min_reward=1),
    )
    world = build_world(with_shocks(cfg, bandits(start=10, factor=0.1)))
    world.step(40)
    assert sum(s.contracts.suppressed["unfunded"] for s in world.stats) > 0
    assert not any(c.funder == "guild:merchants" for c in world.contracts.contracts.values())


def test_nothing_is_posted_that_no_player_could_source(baseline):
    """With the mine shut and no ore outside, an ore order can't be met, so none goes up for more
    than the town still holds."""
    outside = {a: q for a, q in baseline.outside.items() if a is not Asset.IRON_ORE}
    cfg = dataclasses.replace(baseline, outside=outside)
    world = build_world(with_shocks(cfg, mine_collapse(start=10, duration=50, factor=0.0)))
    for _ in range(60):
        world.step()
        for cid in world.stats[-1].contracts.created:
            c = world.contracts.contracts[cid]
            if c.kind is not ContractKind.TRANSPORT:
                assert c.qty <= obtainable(world, c.good, exclude=set(c.beneficiaries)), cid
    assert sum(s.contracts.suppressed["infeasible"] for s in world.stats) > 0

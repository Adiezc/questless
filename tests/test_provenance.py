# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""M6 acceptance: every contract explains itself with evidence that re-measures exactly, traced
back to root causes; cascades link contracts into a lineage."""

import dataclasses
import re

import pytest

from questless.audit import NotReplayable, audit, rebuild, verify_against
from questless.config import ShockConfig, ShockEffect
from questless.contracts.model import ContractKind
from questless.contracts.provenance import Evidence, _num, measure, series, verify
from questless.contracts.summary import summarise
from questless.sim.entities import Site
from questless.sim.ledger import Asset
from questless.sim.world import build_world
from tests.conftest import bandits, drought, mine_collapse, with_shocks

SCENARIOS = {
    "mine_collapse": (mine_collapse(factor=0.1, duration=40),),  # deep enough to reach food
    "drought": (drought(),),
    "bandits": (bandits(),),
}


@pytest.fixture(scope="module")
def worlds():
    from questless.config import load_scenario
    from tests.conftest import SCENARIOS as DIR

    base = load_scenario(DIR / "baseline.toml")
    out = {}
    for name, shocks in SCENARIOS.items():
        world = build_world(with_shocks(base, *shocks))
        world.step(75)
        out[name] = world
    return out


@pytest.mark.parametrize("name", SCENARIOS)
def test_every_contract_has_verifiable_provenance(worlds, name):
    world = worlds[name]
    assert world.contracts.contracts
    for c in world.contracts.contracts.values():
        assert len(c.provenance.chain) >= 3, c.id
    assert audit(world) == {cid: [] for cid in world.contracts.contracts}


@pytest.mark.parametrize("name", SCENARIOS)
def test_shock_scenarios_trace_back_to_their_shock(worlds, name):
    world = worlds[name]
    first = min(world.contracts.contracts.values(), key=lambda c: c.created_tick)
    roots = [e for e in first.provenance.roots() if e.kind == "shock"]
    assert roots, [e.kind for e in first.provenance.chain]
    assert roots[0].tick == SCENARIOS[name][0].start


def test_mine_collapse_cascade_reaches_food_through_tools(worlds):
    """Mine collapse -> ore drop -> idle smiths -> tools drop -> farmers without tools -> food."""
    world = worlds["mine_collapse"]
    food = [c for c in world.contracts.contracts.values() if c.good is Asset.FOOD]
    cascades = [
        c
        for c in food
        if {"production_drop", "input_shortage", "equipment_shortage", "shock"}
        <= {e.kind for e in c.provenance.chain}
    ]
    assert cascades, "no food contract traced back through the tools shortage"
    subjects = {e.subject for e in cascades[0].provenance.chain}
    assert {"site:mine", "production:iron_ore", "production:tools", "production:food"} <= subjects


def test_cascade_contracts_form_a_lineage(worlds):
    board = worlds["mine_collapse"].contracts
    linked = [c for c in board.contracts.values() if c.parent_id]
    assert linked
    child = linked[0]
    parent = board.contracts[child.parent_id]
    assert parent.created_tick < child.created_tick
    assert parent.good is not child.good  # the parent is upstream, not a repost
    assert child.id in board.children(parent.id)
    assert board.ancestors(child.id)[0] == parent.id


def test_transport_contract_blames_the_road(worlds):
    world = worlds["bandits"]
    transport = [c for c in world.contracts.contracts.values() if c.kind is ContractKind.TRANSPORT]
    assert transport
    assert any(e.subject == "road:transport" for e in transport[0].provenance.roots())


def test_baseline_contracts_cite_no_shock(baseline):
    world = build_world(baseline)
    world.step(365)
    for c in world.contracts.contracts.values():
        assert all(e.kind != "shock" for e in c.provenance.chain)


def test_tampered_evidence_is_detected(worlds):
    world = worlds["mine_collapse"]
    c = next(iter(world.contracts.contracts.values()))
    measured = next(i for i, e in enumerate(c.provenance.chain) if e.measure)
    chain = list(c.provenance.chain)
    chain[measured] = dataclasses.replace(chain[measured], value=chain[measured].value + 1)
    forged = dataclasses.replace(
        c, provenance=dataclasses.replace(c.provenance, chain=tuple(chain))
    )
    assert verify(world, forged)


def _forge(contract, chain):
    return dataclasses.replace(
        contract, provenance=dataclasses.replace(contract.provenance, chain=tuple(chain))
    )


# verify() alone only re-measures numbers, so these forgeries pass it. Rebuilding the contract
# from a replay (questless.audit) catches them.


def test_invented_root_cause_is_detected(worlds):
    world = worlds["drought"]
    c = next(iter(world.contracts.contracts.values()))
    dragon = Evidence(
        c.provenance.chain[0].tick, "shock", "site:farms", "dragon_attack_factor", 0.0
    )
    rewired = [
        dataclasses.replace(e, caused_by=tuple(i + 1 for i in e.caused_by) or (0,))
        for e in c.provenance.chain
    ]
    forged = _forge(c, [dragon, *rewired])
    assert verify(world, forged) == []  # every number in it still re-measures
    problems = verify_against(rebuild(world), forged)
    assert problems and "chain step #0" in problems[0], problems


@pytest.mark.parametrize("kind", ["need_persisted", "funding_decision"])
def test_edited_decision_record_is_detected(worlds, kind):
    world = worlds["mine_collapse"]
    c = next(
        c
        for c in world.contracts.contracts.values()
        if any(e.kind == kind for e in c.provenance.chain)
    )
    chain = [
        dataclasses.replace(e, value=e.value * 10) if e.kind == kind else e
        for e in c.provenance.chain
    ]
    forged = _forge(c, chain)
    assert verify(world, forged) == []
    assert any(kind in p for p in verify_against(rebuild(world), forged))


def test_edited_contract_terms_are_detected(worlds):
    world = worlds["drought"]
    c = next(iter(world.contracts.contracts.values()))
    twin = rebuild(world)
    richer = dataclasses.replace(c, reward=c.reward * 2, rep_reward=c.rep_reward + 1)
    problems = verify_against(twin, richer)
    assert any(p.startswith("reward:") for p in problems)
    assert any(p.startswith("rep_reward:") for p in problems)
    assert verify_against(twin, dataclasses.replace(c, id="C-9999")) == [
        "C-9999 was never posted in a replay of this run"
    ]


def test_a_world_changed_outside_the_action_log_cannot_be_audited(baseline):
    world = build_world(with_shocks(baseline, drought()))
    world.step(40)
    world.ledger.transfer("town", "outside", Asset.COIN, 1, tick=world.tick, reason="test")
    with pytest.raises(NotReplayable):
        audit(world)


def test_overlapping_shocks_each_report_their_own_factor(baseline):
    """Two shocks at the mine at once: each evidence line shows its own factor, not the product
    of both (0.5 and 0.2, not 0.10 twice), and the values still re-measure."""
    shocks = (
        mine_collapse(factor=0.5),
        ShockConfig("Flooded shaft", ShockEffect.SITE_OUTPUT, 20, 30, 0.2, Site.MINE),
    )
    world = build_world(with_shocks(baseline, *shocks))
    world.step(60)
    c = next(
        c
        for c in world.contracts.contracts.values()
        if sum(e.kind == "shock" for e in c.provenance.chain) == 2
    )
    factors = {e.metric: e.value for e in c.provenance.chain if e.kind == "shock"}
    assert factors == {"mine_collapse_factor": 0.5, "flooded_shaft_factor": 0.2}
    assert verify(world, c) == []


def test_rendered_explanation_uses_names_and_numbers(worlds):
    world = worlds["drought"]
    names = {n.id: n.name for n in world.npcs.values()}
    c = next(c for c in world.contracts.contracts.values() if c.kind is ContractKind.TOWN_SUPPLY)
    lines = c.provenance.render(names)
    assert lines[0].startswith("Day 20: The farms")
    assert not any("npc_" in line for line in lines)


@pytest.mark.parametrize("name", list(SCENARIOS))
def test_m15_1_series_agrees_with_every_measured_step(worlds, name):
    """M15.1 acceptance: a chart built from ``series`` shows exactly the numbers in the chain,
    for every measured value and baseline of every contract."""
    world = worlds[name]
    checked = 0
    for c in world.contracts.contracts.values():
        for e in c.provenance.chain:
            for recorded, m in ((e.value, e.measure), (e.baseline, e.baseline_measure)):
                if m is None:
                    continue
                key, tick = m
                assert series(world, key, tick - 3, tick + 3)[tick] == pytest.approx(recorded)
                checked += 1
    assert checked, f"{name} produced no measured evidence"


def test_m15_1_series_covers_recorded_days_only(worlds):
    world = worlds["drought"]
    days = series(world, ("transport_factor",), -5)
    assert list(days) == list(range(len(world.stats)))  # clamped to what was recorded
    assert series(world, ("transport_factor",), 10, 12) == {
        t: measure(world, ("transport_factor",), t) for t in (10, 11, 12)
    }


def test_m15_1_simulation_evidence_series():
    from questless.api import Simulation
    from tests.conftest import SCENARIOS as DIR

    sim = Simulation.from_scenario(DIR / "iron_shortage.toml")
    sim.step(40)
    c = next(c for c in sim.contracts() if any(e.measure for e in c.provenance.chain))
    for i, e in enumerate(c.provenance.chain):
        if e.measure is None:
            with pytest.raises(ValueError, match="not a measured value"):
                sim.evidence_series(c.id, i)
        else:
            assert sim.evidence_series(c.id, i)[e.measure[1]] == pytest.approx(e.value)


@pytest.mark.parametrize("name", list(SCENARIOS))
def test_m16_1_summary_only_repeats_numbers_from_the_chain(worlds, name):
    """M16.1: every number in a summary was recorded in the chain (or is the contract's qty)."""
    world = worlds[name]
    assert world.contracts.contracts
    for c in world.contracts.contracts.values():
        text = summarise(world, c)
        assert text.endswith("."), c.id
        allowed = {str(c.qty)}
        for e in c.provenance.chain:
            allowed.add(str(e.tick))
            allowed |= {_num(v) for v in (e.value, e.baseline, e.threshold) if v is not None}
        assert set(re.findall(r"\d+(?:\.\d+)?", text)) <= allowed, (c.id, text)
        assert f"{c.reward} coin" in text, (c.id, text)


def _shock_roots(contracts):
    """(contract, cited shock evidence) for every contract, in chain order."""
    return [(c, [e for e in c.provenance.chain if e.kind == "shock"]) for c in contracts]


@pytest.mark.parametrize(
    "earlier",
    [
        ShockConfig("Rich seam", ShockEffect.SITE_OUTPUT, 10, 10, 3.0, Site.MINE),
        mine_collapse(start=5, duration=8),
    ],
    ids=["boom", "expired_collapse"],
)
def test_only_shocks_that_cut_output_and_overlap_are_cited(earlier):
    """#47: a boom, or a collapse that ended weeks before, is never blamed for later bandits."""
    from questless.config import load_scenario
    from tests.conftest import SCENARIOS as DIR

    world = build_world(
        with_shocks(load_scenario(DIR / "baseline.toml"), earlier, bandits(start=50))
    )
    world.step(85)
    later = [c for c in world.contracts.contracts.values() if c.created_tick >= 50]
    assert later
    for c, shocks in _shock_roots(later):
        assert all(e.value < 1 for e in shocks), (c.id, shocks)
        assert all(e.tick != earlier.start for e in shocks), (c.id, shocks)
        if c.kind is ContractKind.TRANSPORT:
            assert shocks and shocks[0].tick == 50, c.id
    assert all(not p for p in audit(world).values())
    summaries = [summarise(world, c) for c in later if c.kind is ContractKind.TRANSPORT]
    assert summaries and not any(earlier.name in s for s in summaries)


@pytest.mark.parametrize("name", SCENARIOS)
def test_chain_graph_round_trips_through_json(worlds, name):
    """M55.0: every chain exports as nodes and cause-to-effect edges that survive JSON."""
    import json

    from questless.contracts.causes import graph

    world = worlds[name]
    for c in world.contracts.contracts.values():
        g = graph(world, c)
        assert json.loads(json.dumps(g)) == g, c.id
        chain = c.provenance.chain
        assert [n["kind"] for n in g["nodes"]] == [e.kind for e in chain]
        assert len(g["edges"]) == sum(len(e.caused_by) for e in chain)
        for edge in g["edges"]:
            assert edge["from"] < edge["to"], (c.id, edge)  # causes come earlier in the chain
        assert g["roots"] == [i for i, e in enumerate(chain) if not e.caused_by]
        assert g["parent"] == c.parent_id


def test_simulation_verify_rebuilds_once_and_notices_later_tampering():
    from questless.api import Simulation
    from tests.conftest import SCENARIOS as DIR

    sim = Simulation.from_scenario(DIR / "iron_shortage.toml")
    sim.step(30)
    cid = sim.contracts()[0].id
    sim.accept(cid)
    sim.step(10)
    assert sim.audit() == {c.id: [] for c in sim.contracts()}
    twin = sim._replayed()
    assert all(sim.verify(c.id) == [] for c in sim.contracts())
    assert sim._replayed() is twin  # one replay serves every check of the same state
    sim.world.ledger.transfer("town", "outside", Asset.COIN, 1, tick=sim.world.tick, reason="x")
    assert sim.verify(cid) and "does not replay" in sim.verify(cid)[-1]


def _shocked(*shocks, days=75):
    from questless.config import load_scenario
    from tests.conftest import SCENARIOS as DIR

    world = build_world(with_shocks(load_scenario(DIR / "baseline.toml"), *shocks))
    world.step(days)
    return world


def test_a_road_shock_that_held_nothing_up_is_never_cited():
    """A road at 95% still moves everything, so the run is the same without it: blaming it for
    the mine's shortage would be false."""
    road = bandits(start=15, duration=25, factor=0.95)
    world = _shocked(mine_collapse(start=15, duration=25), road)
    without = _shocked(mine_collapse(start=15, duration=25))
    assert [s.prices for s in world.stats] == [s.prices for s in without.stats]
    assert [s.produced for s in world.stats] == [s.produced for s in without.stats]
    cited = [e for _, shocks in _shock_roots(world.contracts.contracts.values()) for e in shocks]
    assert cited and {e.subject for e in cited} == {"site:mine"}


def test_two_identical_shocks_are_both_cited():
    """The dashboard's Shock button pressed twice adds two equal shocks. Both cut output."""
    world = _shocked(mine_collapse(start=15, factor=0.5), mine_collapse(start=15, factor=0.5))
    citing = [s for _, s in _shock_roots(world.contracts.contracts.values()) if s]
    assert citing
    for shocks in citing:
        assert [e.measure[0] for e in shocks] == [("shock_factor", "0"), ("shock_factor", "1")]
    assert all(not p for p in audit(world).values())


def test_a_shock_at_a_site_off_the_causal_path_is_never_cited():
    """Farms don't feed the ore supply: a drought alongside a mine collapse isn't a cause of an
    ore shortage unless the chain passes through food."""
    world = _shocked(mine_collapse(start=15), drought(start=15))
    checked = 0
    for c, shocks in _shock_roots(world.contracts.contracts.values()):
        subjects = {e.subject for e in c.provenance.chain}
        for e in shocks:
            good = {"site:farms": "food", "site:mine": "iron_ore"}[e.subject]
            assert f"production:{good}" in subjects, (c.id, e.subject)
            checked += 1
    assert checked
    ore = [
        s for c, s in _shock_roots(world.contracts.contracts.values()) if c.good is Asset.IRON_ORE
    ]
    assert any({e.subject for e in s} == {"site:mine"} for s in ore)

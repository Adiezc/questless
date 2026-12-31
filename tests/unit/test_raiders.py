# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""Pirate crews: what they take, who stops them, and what follows."""

import pytest

from questless import Simulation
from questless.charter import CharteringConfig, parse_charter
from questless.config import ConfigError, load_raw, parse_scenario
from questless.persistence import from_save, to_save
from questless.player import ActionError
from questless.sim import raiders
from questless.sim.ledger import Asset
from tests.conftest import SCENARIOS

FOOD, ORE = Asset.FOOD, Asset.IRON_ORE


def road(seed=42, watch=0.5, law=None, **raids) -> Simulation:
    raw = load_raw(SCENARIOS / "pirate_road.toml")
    raw["scenario"]["seed"] = seed
    raw["chartering"].update({"watch": watch, **(law or {})})
    raw["institutions"]["crew"]["raids"].update(raids)
    return Simulation.from_scenario(parse_scenario(raw))


def crew(sim: Simulation):
    return sim.world.institutions["crew"]


def books(sim: Simulation):
    return [s.institutions["crew"] for s in sim.world.stats if "crew" in s.institutions]


def test_the_crew_is_poor_and_holds_no_guards():
    sim = road()
    jobs = {str(sim.world.npcs[n].profession) for n in crew(sim).staff}
    assert len(crew(sim).staff) == 5 and "guard" not in jobs


@pytest.mark.parametrize("ransom", [0.0, 0.5, 1.0])
def test_it_takes_no_more_than_it_can_stop_and_every_unit_is_accounted_for(ransom):
    sim = road(ransom=ransom, watch=0.0)
    sim.step(40)
    out = [e for e in sim.world.ledger.journal if e.reason == "robbed"]
    assert sum(e.qty for e in out) == sum(b.loot for b in books(sim))
    assert sum(b.loot for b in books(sim)) == sum(
        sum(s.transport.robbed.values()) for s in sim.world.stats
    )
    assert all(b.loot <= 50 for b in books(sim))
    assert not {e.src for e in out} & set(crew(sim).staff)
    assert from_save(to_save(sim.world)).state_hash() == sim.world.state_hash()


def test_owners_who_can_pay_get_their_goods_back():
    sim = road()
    sim.step(1)
    assert books(sim)[0].ransoms > 0 and books(sim)[0].loot == 0
    free = road(ransom=0.0)
    free.step(1)
    assert books(free)[0].ransoms == 0 and books(free)[0].loot > 0


def test_guards_save_less_when_hungry_and_nothing_unarmed():
    sim = road()
    before = raiders.guarded(sim.world)
    for npc in sim.world.npcs_in_order():
        if str(npc.profession) == "guard":
            npc.hunger = 50
    hungry = raiders.guarded(sim.world)
    assert 0 < hungry < before
    for npc in sim.world.npcs_in_order():
        npc.tool_condition = 0.0
    assert raiders.guarded(sim.world) == 0


def test_enough_guards_starve_the_crew():
    sim = road(watch=3.0)
    sim.step(40)
    assert not crew(sim).is_open and not any(b.loot or b.ransoms for b in books(sim))
    assert sim.verify_failure("crew") == [] and sim.why_failed("crew")
    assert sim.appeals() == []  # nobody is asked to rescue pirates


def test_the_spoils_are_shared_and_the_stake_is_kept():
    sim = road()
    sim.step(20)
    assert sim.institutions()["crew"]["cash"] == 150
    shares = [e for e in sim.world.ledger.journal if e.reason == "share of the spoils"]
    assert {e.dst for e in shares} == set(crew(sim).staff)


def test_a_quest_names_the_raids_that_caused_it():
    sim = road(seed=1, ransom=1.0, watch=0.0)
    sim.step(120)
    blamed = [c for c in sim.contracts() if any(e.kind == "robbed" for e in c.provenance.chain)]
    assert blamed
    assert any("raiders carried off" in line for line in sim.explain(blamed[0].id))
    assert not any(sim.audit().values())


def test_a_player_in_the_crew_can_spare_a_good():
    sim, other = road(watch=0.0, ransom=0.0), road(watch=0.0, ransom=0.0)
    for s in (sim, other):
        s.step(1)
    assert sim.take_post("crew") == "pirate"
    assert [q["id"] for q in sim.agenda()] == ["raid:food", "raid:iron_ore"]
    before = sim.player()["coin"]
    sim.decide("raid:food", "spare")
    for s in (sim, other):
        s.step(1)
    robbed = sim.world.stats[1].transport.robbed
    assert FOOD not in robbed and robbed[ORE] > 0
    assert FOOD in other.world.stats[1].transport.robbed
    assert sim.player()["coin"] == before + 2  # the day's wage


def test_players_are_pirates_only_where_the_law_allows():
    raw = load_raw(SCENARIOS / "pirate_road.toml")
    charter = raw["institutions"]["crew"]
    sim = road(law={"players_may_raid": False})
    with pytest.raises(ActionError, match="join pirate crews"):
        sim.take_post("crew")
    with pytest.raises(ActionError, match="found pirate crews"):
        sim.found("mine", charter)
    sim = road()
    sim.found("mine", {**charter, "name": "Mine", "treasury": 100})
    sim.step(30)
    sim.close("mine")
    paid = [e for e in sim.world.ledger.journal if e.dst == "player" and e.tick >= 0 and e.src]
    paid = [e for e in paid if e.src.startswith("institution:")]
    assert sum(e.qty for e in paid) <= 100


@pytest.mark.parametrize("bad", [{"reach": 0}, {"ransom": 1.5}, {"reach": 1.5}, {"extra": 1}])
def test_bad_raids_are_refused(bad):
    raw = load_raw(SCENARIOS / "pirate_road.toml")["institutions"]["crew"]
    with pytest.raises(ConfigError):
        parse_charter({**raw, "raids": {**raw["raids"], **bad}}, "x", CharteringConfig())

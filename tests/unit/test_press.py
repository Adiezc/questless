# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""Newspapers: what they find, who reads it, and what readers do about it."""

import pytest

from questless import Simulation
from questless.charter import CharteringConfig, parse_charter
from questless.config import ConfigError, load_raw, parse_scenario
from questless.persistence import from_save, to_save
from questless.sim import press
from tests.conftest import SCENARIOS


def town(**news) -> Simulation:
    raw = load_raw(SCENARIOS / "gazette_town.toml")
    raw["institutions"]["gazette"]["news"].update(news)
    return Simulation.from_scenario(parse_scenario(raw))


def paper(sim: Simulation):
    return sim.world.institutions["gazette"]


def kinds(sim: Simulation) -> list[str]:
    return [e.kind for e in sim.world.institution_events]


def test_it_tells_a_false_rumour_from_a_true_one():
    sim = town()
    sim.step(150)
    false, true = paper(sim).stories[0], paper(sim).stories[1]
    assert false.printed and not false.short
    assert true.printed and true.short
    assert kinds(sim).count("printed_calm") == kinds(sim).count("printed_short") == 1
    assert from_save(to_save(sim.world)).state_hash() == sim.world.state_hash()


def test_only_readers_of_a_denial_stop_hoarding():
    sim = town()
    sim.step(44)
    world, story = sim.world, paper(sim).stories[0]
    reader, other = (n for n in world.npcs_in_order()[:2])
    story.readers = {reader.id}
    food = world.config.needs.staple
    assert press.hoarding(world, reader, food) == 1
    assert press.hoarding(world, other, food) == 5
    paper(sim).stories[0].made = 0.0  # had it found a real shortage, readers would hoard on
    assert press.hoarding(world, reader, food) == 5


def test_nobody_pays_more_than_a_rumour_could_cost_them():
    sim = town(price=1000)
    sim.step(60)
    assert paper(sim).stories[0].printed and not paper(sim).stories[0].readers


def test_nobody_buys_the_same_news_twice():
    raw = load_raw(SCENARIOS / "gazette_town.toml")
    raw["institutions"]["other"] = raw["institutions"]["gazette"]
    sim = Simulation.from_scenario(parse_scenario(raw))
    sim.step(60)
    a, b = (sim.world.institutions[i].stories[0].readers for i in ("gazette", "other"))
    assert a and not a & b


def test_nothing_is_said_about_a_rumour_with_nothing_to_compare_it_to():
    raw = load_raw(SCENARIOS / "gazette_town.toml")
    raw["shocks"][0]["start"] = 3
    raw["shocks"][1]["start"] = 10  # and it doesn't stop the paper checking the next one
    sim = Simulation.from_scenario(parse_scenario(raw))
    sim.step(22)
    assert 0 not in paper(sim).stories and paper(sim).stories[1].printed


def test_an_editor_can_hold_a_story_but_not_invent_one():
    sim = town()
    sim.take_post("gazette")
    while not (waiting := sim.agenda()):
        sim.step()
    q = waiting[0]
    assert q["kind"] == "story" and not q["facts"]["running_short"]
    with pytest.raises(ValueError, match="choice must be"):
        sim.decide(q["id"], "lie")
    for _ in range(3):
        sim.decide(q["id"], "hold")
        sim.step()
    assert not paper(sim).stories[0].printed and kinds(sim).count("held") == 1
    sim.step()  # no decision, so the deputy prints it
    assert paper(sim).stories[0].printed


def test_a_paper_dies_in_a_quiet_year_unless_the_town_pays():
    raw = load_raw(SCENARIOS / "gazette_town.toml")
    raw["shocks"] = []
    sim = Simulation.from_scenario(parse_scenario(raw))
    sim.step(120)
    assert not paper(sim).is_open
    assert sim.why_failed("gazette")
    assert sim.verify_failure("gazette") == []
    raw["institutions"]["gazette"]["town_grant"] = 2
    sim = Simulation.from_scenario(parse_scenario(raw))
    sim.step(120)
    assert paper(sim).is_open


def test_a_news_charter_is_checked():
    raw = load_raw(SCENARIOS / "gazette_town.toml")["institutions"]["gazette"]
    for key in ("price", "check_days"):
        bad = {**raw, "news": {**raw["news"], key: 0}}
        with pytest.raises(ConfigError, match=key):
            parse_charter(bad, "charter", CharteringConfig())

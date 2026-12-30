# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""The story desk: a storyteller adds pressure from a published budget, and nothing else."""

import dataclasses
import json

import pytest

from questless import Simulation, story
from questless.audit import without_story
from questless.cli import main
from questless.config import ConfigError, load_raw, load_scenario, parse_scenario, to_dict
from questless.contracts.summary import summarise
from questless.player import ActionError
from tests.conftest import SCENARIOS, drought, mine_collapse

TOWN = SCENARIOS / "storytellers_town.toml"
PLANS = SCENARIOS / "stories"
STORIES = [
    ("storytellers_town", "first_frost"),
    ("storytellers_station", "long_dark"),
]


def town(**rules) -> Simulation:
    cfg = load_scenario(TOWN)
    return Simulation.from_scenario(
        dataclasses.replace(cfg, story=dataclasses.replace(cfg.story, **rules))
    )


def told(scenario: str, plan: str, days: int = 60) -> Simulation:
    sim = Simulation.from_scenario(SCENARIOS / f"{scenario}.toml")
    assert sim.play(story.load_plan(PLANS / f"{plan}.toml"), days) == []
    return sim


# --- replay and honesty -------------------------------------------------------------------------


@pytest.mark.parametrize("scenario, plan", STORIES)
def test_a_told_world_replays_exactly_and_its_quests_hold_up(scenario, plan, tmp_path):
    sim = told(scenario, plan)
    loaded = Simulation.load(sim.save(tmp_path / "told.json"))  # raises on any mismatch
    assert loaded.world.state_hash() == sim.world.state_hash()
    assert loaded.story() == sim.story() and loaded.world.pressures == sim.world.pressures
    assert sim.contracts() and not any(sim.audit().values())


@pytest.mark.parametrize("scenario, plan", STORIES)
def test_quests_say_a_storyteller_was_behind_them(scenario, plan):
    sim = told(scenario, plan)
    first = sim.story()[0]
    assert first["quests"]
    quest = sim.contract(first["quests"][0])
    root = next(e for e in quest.provenance.chain if e.kind == "pressure")
    assert root.tick == first["started"]
    assert any("by the storyteller" in line for line in sim.explain(quest.id))
    assert summarise(sim.world, quest).startswith(f"{first['name']} struck on day")


@pytest.mark.parametrize("used, plain", [("town", "baseline"), ("station", "station")])
def test_a_desk_nobody_uses_changes_nothing(used, plain):
    a = Simulation.from_scenario(SCENARIOS / f"storytellers_{used}.toml")
    b = Simulation.from_scenario(SCENARIOS / f"{plain}.toml")
    a.step(30)
    b.step(30)
    assert a.world.state_hash() == b.world.state_hash()
    assert a.story() == []


def test_a_pressure_moves_no_coin_goods_or_prices_itself():
    sim = town()
    sim.step(20)
    before = sim.world.state_dict()
    sim.press("hard_winter", 20, "Testing.")
    after = sim.world.state_dict()
    changed = {k for k in after if after[k] != before.get(k)}
    assert changed == {"shocks", "actions", "pressures"}


# --- the budget ---------------------------------------------------------------------------------


def test_points_are_places_times_days_at_a_standstill():
    sim = town()
    price = {k: p["points_a_day"] for k, p in sim.story_desk()["pressures"].items()}
    assert price == {
        "hard_winter": 0.6,
        "flooded_mine": 0.8,
        "snowed_in": 1.4,  # the road carries both the farms' and the mine's goods
        "good_harvest": 0.3,
    }
    sim.press("hard_winter", 20, "Half as bad.", strength=0.5)
    assert sim.world.modifiers.shocks[0].factor == 0.7
    assert sim.story_desk()["points"] == 20 - 6


def test_points_refill_daily_up_to_the_cap():
    sim = town(budget=10, refill=0.5, most_saved=12, at_once=5)
    sim.press("hard_winter", 10, "Spend six.")
    assert sim.story_desk()["points"] == 4
    sim.step(4)
    assert sim.story_desk()["points"] == 6
    sim.step(30)
    assert sim.story_desk()["points"] == 12
    sim.press("hard_winter", 10, "Points past the cap were never there to spend.")
    assert sim.story_desk()["points"] == 6


@pytest.mark.parametrize(
    "args, problem",
    [
        (("dragon", 10, "Why not."), "not one of"),
        (("hard_winter", 9, "Too short."), "10 to 30 days"),
        (("hard_winter", 31, "Too long."), "10 to 30 days"),
        (("hard_winter", 10.0, "Not whole."), "integer"),
        (("hard_winter", 10, " "), "why"),
        (("hard_winter", 10, "Two\nlines."), "one line"),
        (("hard_winter", 10, "x" * 201), "200 characters"),
        (("hard_winter", 10, "Nothing.", 0.0), "above 0"),
        (("hard_winter", 10, "Too strong.", 1.1), "at most 1"),
        (("hard_winter", 10, "Not a number.", float("nan")), "finite"),
        (("hard_winter", 10, "Too weak to matter.", 1e-9), "too weak"),
        (("flooded_mine", 30, "Costs 24 of 20."), "20 are left"),
        (("hard_winter", 10**5000, "Far too long."), "10 to 30 days"),
        (("hard_winter", "10", "Text."), "integer"),
        (("hard_winter", 10, "Backwards.", -0.5), "above 0"),
        (([], 10, "Not even a name."), "not one of"),
    ],
)
def test_a_refused_pressure_changes_nothing(args, problem):
    sim = town()
    before = sim.world.state_hash()
    with pytest.raises(ActionError, match=problem):
        sim.press(*args)
    assert sim.world.state_hash() == before


def test_a_near_miss_on_the_budget_is_still_refused():
    sim = town(budget=5.9)
    with pytest.raises(ActionError, match="costs 6 points and 5.9 are left"):
        sim.press("hard_winter", 10, "A tenth of a point short.")


def test_stopping_the_haulers_costs_as_much_as_stopping_the_road():
    raw = load_raw(TOWN)
    raw["story"]["pressures"] = {
        "market_fire": {
            "name": "Market fire",
            "effect": "site_output",
            "site": "market",  # merchants and smiths both work here
            "factor": 0.0,
            "days": [1, 10],
        }
    }
    sim = Simulation.from_scenario(parse_scenario(raw))
    assert sim.story_desk()["pressures"]["market_fire"]["points_a_day"] == 3
    sim.press("market_fire", 1, "It spread from the forge.")
    sim.step()
    assert sim.world.stats[0].transport.capacity == 0


def test_the_same_pressure_cannot_run_twice_at_once():
    sim = town()
    sim.press("hard_winter", 10, "First.")
    with pytest.raises(ActionError, match="already running"):
        sim.press("hard_winter", 10, "Twice as bad.")
    sim.step(10)
    sim.press("hard_winter", 10, "Another year.")


def test_only_so_many_at_once():
    sim = town(at_once=1)
    sim.press("hard_winter", 10, "First.")
    with pytest.raises(ActionError, match="most this world allows"):
        sim.press("snowed_in", 5, "Second.")
    sim.step(10)
    sim.press("snowed_in", 5, "Now there's room.")


def test_a_world_with_a_desk_takes_no_unbudgeted_shocks():
    with pytest.raises(ActionError, match="story desk"):
        town().shock("site_output", 0.1, 90, "Meteor", "farms")


def test_a_world_without_a_desk_has_no_storyteller(baseline):
    sim = Simulation.from_scenario(baseline)
    with pytest.raises(ActionError, match="no story desk"):
        sim.press("hard_winter", 10, "Please.")
    assert sim.story() == []
    with pytest.raises(ValueError, match="no story desk"):
        sim.story_desk()


# --- what players may know ----------------------------------------------------------------------


def test_players_learn_the_length_and_price_only_afterwards():
    sim = town()
    sim.press("hard_winter", 10, "A reason everyone can read.")
    (now,) = sim.story()
    assert now["why"] == "A reason everyone can read."
    assert now["ended"] is None and now["points"] is None
    assert "10" not in json.dumps(now)
    sim.step(10)
    (later,) = sim.story()
    assert later["ended"] == 10 and later["points"] == 6


# --- with and without the story -----------------------------------------------------------------


def test_the_effect_compares_with_the_untold_world():
    sim = told("storytellers_town", "first_frost")
    untold = Simulation.from_scenario(TOWN)
    untold.step(60)
    effect = sim.story_effect()
    assert effect["without"] == {
        "quests": len(untold.contracts()),
        "hungry_days": sum(s.hungry_npcs for s in untold.world.stats),
    }
    assert effect["with"]["quests"] == len(sim.contracts()) > effect["without"]["quests"]
    assert effect["player_actions_lost"] == 0


def test_the_worlds_own_shocks_stay_when_the_story_is_taken_out():
    cfg = dataclasses.replace(
        load_scenario(TOWN), shocks=(mine_collapse(start=10), drought(start=70))
    )
    untold = Simulation.from_scenario(cfg)
    untold.step(60)
    sim = Simulation.from_scenario(cfg)
    sim.play(story.load_plan(PLANS / "first_frost.toml"), 60)
    twin, lost = without_story(sim.world)
    assert lost == 0
    assert twin.state_hash() == untold.world.state_hash() != sim.world.state_hash()


def test_the_effect_reports_player_actions_that_no_longer_fit():
    sim = town()
    sim.step(20)
    sim.press("hard_winter", 30, "To make a quest.")
    quest = sim.run_until_contract()
    assert quest is not None
    sim.accept(quest)
    sim.step()
    assert sim.story_effect()["player_actions_lost"] == 1


def test_causes_can_be_tested_against_a_pressure():
    sim = told("storytellers_town", "first_frost", days=45)
    first = sim.contracts()[0].id
    # The storyteller's presses aren't a player's moves, so they don't make causes untestable.
    winter = next(c for c in sim.tested_causes(first) if c.name == "Hard winter")
    assert winter.verdict == "needed"
    assert any(b.shocks == ("Hard winter",) and b.holds for b in sim.but_for(first))


# --- files --------------------------------------------------------------------------------------


HARD = {"name": "Strike", "effect": "site_output", "factor": 0.4, "days": [1, 9]}


def _broken(change) -> dict:
    raw = load_raw(TOWN)
    change(raw["story"])
    return raw


@pytest.mark.parametrize(
    "change, problem",
    [
        (lambda s: s.update(budget=-1), "story.budget"),
        (lambda s: s.update(most_saved=5), "story.most_saved"),
        (lambda s: s.update(at_once=0), "story.at_once"),
        (lambda s: s.update(pressures={}), "at least one"),
        (lambda s: s.update(bugdet=3), "unknown keys"),
        (lambda s: s["pressures"]["hard_winter"].update(site="moon"), "moon"),
        (lambda s: s["pressures"]["hard_winter"].pop("site"), "need a site"),
        (lambda s: s["pressures"]["hard_winter"].update(factor=1), "change nothing"),
        (lambda s: s["pressures"]["hard_winter"].update(days=[0, 5]), "days"),
        (lambda s: s["pressures"]["hard_winter"].update(name="a\nb"), "one line"),
        (lambda s: s["pressures"]["snowed_in"].update(site="farms"), "every road"),
    ],
)
def test_bad_rules_are_refused(change, problem):
    with pytest.raises(ConfigError, match=problem):
        parse_scenario(_broken(change))


def test_a_pressure_nobody_would_feel_is_refused():
    raw = _broken(lambda s: s["pressures"]["hard_winter"].update(site="ruins"))
    raw["sites"] = {"mine": {}, "farms": {}, "ruins": {}}
    with pytest.raises(ConfigError, match="nobody makes or hauls"):
        parse_scenario(raw)


def test_a_depot_with_nothing_to_haul_is_refused_too():
    raw = _broken(lambda s: s.update(pressures={"strike": {**HARD, "site": "depot"}}))
    raw["sites"] = {"mine": {}, "farms": {}, "depot": {}}
    raw["professions"]["merchant"]["site"] = "depot"
    parse_scenario(raw)  # fine while the mine and the farms need hauling
    for job in ("farmer", "miner"):
        raw["professions"][job]["site"] = "market"
    with pytest.raises(ConfigError, match="nobody makes or hauls"):
        parse_scenario(raw)


def test_the_rules_survive_a_save():
    cfg = load_scenario(TOWN)
    assert parse_scenario(to_dict(cfg)) == cfg


@pytest.mark.parametrize(
    "text, problem",
    [
        ('name = "x"', "missing"),
        ('name = "x"\npress = 3', "array of tables"),
        ('name = "x"\n[[press]]\nday = 1\npressure = "a"\ndays = 2', "why"),
        ('name = "x"\n[[press]]\nday = -1\npressure = "a"\ndays = 2\nwhy = "b"', "day"),
        ("name = ", "invalid TOML"),
    ],
)
def test_bad_plans_are_refused(text, problem, tmp_path):
    path = tmp_path / "plan.toml"
    path.write_text(text)
    with pytest.raises(ConfigError, match=problem):
        story.load_plan(path)


def test_playing_a_plan_part_way():
    plan = story.load_plan(PLANS / "first_frost.toml")
    sim = Simulation.from_scenario(TOWN)
    left = sim.play(plan, 30)
    assert sim.day == 30 and [p.pressure for p in left] == ["snowed_in"]
    with pytest.raises(ValueError, match="has passed"):
        sim.play(plan, 30)


# --- the command line ---------------------------------------------------------------------------


def test_the_command_line_tells_a_story(capsys):
    args = ["run", str(TOWN), "--days", "50", "--story", str(PLANS / "first_frost.toml")]
    assert main([*args, "--brief"]) == 0
    out = capsys.readouterr().out
    assert "First Frost" in out and "I want to see who shares" in out and "Without it:" in out
    assert main([*args, "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert [p["pressure"] for p in data["story"]] == ["hard_winter", "snowed_in"]
    assert data["story_plan"] == {"name": "First Frost", "not_reached": []}
    assert data["story_effect"]["with"]["quests"] == len(data["contracts"])


def test_the_command_line_says_what_it_did_not_reach(capsys):
    args = ["run", str(TOWN), "--days", "30", "--story", str(PLANS / "first_frost.toml")]
    assert main([*args, "--brief"]) == 0
    assert "not reached: snowed_in on day 35" in capsys.readouterr().out
    assert main([*args, "--json"]) == 0
    (left,) = json.loads(capsys.readouterr().out)["story_plan"]["not_reached"]
    assert left["pressure"] == "snowed_in"


def test_the_command_line_refuses_a_plan_that_breaks_the_rules(capsys, tmp_path):
    plan = tmp_path / "greedy.toml"
    plan.write_text(
        'name = "Greedy"\n[[press]]\nday = 3\npressure = "flooded_mine"\ndays = 30\nwhy = "All."'
    )
    assert main(["run", str(TOWN), "--days", "5", "--story", str(plan)]) == 2
    assert "Greedy, day 3" in capsys.readouterr().err
    assert main(["run", str(TOWN), "--story", str(tmp_path / "none.toml")]) == 2


def test_conservation_holds_through_a_story():
    sim = told("storytellers_station", "long_dark", days=80)  # checked every tick as well
    sim.world.check_invariants()
    fresh = Simulation.from_scenario(SCENARIOS / "storytellers_station.toml")

    def coin(world) -> int:
        return sum(held.get("coin", 0) for held in world.ledger.snapshot().values())

    assert coin(sim.world) == coin(fresh.world)

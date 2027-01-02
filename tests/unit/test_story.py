# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""The story desk: a storyteller adds pressure from a published budget, and nothing else."""

import dataclasses
import json
from types import SimpleNamespace

import pytest

from questless import Simulation, story
from questless.audit import cited_shock_indexes, without_story
from questless.cli import main
from questless.config import (
    ConfigError,
    ShockEffect,
    load_raw,
    load_scenario,
    parse_scenario,
    to_dict,
)
from questless.contracts import causes
from questless.contracts.summary import summarise
from questless.export import _event_rows
from questless.player import ActionError
from questless.sim import press
from questless.sim.ledger import Asset
from questless.sim.market import anyone_wants_more, hoarded, stock_target, usual_target
from questless.sim.shocks import Modifiers, Shock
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
        "bad_harvest_talk": 1,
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


# --- rumours ------------------------------------------------------------------------------------


TALK = {
    "name": "Talk",
    "effect": "hoarding",
    "good": "food",
    "factor": 3,
    "days": [1, 9],
}
WHISPERS = [("storytellers_town", "loose_talk"), ("storytellers_station", "false_alarm")]


def hoarding(good: str, factor: float, days: int = 20, start: int = 20, **kw) -> Shock:
    return Shock("Talk", ShockEffect.HOARDING, start, start + days, factor, good=Asset(good), **kw)


@pytest.mark.parametrize("scenario, plan", WHISPERS)
def test_a_rumour_replays_exactly_and_what_it_causes_holds_up(scenario, plan, tmp_path):
    sim = told(scenario, plan)
    loaded = Simulation.load(sim.save(tmp_path / "told.json"))
    assert loaded.world.state_hash() == sim.world.state_hash()
    assert sim.contracts() and not any(sim.audit().values())
    assert sim.story_effect()["without"]["quests"] < len(sim.contracts())


def test_people_want_more_only_of_that_good_and_only_while_the_word_is_about():
    sim = town()
    sim.step(20)
    world, food = sim.world, Asset.FOOD
    npc = world.npcs_in_order()[0]
    usual = {g: stock_target(world, npc, g) for g in world.goods}
    sim.press("bad_harvest_talk", days=5, why="x", strength=0.5)
    now = {g: stock_target(world, npc, g) for g in world.goods}
    assert now[food] == 3 * usual[food]  # five times at full strength, so three at half
    assert {g: n for g, n in now.items() if g != food} == {
        g: n for g, n in usual.items() if g != food
    }
    sim.step(5)
    assert stock_target(world, npc, food) == usual[food]


def test_nobody_wants_more_than_the_factor_says():
    assert hoarded(3, 1.5) == 4 and hoarded(1, 1.9) == 1
    assert hoarded(100, 1.15) == 115  # 100 * 1.15 is a hair under 115 in floating point


def test_two_rumours_about_a_good_do_not_add_up():
    world = town().world
    for factor in (2.0, 3.0):
        world.modifiers.add(hoarding("food", factor, start=0))
    assert world.modifiers.hoarding(Asset.FOOD, 0) == 3
    assert world.modifiers.hoarding(Asset.TOOLS, 0) == 1


def test_a_quest_names_the_rumour_and_no_failed_harvest():
    sim = told("storytellers_town", "loose_talk")
    talk = sim.story()[0]
    quest = sim.contract(talk["quests"][0])
    kinds = [e.kind for e in quest.provenance.chain]
    assert kinds[:2] == ["pressure", "stocking_up"] and "production_drop" not in kinds
    lines = sim.explain(quest.id)
    assert "people wanted up to 5 times their usual stock (talk of a bad harvest, " in lines[0]
    assert "spread by the storyteller" in lines[0]
    assert "buyers asked for" in lines[1]
    text = summarise(sim.world, quest)
    assert text.startswith("Talk of a bad harvest spread on day 20. Buyers asked for ")
    rumour = next(c for c in sim.tested_causes(quest.id) if c.name == "Talk of a bad harvest")
    assert rumour.verdict == "needed" and rumour.cited
    tale = next(t for t in sim.tales() if quest.id in t.quests)
    assert any(
        "People wanted up to 5 times their usual food. A storyteller spread this." in line
        for line in tale.lines
    )


def test_a_haul_quest_names_the_rumour_too():
    """It is posted because buyers go short while goods wait, and the rumour is why they do."""
    sim = Simulation.from_scenario(SCENARIOS / "bandits.toml")
    sim.step(14)
    sim.shock("hoarding", 4, 20, "Talk", good="food")
    sim.step(20)
    haul = next(c for c in sim.contracts() if c.kind == "transport" and c.good == "food")
    chain = haul.provenance.chain
    asked = next(i for i, e in enumerate(chain) if e.kind == "stocking_up")
    short = next(e for e in chain if e.kind == "unfilled_demand")
    assert asked in short.caused_by and len(cited_shock_indexes(sim.world, haul)) == 2
    assert not any(sim.audit().values())


def test_a_true_rumour_is_named_beside_the_failed_harvest():
    sim = town()
    sim.step(20)
    sim.press("hard_winter", days=13, why="x")
    sim.press("bad_harvest_talk", days=20, why="x")
    sim.step(20)
    both = [c for c in sim.contracts() if len(cited_shock_indexes(sim.world, c)) == 2]
    assert both
    kinds = {e.kind for e in both[0].provenance.chain}
    assert {"production_drop", "stocking_up"} <= kinds
    assert not any(sim.audit().values())


def test_a_quest_asks_for_what_people_usually_keep_not_what_they_would_hoard():
    sim = told("storytellers_town", "loose_talk")
    for c in sim.contracts():
        for person, units in c.beneficiaries.items():
            npc = sim.world.npcs[person]
            assert units <= max(usual_target(sim.world, npc, c.good), 1)


def test_a_rumour_that_is_over_or_drowned_out_is_not_a_cause():
    sim = town()
    sim.step(30)
    world = sim.world
    for shock in (
        hoarding("food", 3, 5, 15),
        hoarding("food", 2, 9, 25),
        hoarding("food", 4, 9, 25),
    ):
        world.modifiers.add(shock)
    world.stats[15:20] = [_asking(world, s, 500, 400) for s in world.stats[15:20]]
    world.tick = 29
    world.stats[25:] = [_asking(world, s, 500, 400) for s in world.stats[25:]]
    walk = causes._Walk(world, base_tick=14, since=20)  # the first ended ten days ago
    assert [s.factor for s in causes._rumours(walk, Asset.FOOD)] == [4]
    assert causes._rumours(walk, Asset.TOOLS) == []


def _asking(world, stats, units, put_by):
    now, world.tick = world.tick, stats.tick
    heeded = tuple(press.heeded(world, world.npcs_in_order()[0], Asset.FOOD))
    world.tick = now
    food = dataclasses.replace(stats.market[Asset.FOOD], demand=units, put_by=put_by, heeded=heeded)
    return dataclasses.replace(stats, market={**stats.market, Asset.FOOD: food})


@pytest.mark.parametrize("put_by, cited", [(20, 0), (21, 1)])
def test_over_a_fifth_of_what_buyers_ask_for_must_be_hoarding(put_by, cited):
    sim = town()
    sim.step(30)
    world = sim.world
    world.modifiers.add(hoarding("food", 3, 9, 29))
    world.stats[29] = _asking(world, world.stats[29], 100, put_by)
    world.tick = 29  # as when a contract is posted, at the end of the day
    walk = causes._Walk(world, base_tick=19, since=27)
    assert len(causes._hoarding(walk, Asset.FOOD)) == cited


def test_the_market_counts_only_what_is_asked_for_beyond_the_usual():
    sim = town()
    sim.step(20)
    twin = town()
    twin.step(20)
    sim.press("bad_harvest_talk", days=5, why="x")
    sim.step(1)
    twin.step(1)
    talk, calm = (s.world.stats[-1].market[Asset.FOOD] for s in (sim, twin))
    # On the first day both towns still hold the same food, so the difference is the hoarding.
    assert calm.put_by == 0 and talk.demand - talk.put_by == calm.demand
    sim.step(5)
    assert sim.world.stats[-1].market[Asset.FOOD].put_by == 0


@pytest.mark.parametrize("seed", [2, 3])
def test_a_rumour_nobody_could_afford_to_act_on_is_never_named(seed):
    """Smiths short of coin can't ask for more ore, whatever they hear. Their real shortage must
    not be blamed on the talk."""
    cfg = dataclasses.replace(load_scenario(SCENARIOS / "mine_disaster.toml"), seed=seed)
    sim, twin = Simulation.from_scenario(cfg), Simulation.from_scenario(cfg)
    sim.step(25)
    sim.shock("hoarding", 10, 20, "Ore talk", good="iron_ore")
    sim.step(20)
    twin.step(45)
    ids = [c.id for c in sim.contracts()]
    assert ids and ids == [c.id for c in twin.contracts()]
    assert not any("ore talk" in line for i in ids for line in sim.explain(i))


def test_a_rumour_in_the_first_days_is_named_too():
    sim = town()
    sim.press("bad_harvest_talk", days=20, why="x")
    sim.step(20)
    assert sim.contracts() and sim.story()[0]["quests"]
    assert not any(sim.audit().values())


def test_both_causes_of_an_upstream_shortage_are_linked(monkeypatch):
    world = town().world
    walk = causes._Walk(world, base_tick=0, since=0)
    monkeypatch.setattr(causes, "measure", lambda w, key, tick: float(key[-1] == 3))
    monkeypatch.setattr(causes, "_explain_scarcity", lambda *a: [4, 5])
    i = causes._share_rise(walk, "miner", "hungry", "hunger", Asset.FOOD, 0)
    assert walk.chain[i].caused_by == (4, 5)


def test_an_export_says_what_was_hoarded():
    arm = SimpleNamespace(changes={})
    world = SimpleNamespace(modifiers=Modifiers([hoarding("food", 3)]))
    assert _event_rows(world, arm)[0][-1] == "hoarding x3 for food (scenario)"


def test_a_rumour_nobody_acted_on_is_never_named():
    """A later, weaker rumour in a real shortage: buyers ask for more every day, but not for it."""
    cfg = load_scenario(SCENARIOS / "iron_shortage.toml")
    idle = hoarding("tools", 1.5, 80)  # one and a half spare tools is still one
    assert not anyone_wants_more(Simulation.from_scenario(cfg).world, Asset.TOOLS, 1.5)
    sim = Simulation.from_scenario(cfg)
    sim.world.modifiers.add(idle)
    sim.step(70)
    assert any(c.good == "tools" for c in sim.contracts())
    assert not any("talk" in line for c in sim.contracts() for line in sim.explain(c.id))


def test_a_rumour_may_not_outlast_twenty_days():
    with pytest.raises(ConfigError, match="at most 20 days"):
        parse_scenario(_broken(lambda s: s["pressures"].update(t={**TALK, "days": [5, 21]})))


def test_a_weaker_rumour_adds_nothing_while_a_stronger_one_runs():
    weak = {**TALK, "name": "Whispers", "factor": 2}
    sim = Simulation.from_scenario(
        parse_scenario(_broken(lambda s: s["pressures"].update(weak=weak)))
    )
    sim.press("bad_harvest_talk", days=5, why="x")
    with pytest.raises(ActionError, match="too weak"):
        sim.press("weak", days=9, why="x")
    sim.step(5)
    sim.press("weak", days=9, why="x")


def test_what_people_hoard_is_not_for_sale():
    sim = town()
    sim.step(20)
    on_offer = sim.world.stats[-1].market[Asset.FOOD].supply
    assert on_offer > 0
    sim.press("bad_harvest_talk", days=9, why="x")
    with pytest.raises(ActionError):
        sim.buy("food", on_offer)


def test_a_rumour_needs_buyers_to_have_asked_for_more():
    sim = town()
    sim.step(30)
    sim.world.modifiers.add(hoarding("food", 3, 9, 28))  # added late, so nobody ever acted on it
    sim.world.tick = 29  # as when a contract is posted
    walk = causes._Walk(sim.world, base_tick=25, since=28)
    assert causes._hoarding(walk, Asset.FOOD) == [] and walk.chain == []


# What it costs


def test_a_rumour_costs_the_days_of_use_people_put_by():
    sim = town()
    price = sim.story_desk()["pressures"]["bad_harvest_talk"]
    # People keep 2 to 5 days of food, 3.5 on average, and want four times that on top: 14 days.
    assert price["most_points"] == 14
    talk = sim.world.config.story.pressures["bad_harvest_talk"]
    assert story.cost(sim.world, talk, 20, 0.5) == 7
    assert story.cost(sim.world, talk, 10) == 10  # never more than ten days with no harvest


def test_a_rumour_about_equipment_counts_how_long_a_spare_lasts():
    rust = {**TALK, "good": "tools", "factor": 2, "days": [1, 20]}
    raw = _broken(lambda s: s["pressures"].update(rust=rust))
    sim = Simulation.from_scenario(parse_scenario(raw))
    rust = sim.world.config.story.pressures["rust"]
    assert story.cost(sim.world, rust, 20) == 10  # one more tool each, at a tenth a day
    sim.press("rust", days=9, why="x")


def test_a_rumour_too_weak_to_act_on_is_refused_and_costs_nothing():
    raw = _broken(lambda s: s["pressures"].update(rust={**TALK, "good": "tools"}))
    sim = Simulation.from_scenario(parse_scenario(raw))
    with pytest.raises(ActionError, match="too weak"):
        sim.press("rust", days=9, strength=0.4, why="x")  # 1.8 tools: still one spare
    assert sim.story() == [] and sim.story_desk()["points"] == 20
    assert sim.world.modifiers.shocks == []


@pytest.mark.parametrize(
    "change, problem",
    [
        ({"good": None}, "needs a good"),
        ({"good": "moonbeams"}, "good"),
        ({"good": "coin"}, "coin is not a good"),
        ({"factor": 0.5}, "more than 1"),
        ({"factor": 11}, "at most 10"),
        ({"factor": 1.1}, "too weak"),  # nobody keeps more than five days of food
        ({"good": "tools", "factor": 1.5}, "too weak"),  # one spare tool stays one
        ({"site": "farms"}, "not at one place"),
        ({"effect": "transport_capacity"}, "only hoarding is about a good"),
    ],
)
def test_bad_rumours_are_refused_everywhere(change, problem):
    table = {k: v for k, v in {**TALK, **change}.items() if v is not None}
    with pytest.raises(ConfigError, match=problem):
        parse_scenario(_broken(lambda s: s["pressures"].update(talk=table)))
    days = table.pop("days")[1]
    raw = load_raw(SCENARIOS / "baseline.toml")
    raw["shocks"] = [{**table, "start": 1, "duration": days}]
    with pytest.raises(ConfigError, match=problem):
        parse_scenario(raw)
    sim = Simulation.from_scenario(SCENARIOS / "baseline.toml")
    with pytest.raises(ActionError):
        sim.shock(duration=days, **table)
    assert sim.world.modifiers.shocks == [] and sim.world.actions == []


def test_a_rumour_about_something_nobody_keeps_is_refused():
    raw = _broken(lambda s: s["pressures"].update(talk={**TALK, "good": "feathers"}))
    raw["goods"]["feathers"] = {"base_price": 2, "price_floor": 0.5, "price_ceiling": 2}
    with pytest.raises(ConfigError, match="nobody here keeps any feathers"):
        parse_scenario(raw)


def test_a_game_or_a_world_file_can_start_one_too(tmp_path):
    raw = load_raw(SCENARIOS / "baseline.toml")
    talk = {k: v for k, v in TALK.items() if k != "days"}
    raw["shocks"] = [{**talk, "start": 3, "duration": 9}]
    cfg = parse_scenario(raw)
    assert parse_scenario(to_dict(cfg)) == cfg
    sim = Simulation.from_scenario(cfg)
    sim.step(5)
    sim.shock("hoarding", 2, 4, "Whispers", good="tools")
    sim.step(5)
    assert [(s["name"], s["good"], s["ended"]) for s in sim.shocks()] == [
        ("Talk", "food", None),
        ("Whispers", "tools", 9),
    ]
    news = [e for e in sim.events() if e["type"] == "shock.started"]
    assert [e["data"]["good"] for e in news] == ["food", "tools"]
    loaded = Simulation.load(sim.save(tmp_path / "talk.json"))
    assert loaded.world.state_hash() == sim.world.state_hash()


def test_the_rumours_good_is_saved_with_the_world():
    cfg = load_scenario(TOWN)
    assert parse_scenario(to_dict(cfg)) == cfg
    assert to_dict(cfg)["story"]["pressures"]["bad_harvest_talk"]["good"] == "food"

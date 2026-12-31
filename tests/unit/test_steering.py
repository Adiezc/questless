# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""Who steers a world: studio, campaign, vote, anyone and chance, and what each may not do."""

import dataclasses
import json

import pytest

from questless import Simulation, steering, story
from questless.audit import without_story
from questless.check import check
from questless.cli import main
from questless.config import ConfigError, load_raw, load_scenario, parse_scenario, to_dict
from questless.player import ActionError
from tests.conftest import SCENARIOS

CAMPAIGN = SCENARIOS / "campaign_town.toml"
COUNCIL = SCENARIOS / "council_station.toml"
WILD = SCENARIOS / "wild_town.toml"
PLAN = SCENARIOS / "stories" / "the_closing_pass.toml"


def steered(seed: int = 7, **ways) -> Simulation:
    """The storyteller's town, steered as the tables say."""
    raw = load_raw(SCENARIOS / "storytellers_town.toml")
    raw["steering"] = ways
    return Simulation.from_scenario(parse_scenario(raw), seed=seed)


def ballot(sim: Simulation, proposal: str, **votes: bool) -> None:
    for who, yes in votes.items():
        sim.vote(who, proposal, yes)


# --- replay -------------------------------------------------------------------------------------


def campaign_run() -> Simulation:
    sim = Simulation.from_scenario(CAMPAIGN)
    sim.play(story.load_plan(PLAN), 60)
    return sim


def council_run() -> Simulation:
    sim = Simulation.from_scenario(COUNCIL)
    sim.step(20)
    sim.press("solar_storm", 5, "Before the handover.", by="studio")
    sim.step(20)
    p = sim.propose("dockers", "reactor_fault", 20, "An overhaul we can't put off.")
    ballot(sim, p, ice_miners=True, dockers=True, reactor_crew=True)
    sim.step(20)
    return sim


def wild_run() -> Simulation:
    sim = Simulation.from_scenario(WILD)
    sim.step(5)
    sim.press("snowed_in", 5, "Because I can.", by="passer-by")
    sim.step(70)
    return sim


@pytest.mark.parametrize("run", [campaign_run, council_run, wild_run])
def test_a_steered_world_replays_exactly(run, tmp_path):
    sim = run()
    assert len(sim.story()) >= 2
    loaded = Simulation.load(sim.save(tmp_path / "steered.json"))  # raises on any mismatch
    assert loaded.world.pressures == sim.world.pressures
    assert loaded.steering() == sim.steering()
    assert not any(sim.audit().values())
    # Followed live or collected afterwards, the news is the same.
    live = run_followed(run)
    assert live == sim.events()
    # And the story comes out whole, although votes and dice act by themselves.
    twin, lost = without_story(sim.world)
    assert twin.pressures == [] and twin.modifiers.shocks == [] and lost == 0


def run_followed(run) -> list:
    """The same run with ``events()`` called from the first day on."""
    original = Simulation.from_scenario

    def following(*args, **kwargs):
        sim = original(*args, **kwargs)
        sim.events()
        return sim

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(Simulation, "from_scenario", staticmethod(following))
        return run().events()


def test_stepping_the_world_directly_steers_it_the_same_way():
    sim = Simulation.from_scenario(WILD)
    direct = Simulation.from_scenario(WILD)
    sim.step(80)
    direct.world.step(80)
    assert sim.world.pressures and sim.world.state_hash() == direct.world.state_hash()


@pytest.mark.parametrize("path", [CAMPAIGN, COUNCIL, WILD])
def test_the_rules_survive_a_save(path):
    cfg = load_scenario(path)
    assert parse_scenario(to_dict(cfg)) == cfg


def test_a_story_without_steering_keeps_its_old_hash():
    """Saves made before [steering] existed must still load."""
    sim = Simulation.from_scenario(SCENARIOS / "storytellers_town.toml")
    sim.press("hard_winter", 10, "As ever.")
    (pressed,) = sim.world.state_dict()["pressures"]
    assert set(pressed) == {"tick", "pressure", "days", "strength", "points", "why", "shock"}
    assert set(sim.world.actions[0]["args"]) == {"pressure", "days", "why", "strength"}


# --- the studio ---------------------------------------------------------------------------------


def test_only_the_named_people_steer_a_studio_world():
    sim = steered(studio={"who": ["studio"]})
    with pytest.raises(ActionError, match="say who this is from"):
        sim.press("hard_winter", 10, "Me.")
    with pytest.raises(ActionError, match="mallory can't start"):
        sim.press("hard_winter", 10, "Me.", by="mallory")
    sim.press("hard_winter", 10, "Us.", by="studio")
    (told,) = sim.story()
    assert (told["how"], told["by"]) == ("studio", "studio")


def test_a_studio_hands_over_on_the_day_it_said():
    sim = Simulation.from_scenario(COUNCIL)
    with pytest.raises(ActionError, match="nothing can be put to a vote today"):
        sim.propose("dockers", "solar_storm", 5, "Early.")
    sim.step(39)
    sim.press("solar_storm", 3, "Our last day.", by="studio")
    sim.step(5)
    with pytest.raises(ActionError, match="Deciding today: vote"):
        sim.press("rich_seam", 10, "One more?", by="studio")


def test_a_world_that_does_not_say_who_steers_takes_no_names():
    sim = Simulation.from_scenario(SCENARIOS / "storytellers_town.toml")
    with pytest.raises(ActionError, match=r"no \[steering\] table"):
        sim.press("hard_winter", 10, "Me.", by="maren")
    assert sim.steering()["who"] == ["Whoever runs this world."]


# --- the campaign -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "die, modifier, difficulty, simple, degrees",
    [
        (10, 5, 15, "success", "success"),  # reaching it is enough
        (10, 4, 15, "failure", "failure"),
        (15, 10, 15, "success", "critical_success"),
        (4, 1, 15, "failure", "critical_failure"),
        (20, 0, 21, "failure", "success"),  # a natural 20 lifts it one step
        (20, 0, 40, "failure", "failure"),
        (20, 5, 15, "success", "critical_success"),
        (1, 20, 15, "success", "failure"),  # and a natural 1 drops it one
        (1, 30, 15, "success", "success"),
        (1, 0, 15, "failure", "critical_failure"),
    ],
)
def test_how_checks_turn_out(die, modifier, difficulty, simple, degrees):
    assert steering.outcome("pass_or_fail", die, modifier, difficulty) == simple
    assert steering.outcome("four_degrees", die, modifier, difficulty) == degrees


def gm(seed: int, difficulty: int, pressure: str = "hard_winter") -> Simulation:
    sim = steered(seed, campaign={"game_masters": ["maren"], "dice": "pass_or_fail"})
    check = {"attempt": "They try.", "difficulty": difficulty}
    sim.press(pressure, 10, "A chapter.", by="maren", check=check)
    return sim


def test_a_good_roll_softens_trouble_and_costs_less():
    good, bad = gm(1, 1), gm(1, 100)
    assert good.world.modifiers.shocks[0].factor == 0.7
    assert bad.world.modifiers.shocks[0].factor == 0.4
    assert (good.story_desk()["points"], bad.story_desk()["points"]) == (17, 14)
    roll = good.story()[0]["roll"]
    assert roll["outcome"] == "success" and 1 <= roll["die"] <= 20


def test_a_good_roll_brings_more_of_a_gift():
    assert gm(1, 1, "good_harvest").world.modifiers.shocks[0].factor == 1.3
    assert gm(1, 100, "good_harvest").world.modifiers.shocks[0].factor == 1.15


def test_dice_are_fair_enough_and_cannot_be_tried_again():
    faces = [gm(seed, 10).story()[0]["roll"]["die"] for seed in range(200)]
    assert set(faces) == set(range(1, 21))
    assert faces[:5] == [gm(seed, 10).story()[0]["roll"]["die"] for seed in range(5)]


def test_the_full_price_must_be_in_hand_before_the_roll():
    sim = steered(campaign={"game_masters": ["maren"], "dice": "pass_or_fail"})
    with pytest.raises(ActionError, match="costs 24 points"):
        sim.press(
            "flooded_mine", 30, "All.", by="maren", check={"attempt": "Try.", "difficulty": 1}
        )
    assert sim.story() == [] and sim.world.actions == []


@pytest.mark.parametrize(
    "check, problem",
    [
        ({"difficulty": 10}, "attempt"),
        ({"attempt": "x", "difficulty": 0}, "difficulty"),
        ({"attempt": "x", "difficulty": 10, "modifier": 1.5}, "modifier"),
        ({"attempt": "x", "difficulty": 10, "modifier": 1000}, "at most 100"),
        ({"attempt": "x", "difficulty": 10, "die": 20}, "unknown"),
        ("20", "table"),
    ],
)
def test_bad_checks_are_refused(check, problem):
    sim = steered(campaign={"game_masters": ["maren"], "dice": "four_degrees"})
    with pytest.raises(ActionError, match=problem):
        sim.press("hard_winter", 10, "A chapter.", by="maren", check=check)


def test_only_a_game_master_calls_for_checks():
    sim = steered(studio={"who": ["studio"]})
    with pytest.raises(ActionError, match="game master"):
        sim.press("hard_winter", 10, "Us.", by="studio", check={"attempt": "x", "difficulty": 10})


# --- votes --------------------------------------------------------------------------------------


def test_a_carried_vote_starts_by_itself_and_says_so():
    sim = steered(vote={"voting_days": 3})
    p = sim.propose("ana", "hard_winter", 20, "Let's see.", strength=0.5)
    ballot(sim, p, ana=True, bo=True, cy=False)
    sim.vote("cy", p, True)  # changing your mind replaces your vote
    sim.vote("cy", p, False)
    (seen,) = sim.steering()["proposals"]
    assert (seen["yes"], seen["no"], seen["status"]) == (2, 1, "open")
    assert "votes" not in seen  # how each person voted isn't shown
    sim.step(3)
    assert sim.story() == [] and sim.steering()["proposals"][0]["status"] == "passed"
    with pytest.raises(ActionError, match="over"):
        sim.vote("bo", p, False)
    sim.step(25)
    (told,) = sim.story()
    assert (told["how"], told["by"], told["proposal"], told["started"]) == ("vote", "ana", p, 3)
    assert sim.steering()["proposals"][0]["status"] == "started"


def test_quests_name_the_vote_not_a_storyteller():
    sim = steered(vote={"voting_days": 1})
    sim.step(20)
    sim.vote("ana", sim.propose("ana", "hard_winter", 30, "Let's see."), True)
    sim.step(30)
    quests = sim.story()[0]["quests"]
    assert quests
    text = " ".join(sim.explain(quests[0]))
    assert "by a vote" in text and "storyteller" not in text
    assert any("A vote chose this." in line for t in sim.tales() for line in t.lines)
    assert any(b.holds for b in sim.but_for(quests[0]))
    # Voting isn't trading, so it doesn't make causes untestable.
    assert all(
        c.verdict != "can't tell" or "player" not in c.reason for c in sim.tested_causes(quests[0])
    )


@pytest.mark.parametrize(
    "votes, carried",
    [
        ({"a": True, "b": True}, False),  # too few took part
        ({"a": True, "b": True, "c": False}, True),
        ({"a": True, "b": False, "c": False}, False),
        ({"a": True, "b": True, "c": False, "d": False}, False),  # half isn't a majority
        ({}, False),
    ],
)
def test_one_person_one_vote(votes, carried):
    sim = steered(vote={"voting_days": 1, "quorum": 3})
    ballot(sim, sim.propose("a", "hard_winter", 10, "Why not."), **votes)
    sim.step(2)
    assert bool(sim.story()) is carried


@pytest.mark.parametrize(
    "yes, carried",
    [
        # 5 members for 100 people: 3 are 60% of members, and they must speak for 65 people.
        ("ice_miners reactor_crew", False),  # 65 people but only 2 members
        ("ice_miners reactor_crew security", True),
        ("ice_miners dockers security", False),  # 63 people
        ("reactor_crew dockers hydroponics security", True),  # only one holds out: can't block
        ("dockers hydroponics security", False),
        ("ice_miners reactor_crew dockers hydroponics security", True),
    ],
)
def test_qualified_majority_needs_members_and_people(yes, carried):
    sim = Simulation.from_scenario(COUNCIL)
    sim.step(40)
    p = sim.propose("security", "solar_storm", 5, "A drill.")
    ballot(sim, p, **dict.fromkeys(yes.split(), True))
    assert set(sim.steering()["proposals"][0]["votes"]) == set(yes.split())
    sim.step(4)
    assert bool(sim.story()) is carried


def test_an_exact_share_is_enough():
    sim = steered(
        vote={
            "voting_days": 1,
            "majority": 0.55,
            "members": {f"m{i}": 1 for i in range(20)},
            "majority_of_people": 0.55,
        }
    )
    p = sim.propose("m0", "hard_winter", 10, "Eleven of twenty is 55%.")
    ballot(sim, p, **{f"m{i}": True for i in range(10)})
    assert not steering.passed(sim.world, sim.world.proposals[0])
    sim.vote("m10", p, True)
    assert steering.passed(sim.world, sim.world.proposals[0])
    assert steering._reaches(23_212_046, 0.55, 42_203_720)  # exactly 55%, which floats miss
    assert not steering._reaches(23_212_045, 0.55, 42_203_720)


def test_a_vote_cannot_spend_what_the_world_does_not_have():
    sim = steered(vote={"voting_days": 1})
    first = sim.propose("ana", "flooded_mine", 25, "All the points.")
    second = sim.propose("bo", "hard_winter", 25, "And then some.")
    ballot(sim, first, ana=True)
    ballot(sim, second, ana=True)
    sim.step(2)
    assert [p["pressure"] for p in sim.story()] == ["flooded_mine"]
    assert [p["status"] for p in sim.steering()["proposals"]] == ["started", "passed_not_started"]


def test_nobody_can_carry_out_a_vote_that_did_not_happen():
    sim = steered(vote={"voting_days": 2})
    p = sim.propose("ana", "hard_winter", 10, "Please.")
    ask = {"pressure": "hard_winter", "days": 10, "why": "Please.", "strength": 1.0, "proposal": p}
    with pytest.raises(ActionError, match="no result to carry out"):
        sim.act("press", **ask)
    sim.step(2)
    with pytest.raises(ActionError, match="no result to carry out"):  # nobody voted
        sim.act("press", **ask)
    p = sim.propose("ana", "hard_winter", 10, "Please.")
    sim.vote("ana", p, True)
    sim.step(2)
    with pytest.raises(ActionError, match="isn't what"):
        sim.act("press", **{**ask, "proposal": p, "days": 30})
    with pytest.raises(ActionError, match="can't start"):
        sim.press("hard_winter", 10, "Please.", by="ana")


def test_bad_votes_are_refused():
    sim = Simulation.from_scenario(COUNCIL)
    sim.step(40)
    with pytest.raises(ActionError, match="not one of"):
        sim.propose("mallory", "solar_storm", 5, "Hello.")
    p = sim.propose("dockers", "solar_storm", 5, "Hello.")
    with pytest.raises(ActionError, match="already has a proposal open"):
        sim.propose("dockers", "rich_seam", 10, "And another.")
    with pytest.raises(ActionError, match="not one of"):
        sim.vote("mallory", p, True)
    with pytest.raises(ActionError, match="true or false"):
        sim.vote("dockers", p, 1)
    with pytest.raises(ActionError, match="no proposal"):
        sim.vote("dockers", "P-0009", True)
    with pytest.raises(ActionError, match="3 to 15 days"):
        sim.propose("security", "solar_storm", 99, "Forever.")
    with pytest.raises(ActionError, match="isn't steered by votes"):
        steered(chance={"a_day": 0.1}).propose("ana", "hard_winter", 10, "Hm.")


# --- anyone, and chance -------------------------------------------------------------------------


def test_anyone_may_and_then_waits():
    sim = steered(anyone={"wait_days": 20})
    sim.press("snowed_in", 5, "Snow!", by="ana")
    sim.press("good_harvest", 10, "Sun!", by="bo")
    sim.step(19)
    with pytest.raises(ActionError, match="ana can start the next one on day 20"):
        sim.press("snowed_in", 5, "Snow again!", by=" ana ")
    sim.step(1)
    sim.press("snowed_in", 5, "Snow again!", by="ana")
    assert [p["how"] for p in sim.story()] == ["anyone"] * 3


def test_nobody_can_pose_as_the_dice():
    sim = steered(chance={"a_day": 0.05}, anyone={"wait_days": 1})
    with pytest.raises(ActionError, match="the dice didn't say that"):
        sim.press("hard_winter", 10, "Trust me.", by="chance")
    with pytest.raises(ConfigError, match="reserved"):
        steered(studio={"who": ["chance"]})


def test_chance_differs_by_seed_and_keeps_to_its_days_and_budget():
    runs = []
    for seed in range(1, 9):
        sim = steered(seed, chance={"a_day": 0.3, "first_day": 10, "last_day": 60})
        sim.step(90)
        days = [p["started"] for p in sim.story()]
        assert days and min(days) >= 10 and max(days) <= 60
        assert {p["how"] for p in sim.story()} == {"chance"}
        assert sim.story_desk()["points"] >= 0
        runs.append(tuple((p.tick, p.pressure) for p in sim.world.pressures))
    assert len(set(runs)) == len(runs)


def test_removing_one_pressure_leaves_the_other_rolls_alone():
    from questless.audit import _counterfactual

    sim = steered(3, chance={"a_day": 0.3, "first_day": 10})
    sim.step(90)
    assert len(sim.world.pressures) > 2
    twin, _, rejected = _counterfactual(sim.world, frozenset({0}), sim.day)
    assert rejected == []
    assert [(p.tick, p.pressure, p.strength) for p in twin.pressures] == [
        (p.tick, p.pressure, p.strength) for p in sim.world.pressures[1:]
    ]


def test_the_check_tries_what_chance_starts():
    report = check(WILD, seeds=3, days=60)
    assert report.ok
    assert any(line.startswith("chance started") for line in report.facts)


def test_a_refused_player_is_not_told_what_is_left():
    sim = steered(anyone={"wait_days": 1})
    sim.press("flooded_mine", 20, "Mine!", by="ana")
    with pytest.raises(ActionError) as refused:
        sim.press("hard_winter", 30, "And this!", by="bo")
    assert str(refused.value) == "this world can't afford that today"


def test_causes_of_a_rolled_quest_are_tested_without_rolling_again():
    from questless.attribution import _replay

    sim = steered(3, chance={"a_day": 0.3, "first_day": 10})
    sim.step(90)
    n = len(sim.world.modifiers.shocks)
    assert n > 1
    twin = _replay(sim.world, frozenset(range(n)), None, sim.day)
    assert twin.modifiers.shocks == sim.world.modifiers.shocks


@pytest.mark.parametrize(
    "ways",
    [
        {"campaign": {"game_masters": ["ana"], "dice": "pass_or_fail", "last_day": 4}},
        {"anyone": {"wait_days": 1, "last_day": 4}},
        {"studio": {"who": ["ana"], "last_day": 4}},
    ],
)
def test_power_ends_on_the_last_day(ways):
    sim = steered(**ways)
    sim.step(4)
    sim.press("snowed_in", 5, "Just in time.", by="ana")
    sim.step(1)
    with pytest.raises(ActionError, match="ana can't start a pressure today"):
        sim.press("good_harvest", 10, "Too late.", by="ana")


def test_a_game_master_may_leave_the_dice_alone():
    sim = steered(campaign={"game_masters": ["maren"], "dice": "four_degrees"})
    sim.press("hard_winter", 10, "It just snows.", by="maren")
    (told,) = sim.story()
    assert told["how"] == "campaign" and told["roll"] is None


def test_a_softened_pressure_is_never_free():
    sim = steered(campaign={"game_masters": ["maren"], "dice": "four_degrees"})
    check = {"attempt": "Easy.", "difficulty": 1, "modifier": 50}
    sim.press("hard_winter", 10, "A flurry.", strength=0.002, by="maren", check=check)
    assert sim.world.pressures[0].points == 0.01


def test_a_carried_vote_cannot_be_started_later():
    sim = steered(vote={"voting_days": 1})
    first = sim.propose("ana", "flooded_mine", 25, "All the points.")
    second = sim.propose("bo", "hard_winter", 10, "Later, then.")
    ballot(sim, first, ana=True)
    ballot(sim, second, ana=True)
    sim.step(2)
    assert sim.steering()["proposals"][1]["status"] == "passed_not_started"
    with pytest.raises(ActionError, match="no result to carry out"):
        sim.act("press", pressure="hard_winter", days=10, why="Later, then.", proposal=second)


def test_what_the_world_could_never_afford_is_not_put_to_a_vote():
    raw = load_raw(SCENARIOS / "storytellers_town.toml")
    raw["story"].update(budget=5, most_saved=5)
    raw["steering"] = {"vote": {"voting_days": 1}}
    sim = Simulation.from_scenario(parse_scenario(raw))
    with pytest.raises(ActionError, match="never has more than 5"):
        sim.propose("ana", "hard_winter", 10, "Six points.")


def test_votes_are_part_of_the_state_a_save_checks():
    a, b = (steered(vote={"voting_days": 3}) for _ in range(2))
    for sim, yes in ((a, True), (b, False)):
        sim.vote("ana", sim.propose("ana", "hard_winter", 10, "Well?"), yes)
    assert a.world.state_hash() != b.world.state_hash()


def test_published_shares_are_not_rounded():
    sim = steered(vote={"voting_days": 1, "majority": 0.501}, chance={"a_day": 0.004})
    text = " ".join(sim.steering()["who"])
    assert "50.1% of the votes" in text and "a 0.4% chance" in text


# --- rumours ------------------------------------------------------------------------------------


def test_a_good_roll_calms_a_rumour():
    good, bad = (gm(1, difficulty, "bad_harvest_talk") for difficulty in (1, 100))
    assert good.world.modifiers.shocks[0].factor == 3
    assert bad.world.modifiers.shocks[0].factor == 5


def test_a_roll_may_leave_nothing_of_a_rumour():
    sim = steered(campaign={"game_masters": ["maren"], "dice": "four_degrees"})
    check = {"attempt": "They laugh it off.", "difficulty": 1, "modifier": 50}
    sim.press("bad_harvest_talk", 10, "Talk.", strength=0.1, by="maren", check=check)
    assert sim.story()[0]["roll"]["outcome"] in ("success", "critical_success")


@pytest.mark.parametrize(
    "source, words",
    [
        ("vote", "started by a vote"),
        ("anyone", "spread by someone with the right to"),
        ("chance", "started by chance"),
        ("storyteller", "spread by the storyteller"),
    ],
)
def test_evidence_says_who_started_a_rumour(source, words):
    from questless.contracts.provenance import Evidence
    from questless.sim.shocks import PRESSURE_KINDS
    from questless.tales import _cause

    e = Evidence(3, PRESSURE_KINDS[source], "market:food", "talk_factor", 5.0)
    assert e.is_hoarding and words in e.render()
    assert ("storyteller" in _cause(e, {})) is (source == "storyteller")


def test_a_voted_rumour_replays_and_comes_out_whole(tmp_path):
    sim = steered(vote={"voting_days": 2})
    sim.step(20)
    sim.vote("ana", sim.propose("ana", "bad_harvest_talk", 20, "Is it true?"), True)
    sim.step(25)
    assert sim.story()[0]["how"] == "vote"
    loaded = Simulation.load(sim.save(tmp_path / "talk.json"))
    assert loaded.events() == sim.events()
    twin, lost = without_story(sim.world)
    assert twin.modifiers.shocks == [] and lost == 0


# --- files and the command line -----------------------------------------------------------------


@pytest.mark.parametrize(
    "ways, problem",
    [
        ({}, "say who steers"),
        ({"king": {}}, "unknown keys"),
        ({"studio": {"who": []}}, "at least one name"),
        ({"studio": {"who": ["a", "a "]}}, "twice"),
        ({"studio": {"who": ["a"], "first_day": 5, "last_day": 4}}, "before first_day"),
        ({"campaign": {"game_masters": ["a"], "dice": "d6"}}, "not one of"),
        (
            {
                "campaign": {
                    "game_masters": ["a"],
                    "dice": "pass_or_fail",
                    "outcomes": {"success": 1.0, "failure": 0.5},
                }
            },
            "worse result",
        ),
        ({"vote": {"voting_days": 0}}, "voting_days"),
        ({"vote": {"voting_days": 1, "majority": 0.5}}, "more than 0.5"),
        ({"vote": {"voting_days": 1, "block_at_least": 2}}, "only mean something with members"),
        ({"vote": {"voting_days": 1, "members": {"a": 1}}}, "at least two"),
        ({"vote": {"voting_days": 1, "members": {"a": 1, "b": 0}}}, "members.b"),
        ({"vote": {"voting_days": 1, "members": {"a": 1, "b": 1}, "quorum": 2}}, "quorum"),
        (
            {"vote": {"voting_days": 1, "members": {"a": 1, "b": 1}, "block_at_least": 3}},
            "only 2 members",
        ),
        ({"anyone": {"wait_days": 0}}, "wait_days"),
        ({"chance": {"a_day": 0}}, "never happen"),
        ({"chance": {"a_day": 1.5}}, "a_day"),
    ],
)
def test_bad_rules_are_refused(ways, problem):
    with pytest.raises(ConfigError, match=problem):
        steered(**ways)


def test_steering_needs_something_to_steer():
    raw = load_raw(SCENARIOS / "baseline.toml")
    raw["steering"] = {"chance": {"a_day": 0.1}}
    with pytest.raises(ConfigError, match=r"no \[story\] table"):
        parse_scenario(raw)


def test_every_way_is_described():
    sim = Simulation.from_scenario(COUNCIL)
    studio, council = sim.steering()["who"]
    assert studio == "The studio decides: studio. Day 0 to 39."
    assert "55% of them, speaking for 65% of the people" in council
    assert "unless fewer than 2 hold out" in council and "From day 40" in council
    json.dumps(sim.steering())
    others = steered(
        campaign={"game_masters": ["maren"], "dice": "four_degrees"},
        vote={"voting_days": 1, "quorum": 5},
        anyone={"wait_days": 3},
        chance={"a_day": 0.05},
    )
    text = " ".join(others.steering()["who"])
    assert "maren" in text and "at least 5" in text and "waits 3 days" in text and "5%" in text


def test_the_command_line_plays_a_campaign(capsys):
    args = ["run", str(CAMPAIGN), "--days", "50", "--story", str(PLAN), "--brief"]
    assert main(args) == 0
    out = capsys.readouterr().out
    assert "Who steers: A campaign led by maren" in out
    assert "decided by maren. The players help bring the harvest in" in out and "d20" in out
    assert main([*args, "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["story"][0]["roll"]["difficulty"] == 12 and data["steering"]["who"]


def test_a_plan_without_a_name_is_refused_where_names_matter():
    plan = dataclasses.replace(story.load_plan(PLAN), by=None)
    with pytest.raises(ActionError, match="say who this is from"):
        Simulation.from_scenario(CAMPAIGN).play(plan, 20)

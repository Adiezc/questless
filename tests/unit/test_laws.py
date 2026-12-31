# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""Laws that say what they're for: aims, ends, renewal, results, and whether it was the law."""

import pytest

from questless import Simulation, attribution, audit, laws
from questless.aims import MEASURES, OF_A_GOOD, Aim, average, parse_aim, reached
from questless.audit import rebuild
from questless.cli import main
from questless.config import ConfigError, load_raw, parse_scenario, to_dict
from questless.player import ActionError
from tests.conftest import SCENARIOS

FED = {"measure": "hungry", "at_most": 0.05}
TAX, WAGE = "town.market_tax", "town.guard_wage"


def town(base: str = "proving_town", **vote) -> Simulation:
    data = load_raw(SCENARIOS / f"{base}.toml")
    data["steering"]["vote"].update(vote)
    return Simulation.from_scenario(parse_scenario(data))


def carry(sim: Simulation, rule: str, value, *, by: str = "ana", **terms) -> str:
    p = sim.propose_rule(by, rule, value, "Because.", **terms)
    for voter in ("ana", "ben", "cy"):
        sim.vote(voter, p, True)
    return p


def test_a_law_ends_by_itself_and_reports():
    sim = town()
    sim.step(10)
    p = carry(sim, TAX, 0.1, aim=FED, days=5)
    sim.step(3)
    seen = []
    for _ in range(7):
        sim.step(1)
        seen.append(sim.config.town.market_tax)
    assert seen == [0.1] * 5 + [0.05] * 2  # it held on days 13 to 17
    (law,) = sim.steering()["laws"]
    assert (law["proposal"], law["started"], law["until"], law["ended"]) == (p, 13, 18, 18)
    assert law["status"] == "ended" and law["goes_back_to"] == 0.05
    hungry = [s.hungry_npcs / 100 for s in sim.world.stats]
    assert law["before"] == round(sum(hungry[8:13]) / 5, 4)
    assert law["during"] == round(sum(hungry[13:18]) / 5, 4)
    assert law["text"] == "Tax on sales: 5% to 10%, until day 18."
    asked = sim.steering()["proposals"][0]
    assert asked["text"] == "Tax on sales: 10%, for 5 days. Aim: people who are hungry at most 5%."
    assert (asked["aim"], asked["days"]) == (FED, 5)


def test_a_running_law_reports_so_far_without_a_verdict():
    sim = town()
    carry(sim, TAX, 0.1, aim=FED, days=20)
    sim.step(3)
    sim.act("change_rule", proposal="P-0001")
    assert sim.steering()["laws"][0]["during"] is None
    assert "starts today" in sim.steering()["laws"][0]["result"]
    with pytest.raises(ActionError, match="hasn't run"):
        sim.law_effect("P-0001")
    sim.step(5)
    law = sim.steering()["laws"][0]
    assert law["status"] == "in_force" and law["ended"] is None
    assert law["result"].endswith("so far.") and "eached" not in law["result"]


def test_voting_again_renews_a_law_and_dropping_it_lets_it_end():
    sim = town()
    first = carry(sim, TAX, 0.1, aim=FED, days=10)
    sim.step(10)  # it runs from day 3 to 12, and this vote is counted on day 13
    second = carry(sim, TAX, 0.1, aim=FED, days=6)
    sim.step(4)
    assert sim.config.town.market_tax == 0.1
    one, two = sim.steering()["laws"]
    assert (one["proposal"], one["status"], one["ended"]) == (first, "replaced", 13)
    assert (two["proposal"], two["status"]) == (second, "in_force")
    assert two["goes_back_to"] == 0.05
    sim.step(6)
    assert sim.config.town.market_tax == 0.05


def test_a_law_can_be_renewed_until_the_morning_it_goes():
    sim = town()
    carry(sim, TAX, 0.1, aim=FED, days=10)
    sim.step(13)  # the morning of day 13: the law still stands until the day runs
    assert sim.config.town.market_tax == 0.1
    carry(sim, TAX, 0.1, aim=FED, days=10)
    sim.step(1)
    assert sim.config.town.market_tax == 0.05  # it goes, and comes back when the vote is counted
    sim.step(3)
    assert sim.config.town.market_tax == 0.1


def test_the_report_on_a_finished_law_never_changes():
    sim = town("voting_town")
    carry(sim, TAX, 0.1, aim=FED, days=3)
    sim.step(8)
    before = sim.steering()["laws"][0]
    assert before["goes_back_to"] == before["became"] == 0.05
    carry(sim, TAX, 0.2)
    sim.step(5)
    assert sim.steering()["laws"][0] == before
    carry(sim, TAX, 0.1, aim=FED, days=3)
    carry(sim, TAX, 0.15, by="ben")
    sim.step(5)
    late = sim.steering()["laws"][1]
    assert (late["goes_back_to"], late["became"], late["status"]) == (0.2, 0.15, "replaced")


def test_a_replay_that_missed_a_players_deed_is_called_a_guess(monkeypatch):
    sim = town()
    p = carry(sim, WAGE, 12, aim=FED, days=5)
    sim.step(9)
    assert sim.law_effect(p).conclusive
    real = audit._replay_lenient
    for missed in range(7):
        count = iter(range(7))

        def one_misses(*args, missed=missed, count=count):
            twin, dropped, rejected = real(*args)
            return twin, dropped, [3] if next(count) == missed else rejected

        monkeypatch.setattr(audit, "_replay_lenient", one_misses)
        effect = sim.law_effect(p)
        assert not effect.conclusive and "so this is a guess" in effect.render()


def test_a_law_ends_on_time_in_the_replays_behind_a_quests_cause():
    sim = town()
    carry(sim, WAGE, 12, aim=FED, days=20)
    sim.step(40)
    shocks = frozenset(range(len(sim.world.modifiers.shocks)))
    twin = attribution._replay(sim.world, shocks, None, sim.day, laws=1)
    assert twin.config.town.guard_wage == 7 and twin.prices == sim.world.prices


def test_a_plain_change_for_good_keeps_the_hash_it_had_before_laws_could_end():
    sim = town("voting_town")
    carry(sim, TAX, 0.1)
    sim.step(4)
    state = sim.world.state_dict()
    assert set(state["rules"][0]) == {"tick", "rule", "before", "after", "proposal"}
    assert not {"aim", "days"} & set(state["proposals"][0])


def test_a_law_goes_back_to_the_last_change_that_was_for_good():
    sim = town("voting_town")
    carry(sim, TAX, 0.08)
    sim.step(4)
    carry(sim, TAX, 0.2, aim=FED, days=10)
    sim.step(4)
    carry(sim, TAX, 0.12, by="ben", aim=FED, days=5)  # replaces it, and doesn't bring it back
    sim.step(4)
    assert sim.config.town.market_tax == 0.12
    sim.step(5)
    assert sim.config.town.market_tax == 0.08


def test_a_temporary_law_can_be_made_permanent_or_struck_down():
    sim = town("voting_town")
    carry(sim, TAX, 0.2, aim=FED, days=30)
    sim.step(4)
    carry(sim, TAX, 0.2)
    sim.step(40)
    assert sim.config.town.market_tax == 0.2
    sim = town()
    carry(sim, TAX, 0.2, aim=FED, days=30)
    sim.step(4)
    carry(sim, TAX, 0.05)  # allowed without an aim even here: it only puts back the lasting rule
    sim.step(4)
    assert sim.config.town.market_tax == 0.05
    assert sim.steering()["laws"][0]["status"] == "replaced"


def test_a_world_can_ask_every_law_for_an_aim_and_an_end():
    sim = town()
    for value, terms in (
        (0.1, {}),
        (0.1, {"aim": FED, "days": 91}),
        (0.05, {"aim": FED, "days": 91}),
    ):
        with pytest.raises(ActionError, match="must have an aim and end within 90 days"):
            sim.propose_rule("ana", TAX, value, "Because.", **terms)
    with pytest.raises(ActionError, match="already"):
        sim.propose_rule("ana", TAX, 0.05, "Because.")
    sim.propose_rule("ana", TAX, 0.1, "Because.", aim=FED, days=90)
    assert "must say what it aims at, and ends within 90 days" in sim.steering()["who"][0]
    assert parse_scenario(to_dict(sim.config)) == sim.config
    for vote in (
        {"laws_end_within": 0},
        {"laws_end_within": 3651},
        {"laws_end_within": True},
        {"rules": {}},
    ):
        with pytest.raises(ConfigError):
            data = load_raw(SCENARIOS / "council_station.toml" if "rules" in vote else PROVING)
            data["steering"]["vote"].update({"laws_end_within": 9} | vote)
            parse_scenario(data)


PROVING = SCENARIOS / "proving_town.toml"


@pytest.mark.parametrize(
    ("terms", "problem"),
    [
        ({"aim": FED}, "both an aim and days"),
        ({"days": 5}, "both an aim and days"),
        ({"aim": FED, "days": 0}, "days"),
        ({"aim": FED, "days": True}, "days"),
        ({"aim": FED, "days": 3651}, "at most 3650"),
        ({"aim": FED, "days": 10**4299}, "at most 3650"),
        ({"aim": "food", "days": 5}, "expected a table"),
        ({"aim": {"measure": "joy", "at_most": 1}, "days": 5}, "not one of"),
        ({"aim": {"measure": ["hungry"], "at_most": 1}, "days": 5}, "not one of"),
        ({"aim": {"measure": "hungry"}, "days": 5}, "either at_most or at_least"),
        ({"aim": {**FED, "at_least": 0}, "days": 5}, "either at_most or at_least"),
        ({"aim": {**FED, "at_most": 5}, "days": 5}, "at_most"),
        ({"aim": {**FED, "good": "food"}, "days": 5}, "means nothing"),
        ({"aim": {"measure": "price", "at_most": 5}, "days": 5}, "aim.good"),
        ({"aim": {"measure": "price", "good": "gold", "at_most": 5}, "days": 5}, "aim.good"),
        ({"aim": {"measure": "price", "good": "food", "at_most": -1}, "days": 5}, "below 0"),
    ],
)
def test_bad_aims_are_refused(terms, problem):
    sim = town("voting_town")
    with pytest.raises(ActionError, match=problem):
        sim.propose_rule("ana", TAX, 0.1, "Because.", **terms)
    assert not sim.world.proposals


def test_every_measure_reads_what_the_world_recorded():
    sim = town()
    sim.step(30)
    world, s = sim.world, sim.world.stats[29]
    food = s.market["food"]
    wages = s.wages_paid + s.wages_unpaid
    expected = {
        "hungry": s.hungry_npcs / len(world.npcs),
        "idle": s.idle_npcs / len(world.npcs),
        "unpaid_wages": s.wages_unpaid / wages,
        "richest_tenth": s.coin_top10_share,
        "price": s.prices["food"],
        "shortage": food.unfilled / food.demand,
    }
    assert set(expected) == set(MEASURES) and food.unfilled and s.hungry_npcs
    for measure, value in expected.items():
        good = {"good": "food"} if measure in OF_A_GOOD else {}
        aim = parse_aim(world, {"measure": measure, **good, "at_most": 1})
        assert average(world, aim, 29, 30) == round(value, 2 if measure == "price" else 4)
    assert average(world, aim, 5, 5) is None


def test_an_aim_is_reached_on_the_figure_people_read():
    assert reached(Aim("hungry", True, 0.05), 0.05) and not reached(
        Aim("hungry", True, 0.05), 0.0501
    )
    assert reached(Aim("idle", False, 0.2), 0.2) and not reached(Aim("idle", False, 0.2), 0.1999)


def test_laws_survive_a_save_and_are_announced_once(tmp_path):
    sim = town()
    sim.events()
    sim.step(5)
    carry(sim, TAX, 0.1, aim=FED, days=6)
    sim.step(20)
    news = [e for e in sim.events() if e["type"] in ("rule.changed", "law.ended")]
    assert [(e["type"], e["day"]) for e in news] == [("rule.changed", 8), ("law.ended", 14)]
    assert news[0]["data"]["until"] == 14 and news[1]["data"]["aim"] == FED
    assert news[1]["data"]["became"] == 0.05
    days = [e["day"] for e in sim.events()]
    assert days == sorted(days)
    path = tmp_path / "save.json"
    sim.save(path)
    again = Simulation.load(path)
    assert again.world.state_hash() == sim.world.state_hash()
    assert again.events() == sim.events() and again.steering() == sim.steering()
    rebuild(sim.world)
    other = town()
    other.step(5)
    carry(other, TAX, 0.1, aim=FED, days=6)
    other.world.step(20)
    assert other.world.state_hash() == sim.world.state_hash()


def test_reaching_an_aim_is_not_the_same_as_causing_it():
    """The guide's own example: hunger was over because the bandits had gone."""
    sim = town()
    sim.step(37)
    p = carry(sim, WAGE, 12, aim=FED, days=30)
    sim.step(34)
    law = sim.steering()["laws"][0]
    assert (law["before"], law["during"], law["reached"]) == (0.2557, 0.0, True)
    effect = sim.law_effect(p)
    assert effect.verdict == "no difference" and effect.conclusive
    assert effect.days == 30 and len(effect.with_it) == len(effect.without_it) == 4


def test_a_law_that_made_things_worse_is_told_apart_from_the_trouble():
    sim = town()
    sim.step(17)
    p = carry(sim, TAX, 0.2, aim=FED, days=60)
    sim.step(64)
    effect = sim.law_effect(p)
    assert effect.verdict == "hurt"
    assert effect.with_it[0] == sim.steering()["laws"][0]["during"] == 0.1427
    assert max(effect.without_it) == 0.1307
    assert "Every run did worse with the law." in effect.render()


def test_the_replay_without_a_law_keeps_every_later_vote_in_step():
    """Without the law the tax never leaves 5%, so putting it back would change nothing there. It
    must still count as a proposal, or every later id would name another one."""
    sim = town()
    first = carry(sim, TAX, 0.2, aim=FED, days=40)
    sim.step(4)
    carry(sim, TAX, 0.05)
    sim.step(4)
    third = carry(sim, WAGE, 12, aim=FED, days=20)
    sim.step(6)
    kept = []
    real = laws.average
    seen = pytest.MonkeyPatch()
    seen.setattr(laws, "average", lambda w, *a: kept.append(w) or real(w, *a))
    sim.law_effect(third)
    sim.law_effect(first)
    seen.undo()
    twins = [w for w in kept if w is not sim.world]
    assert all([p.id for p in w.proposals] == ["P-0001", "P-0002", "P-0003"] for w in twins[:7])
    assert [w.config.town.guard_wage for w in twins[:7]] == [12] * 3 + [7] * 4
    assert [len(w.proposals) for w in twins[7:]] == [2] * 7  # up to the day the first law went


@pytest.mark.parametrize(
    ("with_it", "without_it", "at_most", "verdict"),
    [
        ((0.1, 0.2), (0.3, 0.4), True, "helped"),
        ((0.1, 0.2), (0.3, 0.4), False, "hurt"),
        ((0.3, 0.4), (0.1, 0.2), True, "hurt"),
        ((0.3, 0.4), (0.1, 0.2), False, "helped"),
        ((0.1, 0.3), (0.3, 0.4), True, "can't tell"),
        ((0.1, 0.1), (0.1, 0.1), True, "no difference"),
    ],
)
def test_verdicts(with_it, without_it, at_most, verdict):
    aim = Aim("hungry", at_most, 0.05)
    assert laws.LawEffect("P-0001", aim, "x", 9, with_it, without_it, True).verdict == verdict


def test_only_laws_with_an_aim_have_an_effect_to_test():
    sim = town("voting_town")
    p = carry(sim, TAX, 0.1)
    sim.step(5)
    for one in (p, "P-0009"):
        with pytest.raises(ActionError, match="isn't a law with an aim"):
            sim.law_effect(one)
    assert not sim.steering()["laws"]
    assert main(["run", str(PROVING), "--days", "1", "--brief"]) == 0


def test_a_seat_can_ask_for_a_law_and_see_what_it_did():
    data = load_raw(SCENARIOS / "shared_town.toml")
    data["steering"] = {"vote": {"voting_days": 3, "rules": {TAX: [0.0, 0.2]}}}
    sim = Simulation.from_scenario(parse_scenario(data))
    ada = sim.join("ada")
    p = ada.act("propose_rule", rule=TAX, value=0.1, why="Because.", aim=FED, days=5)
    ada.act("vote", proposal=p, yes=True)
    sim.step(9)
    assert ada.steering()["laws"][0]["by"] == "ada"
    assert ada.law_effect(p).conclusive

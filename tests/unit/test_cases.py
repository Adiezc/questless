# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""Thefts, and investigations into them: who steals, what a job shows, leads, names and pay."""

import json

import pytest

from questless import Simulation, ark
from questless.config import ConfigError, load_raw, parse_scenario, to_dict
from questless.contracts import cases
from questless.contracts.engine import _shortfall
from questless.contracts.model import ContractKind
from questless.persistence import from_save, to_save
from questless.player import ActionError
from questless.server import Game
from questless.sim.ledger import Asset
from questless.sim.market import usual_target
from tests.conftest import SCENARIOS


def town(seed=2, players=None, theft=None, **terms) -> Simulation:
    raw = load_raw(SCENARIOS / "hungry_thieves.toml")
    raw["scenario"]["seed"] = seed
    raw["theft"].update(theft or {})
    raw["quests"]["investigate"].update(terms)
    if players:
        raw["players"] = {"places": 5, "buy_share_each": 0.1}
        raw["player"]["max_buy_share"] = 0.5
    return Simulation.from_scenario(parse_scenario(raw))


def first_case(sim: Simulation):
    for _ in range(150):
        for c in sim.contracts("open"):
            if c.kind is ContractKind.INVESTIGATE:
                return c
        sim.step()
    raise AssertionError("no investigation")


@pytest.fixture(scope="module")
def ready():
    """A save from the day the first investigation is posted, which takes a moment to reach."""
    sim = town()
    return first_case(sim).id, to_save(sim.world)


def opened(ready):
    cid, save = ready
    sim = Simulation(from_save(json.loads(json.dumps(save))))
    return sim, sim.contract(cid)


def culprit(sim, c):
    return sim.world.crime.cases[c.id].culprit


def test_only_the_hungry_steal_and_only_from_people_with_plenty():
    sim = town(theft={"chance": 0.5})
    needs, seen = sim.config.needs, 0
    for _ in range(100):
        sim.step()
        for theft, thief in sim.world.crime.tonight:
            seen += 1
            assert sim.world.npcs[thief].hunger > needs.hungry_after
            assert sim.world.ledger.balance(thief, Asset.FOOD) == theft.qty == 3
            assert sim.world.ledger.balance(theft.victim, Asset.FOOD) >= needs.food_per_day
    assert seen > 20
    assert len([e for e in sim.events() if e["type"] == "theft"]) == seen


def test_a_job_says_why_and_never_who(ready):
    sim, c = opened(ready)
    thief = culprit(sim, c)
    name = sim.world.npcs[thief].name
    why = " ".join(sim.explain(c.id))
    assert "theft from the Merchants Guild's people in 7 days" in c.reason
    assert "went hungry" in why and "was stolen from its people" in why
    told = [why, c.reason, sim.summarise(c.id), str(c), str(sim.graph(c.id)), str(sim.events())]
    assert not any(name in t or thief in t for t in told[:5])
    assert name not in told[5].split("theft")[-1]
    who = sim.npc(thief)
    assert who["name"] == name
    assert all(who[k] is None for k in ("coin", "goods", "hunger", "needs", "state", "at_site"))
    assert len(sim.suspects(c.id)) >= 3 and thief in {s["id"] for s in sim.suspects(c.id)}
    assert sim.verify(c.id) == []


def test_leads_rule_people_out_until_one_is_left(ready):
    sim, c = opened(ready)
    with pytest.raises(ActionError, match="accept it first"):
        sim.look_into(c.id, "trade")
    sim.accept(c.id)
    thief, left = culprit(sim, c), len(sim.suspects(c.id))
    for n, lead in enumerate(cases.LEADS, 1):
        found = sim.look_into(c.id, lead)
        now = sim.suspects(c.id)
        assert thief in {s["id"] for s in now} and all(s[lead] == found for s in now)
        assert len(now) <= left and c.progress["suspects"] == len(now)
        assert sim.quote(c.id).profit == round(100 * (1 - 0.15 * n))
        left = len(now)
        with pytest.raises(ActionError, match="know that already"):
            sim.look_into(c.id, lead)
        if n < len(cases.LEADS):
            other = [k for k in cases.LEADS if k not in c.progress["leads"]][0]
            with pytest.raises(ActionError, match="one lead a day"):
                sim.look_into(c.id, other)
        sim.step()
    assert left == 1


def test_the_right_name_pays_and_they_stop(ready):
    sim, c = opened(ready)
    sim.accept(c.id)
    sim.look_into(c.id, "hunger")
    coin, thief = sim.player()["coin"], culprit(sim, c)
    assert sim.accuse(c.id, thief) is True
    assert sim.player()["coin"] == coin + 85 and str(c.status) == "fulfilled"
    guild = c.requester.removeprefix("guild:")
    assert sim.player()["reputation"][guild] == c.rep_reward
    told = sim.events()[-1]
    assert told["type"] == "contract.delivered"
    assert told["data"]["named"] == thief and told["data"]["paid"] == 85
    assert sim.world.npcs[thief].name in told["text"]
    for _ in range(29):
        sim.step()
        assert thief not in {t for _, t in sim.world.crime.tonight}
    assert not any(sim.audit().values())
    assert from_save(to_save(sim.world)).state_hash() == sim.world.state_hash()


def test_the_wrong_name_ends_it_and_costs_reputation(ready):
    sim, c = opened(ready)
    sim.accept(c.id)
    thief, coin = culprit(sim, c), sim.player()["coin"]
    wrong = next(s["id"] for s in sim.suspects(c.id) if s["id"] != thief)
    for nobody in ("npc_999", "player", None):
        with pytest.raises(ActionError):
            sim.accuse(c.id, nobody)
    assert sim.accuse(c.id, wrong) is False
    assert sim.player()["coin"] == coin and str(c.status) == "expired"
    assert sim.player()["reputation"][c.requester.removeprefix("guild:")] == -c.rep_reward
    told = sim.events()[-1]
    assert told["type"] == "contract.expired" and told["data"]["accused"] == wrong
    assert sim.world.npcs[thief].name not in told["text"]
    assert sim.suspects(c.id) == []
    with pytest.raises(ActionError):
        sim.accuse(c.id, thief)
    sim.step(2)
    assert c.id not in sim.world.crime.cases and not any(sim.audit().values())


def test_giving_it_back_keeps_what_was_found_and_what_it_cost(ready):
    sim, c = opened(ready)
    sim.accept(c.id)
    sim.look_into(c.id, "hunger")
    left = sim.suspects(c.id)
    sim.abandon(c.id)
    assert sim.suspects(c.id) == left and sim.quote(c.id).profit == 85
    sim.accept(c.id)
    with pytest.raises(ActionError, match="one lead a day"):
        sim.look_into(c.id, "name")
    with pytest.raises(ActionError, match="ends when you name"):
        sim.deliver(c.id)


def test_one_that_nobody_takes_or_solves_runs_out(ready):
    sim, c = opened(ready)
    sim.step(sim.config.contracts.days_to_finish)
    assert str(c.status) == "expired" and "accused" not in c.outcome
    assert "Time ran out" in next(
        e["text"] for e in sim.events() if e["type"] == "contract.expired" and e["subject"] == c.id
    )


def test_a_case_is_posted_only_if_the_leads_can_settle_it():
    sim = town(seed=1, theft={"chance": 0.3}, thefts=1)
    seen = 0
    for _ in range(150):
        sim.step()
        for case in sim.world.crime.cases.values():
            seen += 1
            same = [p for p, f in case.people.items() if f == case.people[case.culprit]]
            assert same == [case.culprit] and len(case.people) >= 3
    assert seen


def test_people_being_watched_are_no_suspects(ready):
    sim, c = opened(ready)
    sim.accept(c.id)
    thief = culprit(sim, c)
    sim.accuse(c.id, thief)
    met = 0
    for _ in range(25):
        sim.step()
        for case in sim.world.crime.cases.values():
            met += 1
            assert thief not in case.people
    assert met


def test_a_first_theft_is_not_called_a_repeat():
    sim = town(seed=3, theft={"chance": 1.0}, thefts=1, suspects=2)
    c = first_case(sim)
    times = next(e.value for e in c.provenance.chain if e.kind == "thefts")
    assert times == 1 and " theft from " not in c.reason
    assert "from its people once in 7 days" in " ".join(sim.explain(c.id))
    assert [cases._nth(n) for n in (2, 3, 11, 21)] == ["2nd", "3rd", "11th", "21st"]


def test_a_food_job_posted_that_night_does_not_show_who_has_the_food():
    sim, met = town(theft={"chance": 0.5}), 0
    for _ in range(90):
        sim.step()
        for _, thief in sim.world.crime.tonight:
            met += 1
            want = usual_target(sim.world, sim.world.npcs[thief], Asset.FOOD)
            assert sim.world.ledger.balance(thief, Asset.FOOD) == 3
            assert _shortfall(sim.world, thief, Asset.FOOD) == want  # as if they had nothing
    assert met


def test_only_the_holder_can_ask_or_name_in_a_shared_world():
    sim = town(players=True)
    a, b = sim.join("ada"), sim.join("ben")
    c = first_case(sim)
    sim.step()  # people without a lately held job go first on the first day
    a.accept(c.id)
    with pytest.raises(ActionError, match="isn't your job"):
        b.look_into(c.id, "name")
    with pytest.raises(ActionError, match="isn't your job"):
        b.accuse(c.id, culprit(sim, c))
    a.look_into(c.id, "name")
    assert a.accuse(c.id, culprit(sim, c)) is True


def test_the_server_lists_suspects():
    game = Game(town().world.original)
    first_case(game.sim)
    c = next(c for c in game.contracts("open") if c["kind"] == "investigate")
    assert "suspects" not in c and c["progress"]["suspects"] >= 3
    one = game.contract(c["id"])
    assert len(one["suspects"]) == c["progress"]["suspects"] and one["quote"]["profit"] == 100
    assert game.people()[0]["goods"] is None
    json.dumps(one)


@pytest.mark.parametrize(
    ("table", "bad"),
    [
        ("theft", {"chance": 0}),
        ("theft", {"chance": 2}),
        ("theft", {"take": 0}),
        ("theft", {"take": 101}),
        ("theft", {"watched": 0}),
        ("theft", {"other": 1}),
        ("investigate", {"fade": 0.2}),
        ("investigate", {"fade": -0.1}),
        ("investigate", {"coin": 0}),
        ("investigate", {"coin": 50}),
        ("investigate", {"suspects": 1}),
        ("investigate", {"days": 31}),
    ],
)
def test_bad_terms_are_refused(table, bad):
    with pytest.raises(ConfigError, match=next(iter(bad))):
        town(**({"theft": bad} if table == "theft" else bad))


def test_investigations_need_thefts_and_both_survive_a_save():
    raw = load_raw(SCENARIOS / "hungry_thieves.toml")
    assert parse_scenario(to_dict(parse_scenario(raw))) == parse_scenario(raw)
    del raw["theft"]
    with pytest.raises(ConfigError, match=r"needs a \[theft\] table"):
        parse_scenario(raw)
    plain = Simulation.from_scenario("mine_disaster")
    assert plain.world.crime is None and "crime" not in plain.world.state_dict()
    assert plain.npc("npc_000")["goods"] is not None


def test_many_days_of_thefts_count_towards_a_large_copy():
    raw = to_dict(town().config)
    save = {"tick": 100_000, "scenario": raw}
    assert ark._crowded({**save, "tick": 10}) is None
    raw["professions"]["farmer"]["count"] = 200
    with_theft = ark._crowded(save)
    del raw["theft"]
    assert with_theft and ark._crowded(save) != with_theft

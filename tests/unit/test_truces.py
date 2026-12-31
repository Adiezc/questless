# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""Truce jobs: what each side would accept, the talks, days of peace, what breaks one, the pay."""

import json

import pytest

from questless import Simulation
from questless.config import ConfigError, load_raw, parse_scenario, to_dict
from questless.contracts import truces
from questless.contracts.model import ContractKind
from questless.persistence import from_save, to_save
from questless.player import ActionError
from questless.sim.institutions import Standing
from questless.sim.ledger import Asset
from tests.conftest import SCENARIOS


def road(players=False, change=None, **terms) -> Simulation:
    raw = load_raw(SCENARIOS / "uneasy_truce.toml")
    raw["quests"]["truce"].update(terms)
    if players:
        raw["players"] = {"places": 5, "buy_share_each": 0.1}
        raw["player"]["max_buy_share"] = 0.5
    if change:
        change(raw)
    return Simulation.from_scenario(parse_scenario(raw))


def first_job(sim: Simulation, days=40):
    for _ in range(days):
        for c in sim.contracts("open"):
            if c.kind is ContractKind.TRUCE:
                return c, sim.world.talks[c.id]
        sim.step()
    raise AssertionError("no truce job")


def agreed(sim: Simulation, toll=None):
    c, talks = first_job(sim)
    sim.accept(c.id)
    assert sim.propose_toll(c.id, toll or talks.most) == {"crew": True, "owners": True}
    return c, talks


def news(sim, kind):
    return [e for e in sim.world.institution_events if e.kind == kind]


def test_the_limits_come_from_a_week_of_books():
    sim, income = road(), []
    while not sim.contracts("open"):
        sim.step()
        income.append(sim.institutions()["crew"]["books"]["income"])
    c, talks = first_job(sim)
    assert len(income) == truces.WEEK
    assert talks.least == pytest.approx(0.6 * sum(income) / 7, abs=1)
    lost = sum(s.institutions["crew"].ransoms for s in sim.world.stats) / 7
    assert talks.least < talks.most and talks.most >= int(lost)
    assert "every day for a week" in c.reason and "The Black Lantern" in c.reason
    told = str([sim.explain(c.id), sim.summarise(c.id), c, sim.graph(c.id)])
    assert "least" not in told and c.progress == {"offers": []}
    assert not any(sim.audit().values())


def test_talks_are_one_a_day_and_each_side_answers_for_itself():
    sim = road()
    c, talks = first_job(sim)
    with pytest.raises(ActionError, match="accept it first"):
        sim.propose_toll(c.id, 50)
    sim.accept(c.id)
    for bad in (0, -5, 1.5, True, None):
        with pytest.raises(ActionError):
            sim.propose_toll(c.id, bad)
    assert c.progress["offers"] == []
    assert sim.propose_toll(c.id, talks.least - 1) == {"crew": False, "owners": True}
    with pytest.raises(ActionError, match="one proposal a day"):
        sim.propose_toll(c.id, talks.least)
    sim.step()
    assert sim.propose_toll(c.id, talks.most + 1) == {"crew": True, "owners": False}
    sim.step()
    assert sim.propose_toll(c.id, talks.least) == {"crew": True, "owners": True}
    assert news(sim, "truce")[0].facts["toll"] == talks.least
    with pytest.raises(ActionError, match="agreed on"):
        sim.propose_toll(c.id, 50)


def test_a_truce_holds_pays_and_ends():
    sim = road()
    c, talks = agreed(sim)
    with pytest.raises(ActionError, match="paid when it ends"):
        sim.abandon(c.id)
    with pytest.raises(ActionError, match="paid by itself"):
        sim.deliver(c.id)
    coin = sim.player()["coin"]
    assert c.deadline_tick == sim.day + 14
    for day in range(1, 15):
        sim.step()
        today = sim.world.stats[-1]
        assert not today.transport.held_up and not today.transport.robbed
        assert 0 < today.institutions["crew"].income <= talks.toll
        assert c.progress["held"] == day
    # At the most the owners would pay, there is nothing saved to share.
    assert str(c.status) == "fulfilled" and c.outcome["held"] == 14 and c.outcome["paid"] == 0
    assert sim.player()["coin"] == coin and not sim.world.talks
    assert news(sim, "truce_over") and not news(sim, "truce_broken")
    assert sim.player()["reputation"]["merchants"] == c.rep_reward
    sim.step()
    assert sim.world.stats[-1].transport.held_up
    assert from_save(to_save(sim.world)).state_hash() == sim.world.state_hash()
    assert not any(sim.audit().values())


def test_the_pay_is_a_share_of_what_was_saved():
    sim = road(coin=300)
    c, talks = first_job(sim)
    sim.accept(c.id)
    toll = (talks.least + talks.most) // 2
    sim.propose_toll(c.id, toll)
    coin = sim.player()["coin"]
    while c.live:
        sim.step()
    saved = (talks.most - toll) * c.outcome["held"]
    assert c.outcome["saved"] == saved
    assert c.outcome["paid"] == min(round(0.5 * saved), c.reward) == sim.player()["coin"] - coin
    told = next(e for e in sim.events() if e["type"] == "contract.delivered")
    assert told["data"]["paid"] == c.outcome["paid"] and "held for" in told["text"]


def test_a_crew_breaks_a_truce_that_robbing_would_beat():
    sim = road()
    c, talks = agreed(sim)
    talks.toll = 1  # as if prices had soared; this run doesn't replay
    sim.step(3)
    assert c.outcome["held"] == 3 and news(sim, "truce_broken")
    assert not sim.player()["reputation"]["merchants"]
    sim.step()
    assert sim.world.stats[-1].transport.held_up


def test_owners_who_cannot_pay_lose_their_truce():
    sim = road()
    c, _ = agreed(sim)
    ledger = sim.world.ledger
    for _ in range(3):
        for npc in sim.world.npcs:
            coin = ledger.balance(npc, Asset.COIN)
            ledger.transfer(npc, "outside", Asset.COIN, coin, tick=sim.day, reason="test")
        sim.step()
    assert news(sim, "truce_broken") and c.outcome["held"] == 3


def test_talks_that_fail_cost_reputation():
    sim = road(rounds=2)
    c, _ = first_job(sim)
    sim.accept(c.id)
    sim.propose_toll(c.id, 1)
    sim.abandon(c.id)
    sim.accept(c.id)
    with pytest.raises(ActionError, match="one proposal a day"):  # what was said stays said
        sim.propose_toll(c.id, 2)
    sim.step()
    before = sim.player()["reputation"]["merchants"]
    sim.propose_toll(c.id, 2)
    assert str(c.status) == "expired" and c.id not in sim.world.talks
    assert sim.player()["reputation"]["merchants"] == before - c.rep_reward
    assert "failed" in sim.events()[-1]["text"]
    sim.step()


def test_one_nobody_takes_runs_out_and_another_comes():
    sim = road()
    c, _ = first_job(sim)
    sim.step(sim.config.contracts.days_to_finish)
    assert str(c.status) == "expired"
    sim.step(15)
    assert sum(k.kind is ContractKind.TRUCE for k in sim.contracts()) == 2


def test_raiders_cannot_broker():
    sim = road()
    c, talks = first_job(sim)
    sim.take_post("crew")
    with pytest.raises(ActionError, match="with the raiders"):
        sim.accept(c.id)
    sim.leave_post()
    sim.accept(c.id)
    sim.take_post("crew")
    with pytest.raises(ActionError, match="don't trust"):
        sim.propose_toll(c.id, talks.least)


def test_nobody_asks_for_a_truce_with_a_crew_a_player_founded():
    sim = road()
    sim.world.institutions["crew"].founder = "player:friend"
    sim.step(20)
    assert not [c for c in sim.contracts() if c.kind is ContractKind.TRUCE]


def second(raw):
    raw["institutions"]["other"] = {**raw["institutions"]["crew"], "name": "The Other Gang"}


def move(sim, crew, standing, coin):
    """Have a crew break up or come back, by hand, so these runs don't replay."""
    inst = sim.world.institutions[crew]
    there, back = ("town", inst.account) if coin > 0 else (inst.account, "town")
    coin = abs(coin) if coin else sim.world.ledger.balance(inst.account, Asset.COIN)
    sim.world.ledger.transfer(there, back, Asset.COIN, coin, tick=sim.day, reason="test")
    inst.standing = standing


def test_no_truce_is_asked_for_while_two_crews_rob_the_road():
    sim = road(change=second)
    sim.step(20)
    assert not [c for c in sim.contracts() if c.kind is ContractKind.TRUCE]


def test_days_on_which_another_crew_robs_the_road_are_not_paid():
    sim = road(change=second)
    move(sim, "other", Standing.CLOSED, 0)
    c, talks = first_job(sim)
    sim.accept(c.id)
    sim.propose_toll(c.id, talks.least)
    sim.step(2)
    move(sim, "other", Standing.OPEN, 150)
    # The estimate shares the road and the guards between them, so the truce itself goes on.
    while c.live:
        sim.step()
        assert talks.crew not in sim.world.stats[-1].transport.held_up
    assert c.outcome["held"] == 14
    robbed = sum(bool(s.transport.held_up) for s in sim.world.stats[-14:])
    assert robbed > 8
    assert c.outcome["saved"] == (talks.most - talks.least) * (14 - robbed)


def test_no_deal_with_a_crew_that_has_broken_up():
    sim = road()
    c, talks = first_job(sim)
    sim.accept(c.id)
    move(sim, "crew", Standing.CLOSED, 0)
    with pytest.raises(ActionError, match="broken up"):
        sim.propose_toll(c.id, talks.least)
    sim.step(5)
    assert str(c.status) == "cancelled" and not sim.world.talks


def test_a_broker_who_joins_the_crew_is_not_paid():
    sim = road()
    c, talks = first_job(sim)
    sim.accept(c.id)
    sim.propose_toll(c.id, (talks.least + talks.most) // 2)
    sim.take_post("crew")
    assert not [q for q in sim.agenda() if q["kind"] == "raid"]  # there is nothing to rob
    sim.step()
    sim.leave_post()
    sim.step(13)
    assert c.outcome["held"] == 14 and c.outcome["saved"] > 0 and c.outcome["paid"] == 0
    assert not sim.player()["reputation"]["merchants"]


def test_an_agreed_truce_leaves_room_for_another_job():
    sim = road(players=True, change=lambda raw: raw["quests"].update(guard={}))
    ada = sim.join("ada")
    c, talks = first_job(sim)
    guard = next(k for k in sim.contracts("open") if k.kind is ContractKind.GUARD)
    sim.step()
    ada.accept(c.id)
    with pytest.raises(ActionError):
        ada.accept(guard.id)
    ada.propose_toll(c.id, talks.least)
    ada.accept(guard.id)
    assert ada.player()["may_hold"] == 1 and len(ada.player()["accepted"]) == 2


def test_the_table_is_checked_and_survives_a_save():
    raw = load_raw(SCENARIOS / "uneasy_truce.toml")
    assert parse_scenario(to_dict(parse_scenario(raw))) == parse_scenario(raw)
    for bad in ({"sure": 0}, {"share": 1.5}, {"days": 0}, {"rounds": 11}, {"coin": 5}, {"x": 1}):
        with pytest.raises(ConfigError, match=next(iter(bad))):
            road(**bad)
    plain = Simulation.from_scenario("pirate_road")
    plain.step(10)
    assert "talks" not in plain.world.state_dict()
    sim = road()
    agreed(sim)
    sim.step(3)
    again = from_save(json.loads(json.dumps(to_save(sim.world))))
    assert again.state_hash() == sim.world.state_hash() and again.talks == sim.world.talks

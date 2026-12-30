# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""The event list a game follows (questless.events)."""

import json
import re
from pathlib import Path

import pytest

from questless import Simulation
from questless.audit import NotReplayable
from questless.player import ActionError


def play(sim: Simulation) -> None:
    """Take a contract, order, buy, sell, deliver, give one back, and cause a shock."""
    cid = sim.run_until_contract()
    c = sim.contract(cid)
    sim.accept(cid)
    sim.abandon(cid)
    sim.accept(cid)
    sim.step(sim.caravan(str(c.good), c.qty + 5) - sim.day)
    sim.deliver(cid)
    sim.buy("food", 3)
    sim.sell(str(c.good), 2)
    sim.shock("site_output", 0.5, 4, "Flood", site="farms")
    sim.step(20)


@pytest.fixture(scope="module")
def played() -> Simulation:
    sim = Simulation.from_scenario("iron_shortage")
    sim.events()  # follow it from the start
    play(sim)
    return sim


def test_events_are_numbered_without_gaps_and_in_day_order(played):
    events = played.events()
    assert [e["seq"] for e in events] == list(range(1, len(events) + 1))
    days = [e["day"] for e in events]
    assert days == sorted(days)
    assert played.event_count() == len(events)
    assert played.events(since=len(events) - 2) == events[-2:]
    assert played.events(since=10**9) == []


def test_every_event_has_the_documented_shape(played):
    for e in json.loads(json.dumps(played.events())):
        assert list(e) == ["seq", "day", "type", "subject", "text", "data"]
        assert e["text"] and not e["text"].startswith("Day 1:")
    kinds = {e["type"] for e in played.events()}
    assert kinds >= {
        "day.ended",
        "shock.started",
        "shock.ended",
        "contract.posted",
        "contract.accepted",
        "contract.abandoned",
        "contract.delivered",
        "caravan.ordered",
        "caravan.arrived",
        "player.bought",
        "player.sold",
    }


def test_the_guide_lists_every_event_and_its_data(played):
    """The format is a promise to other people's games, so the page and the code must agree."""
    guide = (Path(__file__).resolve().parents[2] / "docs" / "GAME_API.md").read_text()
    documented = {}
    for row in re.findall(r"^\| (`[a-z]+\.[a-z`., ]+) \| [^|]* \| ([^|]*) \|$", guide, re.M):
        for type_ in re.findall(r"`([a-z.]+)`", row[0]):
            documented[type_] = set(re.findall(r"`([a-z]+)`", row[1]))
    terms = documented["contract.posted"]
    documented["contract.delivered"] |= terms
    for e in played.events():
        assert set(e["data"]) == documented[e["type"]], e["type"]


def test_events_agree_with_the_ledger(played):
    """What the events say the player paid and earned is what the ledger says."""
    sign = {
        "contract.delivered": ("paid", 1),
        "player.sold": ("coin", 1),
        "player.bought": ("coin", -1),
        "caravan.ordered": ("coin", -1),
    }
    total = sum(
        sign[e["type"]][1] * e["data"][sign[e["type"]][0]]
        for e in played.events()
        if e["type"] in sign
    )
    assert played.player()["coin"] == played.config.player_wallet + total


def test_a_loaded_world_has_the_same_events(played, tmp_path):
    loaded = Simulation.load(played.save(tmp_path / "s.json"))
    assert loaded.events() == played.events()
    loaded.step(5)
    played_on = Simulation.load(tmp_path / "s.json")
    played_on.step(5)
    assert loaded.events() == played_on.events()  # followed live, or read back later


def test_following_events_changes_nothing():
    followed, plain = (Simulation.from_scenario("iron_shortage") for _ in range(2))
    followed.events()
    play(followed)
    play(plain)
    followed.events()
    assert followed.world.state_hash() == plain.world.state_hash()


def test_a_shock_is_not_mentioned_before_it_starts():
    sim = Simulation.from_scenario("iron_shortage")
    sim.step(14)
    assert "Mine collapse" not in json.dumps(sim.events())
    sim.step(1)
    news = sim.events()[-1]
    assert (news["type"], news["day"], news["subject"]) == ("shock.started", 15, "mine")
    assert "duration" not in json.dumps(news) and "45" not in json.dumps(news)


def test_institution_news_becomes_events():
    sim = Simulation.from_scenario("bank_run")
    sim.step(135)
    kinds = [e["type"] for e in sim.events()]
    assert "institution.opened" in kinds and "institution.failed" in kinds


def test_changing_the_returned_events_does_not_change_the_log():
    sim = Simulation.from_scenario("baseline")
    sim.step()
    sim.events()[0]["data"].clear()
    assert sim.events()[0]["data"]


def test_a_world_moved_behind_its_back_is_replayed_or_refused():
    sim = Simulation.from_scenario("iron_shortage")
    sim.events()
    sim.world.step(20)  # not through Simulation, so the log missed it
    assert [e["day"] for e in sim.events() if e["type"] == "day.ended"] == list(range(20))
    sim.world.guilds["miners"].reputation["player"] = 50  # not replayable at all
    sim.world.step()
    with pytest.raises(NotReplayable):
        sim.events()


def test_a_hauling_job_reports_what_was_really_hauled_and_paid():
    """Some of the stranded goods can move before the player arrives, and the pay shrinks."""
    sim = Simulation.from_scenario("bandits")
    sim.events()
    partial = 0
    for _ in range(sim.config.days):
        for c in sim.contracts("open"):
            if c.kind == "transport" and sim.day - c.created_tick >= 3:
                before = sim.player()["coin"]
                try:
                    sim.accept(c.id)
                    sim.deliver(c.id)
                except ActionError:
                    continue
                data = sim.events()[-1]["data"]
                assert data["paid"] == sim.player()["coin"] - before
                assert data["delivered"] == c.outcome["hauled"]
                partial += data["delivered"] < data["qty"]
        sim.step()
    assert partial

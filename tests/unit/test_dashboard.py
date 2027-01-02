# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""The dashboard tells the player only what the API does. Needs the demo extra; skipped without."""

from pathlib import Path

import pytest

pytest.importorskip("streamlit")

from streamlit.testing.v1 import AppTest  # noqa: E402

from questless.api import Simulation  # noqa: E402
from tests.conftest import SCENARIOS  # noqa: E402

APP = Path(__file__).resolve().parents[2] / "app" / "streamlit_app.py"


def _shock_log(day: int) -> list[tuple[int, str]]:
    sim = Simulation.from_scenario(SCENARIOS / "iron_shortage.toml")
    sim.step(day)
    app = AppTest.from_file(str(APP), default_timeout=60).run()
    app.session_state["sim"] = sim
    app.session_state["selected"] = None
    app.run()
    assert not app.exception
    log = next(d.value for d in app.dataframe if "Event" in d.value.columns)
    rows = log[log["Event"] == "Shock"]
    return sorted(zip(rows["Day"], rows["Detail"], strict=True))


def test_event_log_never_reveals_a_shock_or_its_end_in_advance():
    """The mine collapses on day 15 and reopens on day 45. The API hides both until they happen
    (#93); the log used to show them from day 0."""
    assert _shock_log(5) == []
    assert _shock_log(20) == [(15, "Mine collapse began")]
    assert _shock_log(50) == [(15, "Mine collapse began"), (45, "Mine collapse ended")]


def test_causes_are_tested_on_request_and_kept_as_days_pass():
    sim = Simulation.from_scenario(SCENARIOS / "iron_shortage.toml")
    cid = sim.run_until_contract()
    app = AppTest.from_file(str(APP), default_timeout=60).run()
    app.session_state["sim"] = sim
    app.session_state["selected"] = cid
    app.run()
    assert not any("Mine collapse: needed." in m.value for m in app.markdown)
    app.button(key=f"causes-{cid}").click().run()
    assert not any(b.key == f"causes-{cid}" for b in app.button)
    sim.step(3)
    app.run()
    assert not app.exception
    assert any("Mine collapse: needed." in m.value for m in app.markdown)


def test_a_bank_in_trouble_can_be_answered_from_the_board():
    sim = Simulation.from_scenario(SCENARIOS / "bank_run.toml")
    while not sim.appeals("open"):
        sim.step()
    appeal = sim.appeals("open")[0]
    app = AppTest.from_file(str(APP), default_timeout=60).run()
    app.session_state["sim"] = sim
    app.session_state["selected"] = None
    app.run()
    assert not app.exception
    assert any("Save Riverside Savings Bank" in m.value for m in app.markdown)
    box = next(n for n in app.number_input if n.label == "Coin to put in")
    box.set_value(5)  # typed and clicked in one go: the click must use the new amount
    app.button(key=f"rescue-{appeal.id}").click().run()
    assert not app.exception
    assert appeal.given == 5
    app.button(key="without-bank").click().run()
    assert any(t.value.startswith("Without your") for t in app.text)


def test_a_player_can_take_a_job_and_decide_from_the_dashboard():
    sim = Simulation.from_scenario(SCENARIOS / "bank_run.toml")
    sim.step(30)
    app = AppTest.from_file(str(APP), default_timeout=60).run()
    app.session_state["sim"] = sim
    app.run()
    app.button(key="take-bank").click().run()
    assert sim.institutions()["bank"]["player_has_post"]
    while not (waiting := [q for q in sim.agenda() if q["person"]]):
        sim.step()
    app.run()
    app.button(key=f"refuse-{waiting[0]['id']}").click().run()
    assert not app.exception
    assert any("Decided for today: Refuse" in c.value for c in app.caption)
    app.button(key="leave-bank").click().run()
    assert not sim.institutions()["bank"]["player_has_post"]


def test_a_player_can_judge_from_the_dashboard():
    sim = Simulation.from_scenario(SCENARIOS / "bank_run.toml")
    sim.take_post("court")
    while not (waiting := sim.agenda()):
        sim.step()
    app = AppTest.from_file(str(APP), default_timeout=60).run()
    app.session_state["sim"] = sim
    app.run()
    assert not app.exception
    next(n for n in app.number_input if n.label == "Days for the rest").set_value(3)
    case = waiting[0]["id"]
    app.button(key=f"rule-{case}").click().run()
    assert not app.exception
    assert sim.world.institutions["court"].desk.decisions[case].days == 3


def test_a_player_can_choose_whom_to_insure_from_the_dashboard():
    sim = Simulation.from_scenario(SCENARIOS / "insured_town.toml")
    sim.take_post("mutual")
    while not (waiting := sim.agenda()):
        sim.step()
    app = AppTest.from_file(str(APP), default_timeout=60).run()
    app.session_state["sim"] = sim
    app.run()
    assert not app.exception
    assert any("wants cover" in t.value for t in app.text)
    assert any(m.label == "People covered" for m in app.metric)
    app.button(key=f"refuse-{waiting[0]['id']}").click().run()
    assert not app.exception


def test_a_player_can_edit_the_newspaper_from_the_dashboard():
    sim = Simulation.from_scenario(SCENARIOS / "gazette_town.toml")
    sim.take_post("gazette")
    while not (waiting := sim.agenda()):
        sim.step()
    app = AppTest.from_file(str(APP), default_timeout=60).run()
    app.session_state["sim"] = sim
    app.run()
    assert not app.exception
    assert any("Your reporters found" in t.value for t in app.text)
    app.button(key=f"hold-{waiting[0]['id']}").click().run()
    assert not app.exception


def test_a_player_can_join_the_pirates_from_the_dashboard():
    sim = Simulation.from_scenario(SCENARIOS / "pirate_road.toml")
    sim.step(2)
    sim.take_post("crew")
    app = AppTest.from_file(str(APP), default_timeout=60).run()
    app.session_state["sim"] = sim
    app.run()
    assert not app.exception
    assert any("waiting to come down the road" in t.value for t in app.text)
    assert any(m.label == "Carried off today" for m in app.metric)
    app.button(key="spare-raid:food").click().run()
    assert not app.exception


def _on_the_job(name: str, kind: str) -> tuple[AppTest, Simulation, str]:
    sim = Simulation.from_scenario(SCENARIOS / f"{name}.toml")
    while not (jobs := [c for c in sim.contracts("open") if c.kind == kind]):
        sim.step()
    sim.accept(jobs[0].id)
    app = AppTest.from_file(str(APP), default_timeout=60).run()
    app.session_state["sim"], app.session_state["selected"] = sim, jobs[0].id
    app.run()
    assert not app.exception
    return app, sim, jobs[0].id


def test_a_player_can_investigate_a_theft_from_the_dashboard():
    app, sim, cid = _on_the_job("hungry_thieves", "investigate")
    app.selectbox(key=f"lead-{cid}").select("hunger").run()
    next(b for b in app.button if b.label == "Look into it").click().run()
    assert not app.exception
    assert list(sim.contract(cid).progress["leads"]) == ["hunger"]
    app.selectbox(key=f"accuse-{cid}").select(sim.suspects(cid)[0]["id"]).run()
    next(b for b in app.button if b.label == "Accuse them").click().run()
    assert not app.exception and not sim.contract(cid).live


def test_a_player_can_lead_guards_from_the_dashboard():
    app, sim, cid = _on_the_job("guarded_road", "guard")
    sim.buy("food", 5)
    sim.buy("weapons", 2)
    app.number_input(key=f"hands-{cid}").set_value(2).run()
    next(b for b in app.button if b.label == "Send them out").click().run()
    assert not app.exception
    assert sim.contract(cid).progress["hands"] == 2


def test_a_player_can_broker_a_truce_from_the_dashboard():
    app, sim, cid = _on_the_job("uneasy_truce", "truce")
    for toll in (500, sim.world.talks[cid].least):
        app.number_input(key=f"toll-{cid}").set_value(toll).run()
        next(b for b in app.button if b.label == "Propose it to both sides").click().run()
        assert not app.exception
        sim.step()
        app.run()
    assert any("They agreed on" in m.value for m in app.markdown)


def test_the_map_does_not_show_how_people_are_where_they_steal():
    app, sim, _ = _on_the_job("hungry_thieves", "investigate")
    assert sim.world.stats[-1].hungry_npcs
    drawn = str([c.proto for c in app.get("plotly_chart")])
    assert "People (100)" in drawn
    assert "Hungry (" not in drawn and "customdata[2]" not in drawn

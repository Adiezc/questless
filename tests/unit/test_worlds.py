# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""A scenario defines its own goods, professions and sites; the engine knows none of them."""

import copy
import pickle
import re
import tomllib
from pathlib import Path

import pytest

import questless
from questless.api import Simulation
from questless.attribution import nudges
from questless.config import ConfigError, load_scenario, parse_scenario, to_dict
from questless.contracts.provenance import Evidence
from questless.export import export
from questless.player import ActionError
from questless.sim.entities import Role, Site
from questless.sim.ledger import Asset
from questless.sim.world import build_world
from tests.conftest import SCENARIOS

STATION = SCENARIOS / "station.toml"
REACTOR = SCENARIOS / "reactor_failure.toml"


@pytest.fixture
def raw() -> dict:
    with STATION.open("rb") as fh:
        return tomllib.load(fh)


@pytest.fixture(scope="module")
def failed() -> Simulation:
    sim = Simulation.from_scenario(REACTOR)
    sim.step(60)
    return sim


def test_the_station_shares_no_goods_professions_or_sites_with_the_fantasy_town(baseline):
    station = load_scenario(STATION)
    assert not set(station.goods) & set(baseline.goods)
    assert not set(station.professions) & set(baseline.professions)
    assert set(station.sites) & set(baseline.sites) == {Site.MARKET}


def test_engine_code_names_no_setting_specific_good_trade_or_place():
    """M33: only the constants' own definitions, and the defaults old files rely on, may."""
    names = re.compile(r"\bGOODS\b|Asset\.(?!COIN)[A-Z]|Profession\.[A-Z]|Site\.(?!MARKET)[A-Z]")
    allowed = {"sim/ledger.py", "sim/entities.py", "config.py"}
    root = Path(questless.__file__).parent
    found = [
        f"{path.relative_to(root)}: {line.strip()}"
        for path in root.rglob("*.py")
        if path.relative_to(root).as_posix() not in allowed
        for line in path.read_text(encoding="utf-8").splitlines()
        if names.search(line)
    ]
    assert not found


def test_ids_are_interned_through_copies_and_processes():
    plasma = Asset("plasma")
    assert Asset("plasma") is plasma
    assert copy.deepcopy(plasma) is plasma
    assert pickle.loads(pickle.dumps(plasma)) is plasma
    assert type(Site("plasma")) is Site  # the same word as a site is another id


def test_a_config_survives_the_round_trip_through_a_save(tmp_path, failed):
    cfg = failed.world.config
    assert parse_scenario(to_dict(cfg)) == cfg
    again = Simulation.load(failed.save(tmp_path / "s.json"))
    assert again.world.state_hash() == failed.world.state_hash()


def test_the_staple_is_what_people_consume_daily(raw):
    world = build_world(parse_scenario(raw))
    world.step(10)
    assert all(s.consumed["oxygen"] >= 90 for s in world.stats)  # 100 people, 1 a day


def test_roles_decide_who_is_paid_and_who_hauls(raw):
    world = build_world(parse_scenario(raw))
    officers = world.npcs_by_role(Role.GUARD)
    assert {n.profession for n in officers} == {"security_officer"}
    world.step()
    assert world.stats[0].wages_paid == len(officers) * world.config.town.guard_wage
    assert world.stats[0].transport.capacity > 0


def test_a_shock_where_goods_are_crafted_is_traced_and_verifies(failed):
    c = next(c for c in failed.contracts() if c.good == "oxygen")
    assert [e.subject for e in c.provenance.roots()][0] == "site:reactor_deck"
    assert failed.verify(c.id) == []


def test_quest_text_uses_the_worlds_own_words(failed):
    text = "\n".join(
        line
        for c in failed.contracts()
        for line in (c.reason, failed.summarise(c.id), *failed.explain(c.id))
    )
    assert "Station Security: " in text
    assert "The station will pay" in text
    assert "of officers are short" in text
    assert "Belt Miners Union escrowed" in text
    assert not re.search(r"[Tt]own|guards|food|hungry|_", text)


def test_going_without_the_staple_is_described_in_the_worlds_own_words(failed):
    lack = Evidence(20, "hunger", "profession:ice_miner", "share_hungry", 0.4, baseline=0.0)
    said = lack.render(failed.world.display_names())
    assert said == "Day 20: 40% of ice miners went without oxygen (normally 0%)."
    assert "went hungry" in lack.render()


def test_the_player_trades_the_worlds_own_goods():
    sim = Simulation.from_scenario(STATION)
    sim.caravan("ice", 5)
    sim.step(3)
    assert sim.player()["goods"] == {"ice": 5}
    with pytest.raises(ActionError, match="unknown good 'food'"):
        sim.buy("food", 1)
    with pytest.raises(ActionError, match="'mine' is not one of"):
        sim.shock("site_output", 0.5, 5, "Cave-in", site="mine")


def test_cause_nudges_stay_inside_the_world():
    station = load_scenario(STATION)
    kept = [n for n in nudges(station) if n is not None]
    assert len(kept) == 3
    assert {n.site for n in kept} <= set(station.sites) - {Site.MARKET}
    assert len({(n.site, n.factor) for n in kept}) == 3


def test_cause_nudges_skip_places_where_nobody_makes_anything(raw):
    """A nudge there changes nothing, so the repeats would agree and hide a doubtful verdict."""
    raw["sites"] = {"empty_dome": {}, **raw["sites"]}
    raw["professions"]["prospector"]["count"] = 0
    used = {n.site for n in nudges(parse_scenario(raw)) if n is not None}
    assert used == {"ice_field", "reactor_deck"}


def test_only_goods_gathered_away_from_the_market_need_haulers(raw):
    for p in raw["professions"].values():
        if p.get("output"):
            p["site"] = "market"
    raw["professions"]["pilot"].pop("role")  # technicians still craft on the reactor deck
    parse_scenario(raw)


def test_export_has_a_column_for_each_of_the_worlds_goods(tmp_path):
    export(STATION, tmp_path, seeds=[1], days=2)
    header = (tmp_path / "daily.csv").read_text(encoding="utf-8").splitlines()[0]
    assert "price_oxygen" in header and "price_food" not in header
    assert "`shield_cells`" in (tmp_path / "codebook.md").read_text(encoding="utf-8")


def test_layout_of_the_file_does_not_change_the_fantasy_town(baseline):
    """Order decides NPC ids and market order, so the original names keep their original order."""
    data = to_dict(baseline)
    for table in ("goods", "professions"):
        data[table] = dict(reversed(data[table].items()))
    assert build_world(parse_scenario(data)).state_hash() == build_world(baseline).state_hash()


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (lambda d: d["needs"].pop("staple"), "needs.staple: 'food' is not one of: oxygen"),
        (lambda d: d["professions"]["engineer"].update(equipment="prats"), "'prats' is not one of"),
        (lambda d: d["professions"]["engineer"].update(role="king"), "'king' is not one of"),
        (lambda d: d["professions"]["pilot"].pop("role"), 'needs role = "hauler"'),
        (lambda d: d["goods"].update({"dark:matter": {}}), "lowercase letters"),
        (lambda d: d["goods"].update(coin=d["goods"]["ore"]), "coin is the currency"),
        (lambda d: d["guilds"]["pilots"].update(professions=["merchant"]), "not one of"),
        (lambda d: d["professions"]["pilot"].update(site="far_side"), "'far_side' is not one of"),
        (lambda d: d["sites"].update({"Far Side": {}}), "lowercase letters"),
        (lambda d: d["sites"].update(market={}), "every world has a market"),
        (lambda d: d["outside"].update(food=1), "'food' is not one of"),
        (lambda d: d.update(labels={"twon": "x"}), "unknown keys"),
        (lambda d: d.update(labels={"town": " "}), "expected some text"),
        (lambda d: d.update(goods={}), "at least one entry"),
        (lambda d: d.update(mobility={"professions": ["pilot"]}), "only producing trades"),
        (lambda d: d.update(mobility={"professions": [["pilot"]]}), "expected a list of"),
    ],
)
def test_mistakes_in_a_new_world_fail_loudly(raw, mutate, message):
    mutate(raw)
    with pytest.raises(ConfigError, match=re.escape(message)):
        parse_scenario(raw)

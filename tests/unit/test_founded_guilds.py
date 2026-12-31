# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""Guilds players found: who joins, what the founder can and can't do, and where the coin goes."""

import pytest

from questless import Simulation
from questless.persistence import from_save, to_save
from questless.player import ActionError
from questless.sim import founded
from questless.sim.entities import DailyRecord
from questless.sim.guilds import LOAN
from questless.sim.ledger import Asset
from tests.conftest import SCENARIOS

MINE = {
    "name": "Free Guild",
    "professions": ["miner", "blacksmith"],
    "treasury": 400,
    "dues_rate": 0.01,
}


def town(days: int = 20, **changes) -> Simulation:
    sim = Simulation.from_scenario(SCENARIOS / "baseline.toml")
    sim.step(days)
    sim.found_guild("free", {**MINE, **changes})
    return sim


def coin(sim: Simulation, account: str) -> int:
    return sim.world.ledger.balance(account, Asset.COIN)


def someone(sim: Simulation, trade: str):
    return next(n for n in sim.world.npcs_in_order() if n.profession == trade)


def test_people_move_to_lower_dues_and_only_from_its_trades():
    sim = town()
    sim.step(60)
    guild = sim.world.guilds["free"]
    jobs = {str(sim.world.npcs[m].profession) for m in guild.members}
    assert len(guild.members) > 10 and jobs <= {"miner", "blacksmith"}
    for gid, g in sim.world.guilds.items():
        assert all(sim.world.npcs[m].guild_id == gid for m in g.members)
    assert from_save(to_save(sim.world)).state_hash() == sim.world.state_hash()


def test_whoever_struggled_wants_help_more_than_low_dues():
    sim = town(relief_days=0)
    miner, world = someone(sim, "miner"), sim.world
    world.ledger.transfer("town", "guild:miners", Asset.COIN, 500, tick=world.tick, reason="test")
    miner.history.clear()
    assert founded.preferred(world, miner).id == "free"
    miner.history.append(DailyRecord(0, unaffordable={Asset.FOOD: 1}))
    assert founded.can_help(world, world.guilds["miners"], miner)
    assert founded.preferred(world, miner).id == "miners"


def test_dearer_dues_drive_members_away():
    sim = town()
    sim.step(60)
    before = sim.guild("free")["members"]
    sim.run_guild("free", dues_rate=0.2)
    sim.step(60)
    assert sim.guild("free")["members"] < before / 2 and sim.guild("free")["left"]


def test_the_new_guild_buys_a_members_loan():
    sim = town()
    miner, world = someone(sim, "miner"), sim.world
    miner.carry[LOAN] = 50.0
    before = coin(sim, "guild:miners"), coin(sim, "guild:free")
    assert founded.take_over_debt(world, miner, world.guilds["free"])
    assert (coin(sim, "guild:miners"), coin(sim, "guild:free")) == (before[0] + 50, before[1] - 50)
    miner.carry[LOAN] = 10_000.0
    assert not founded.take_over_debt(world, miner, world.guilds["free"])


def test_a_founder_never_gets_back_more_than_they_put_in():
    sim = town(relief_days=0)
    sim.step(90)
    guild = sim.world.guilds["free"]
    left, dues, members = coin(sim, guild.account), guild.dues_paid, list(guild.members)
    assert left > 400 and dues and members
    before = coin(sim, "player")
    sim.close_guild("free")
    assert coin(sim, "player") - before == left * 400 // (400 + dues) <= 400
    assert coin(sim, guild.account) == 0 and not guild.members
    assert all(sim.world.npcs[m].guild_id in ("miners", "blacksmiths") for m in members)
    sim.step(30)
    assert not guild.members
    with pytest.raises(ActionError, match="you don't run"):
        sim.run_guild("free", dues_rate=0)


def test_coin_that_comes_back_after_closing_is_shared_too():
    sim = town(treasury=400)
    sim.close_guild("free")
    guild, world = sim.world.guilds["free"], sim.world
    before = coin(sim, "player")
    world.ledger.transfer("town", guild.account, Asset.COIN, 40, tick=world.tick, reason="test")
    founded.step(world)
    assert coin(sim, guild.account) == 0 and coin(sim, "player") == before + 40


@pytest.mark.parametrize(
    "changes, message",
    [
        ({"dues_rate": 0.5}, "at most 0.2"),
        ({"treasury": 5}, "at least 100"),
        ({"treasury": 10**6}, "costs"),
        ({"professions": ["guard"]}, "no guild takes"),
        ({"professions": []}, "at least one trade"),
        ({"reward_premium": 9}, "reward_premium"),
        ({"max_daily_relief_share": 2}, "max_daily_relief_share"),
        ({"name": ""}, "name"),
    ],
)
def test_a_guild_charter_is_checked(changes, message):
    sim = Simulation.from_scenario(SCENARIOS / "baseline.toml")
    with pytest.raises(ActionError, match=message):
        sim.found_guild("free", {**MINE, **changes})
    assert "free" not in sim.world.guilds


def test_only_your_own_open_guild_can_be_run():
    sim = town()
    with pytest.raises(ActionError, match="you don't run"):
        sim.run_guild("miners", dues_rate=0)
    with pytest.raises(ActionError, match="choose from"):
        sim.run_guild("free", reward_premium=9)
    with pytest.raises(ActionError, match="choose from"):
        sim.run_guild("free")
    with pytest.raises(ActionError, match="taken"):
        sim.found_guild("free", MINE)
    sim.run_guild("free", loan_limit=80)
    assert sim.guild("free")["terms"]["loan_limit"] == 80

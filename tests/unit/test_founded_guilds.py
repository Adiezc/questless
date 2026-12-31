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
    sim.run_guild("free", loan_limit=60)
    miner.carry[LOAN] = 50.0
    before = coin(sim, "guild:miners"), coin(sim, "guild:free")
    assert founded.take_over_debt(world, miner, world.guilds["free"])
    assert (coin(sim, "guild:miners"), coin(sim, "guild:free")) == (before[0] + 50, before[1] - 50)
    miner.carry[LOAN] = 61.0  # more than it lends
    assert not founded.take_over_debt(world, miner, world.guilds["free"])


def test_a_founder_cannot_hold_people_by_their_debts_or_sell_them():
    sim = town(professions=["miner", "blacksmith", "farmer"], dues_rate=0.0, relief_days=0)
    sim.run_guild("free", loan_limit=100_000, loan_repay_share=0)
    sim.step(45)
    guild, world = sim.world.guilds["free"], sim.world
    assert any(world.npcs[m].carry.get(LOAN) for m in guild.members)
    sim.run_guild("free", dues_rate=0.2, loan_limit=0)
    sim.step(45)
    assert not guild.members
    sold = [e for e in world.ledger.journal if e.reason.startswith("loan taken over")]
    assert not [e for e in sold if e.dst == guild.account]


@pytest.mark.parametrize("scenario", ["bandits", "mine_disaster"])
@pytest.mark.parametrize("accept", [True, False])
def test_closing_in_the_middle_of_a_quest_is_safe(scenario, accept):
    sim = Simulation.from_scenario(SCENARIOS / f"{scenario}.toml", seed=8)
    sim.step(5)
    everyone = ["miner", "blacksmith", "farmer", "merchant"]
    sim.found_guild("free", {**MINE, "professions": everyone})
    while not (live := [c for c in sim.world.contracts.live() if c.funder == "guild:free"]):
        sim.step()
    if accept:
        sim.accept(live[0].id)
    sim.close_guild("free")
    guild = sim.world.guilds["free"]
    assert guild.members and coin(sim, guild.account) == 0
    sim.step(60)
    assert not guild.members and coin(sim, guild.account) == 0
    late = [c for c in sim.contracts() if c.funder == guild.account and c.created_tick > sim.day]
    assert not late


def test_a_loan_only_guild_is_no_help_to_someone_who_only_needs_food():
    sim = town(relief_days=0, loan_limit=10_000)
    farmer, world = someone(sim, "farmer"), sim.world
    farmer.tool_condition = 1.0
    assert not founded.can_help(world, world.guilds["free"], farmer)
    sim.run_guild("free", relief_days=2, max_daily_relief_share=1)
    assert founded.can_help(world, world.guilds["free"], farmer)


def test_terms_are_part_of_the_state_and_of_the_news():
    one, two = town(), town()
    assert one.world.state_hash() == two.world.state_hash()
    one.run_guild("free", loan_limit=100)
    two.run_guild("free", loan_limit=5)
    assert one.world.state_hash() != two.world.state_hash()
    one.close_guild("free")
    news = [e["type"] for e in one.events() if e["type"].startswith("guild.")]
    assert news == ["guild.founded", "guild.changed", "guild.closed"]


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
        ({"name": "miners guild"}, "already a guild called"),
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
    with pytest.raises(ActionError, match="at most 365"):
        sim.run_guild("free", relief_days=400)
    with pytest.raises(ActionError, match="loan_limit"):
        sim.run_guild("free", loan_limit=10**5000)
    with pytest.raises(ActionError, match="taken"):
        sim.found_guild("free", MINE)
    sim.run_guild("free", loan_limit=80)
    assert sim.guild("free")["terms"]["loan_limit"] == 80

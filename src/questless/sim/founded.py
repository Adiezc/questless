# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""Guilds that players found and run.

They work exactly like the world's own guilds (sim/guilds.py): dues in, relief and loans out, and
quests for what members can't get. The founder chooses the dues and what members are offered, and
can change both. How a guild pays for quests is fixed (``QUEST_TERMS``).

**Who joins:** everyone in a trade with a player's guild thinks it over once every 30 days. Whoever
couldn't afford something in that time prefers a guild with the money to help them. After that,
everyone prefers the lowest dues, and stays put if nothing is better. So a guild that charges little
and offers little fills up with people who don't need help, and leaves the rest to somebody else.

**When it closes:** members go back to their trades' own guilds and their loans are forgiven. What
is left is split between the founder and the members in proportion to what each side paid in, so a
founder never gets back more than they put in.
"""

from __future__ import annotations

from dataclasses import astuple, replace
from typing import TYPE_CHECKING, Any

from questless.contracts.model import MOVES_GOODS
from questless.sim.alloc import split
from questless.sim.entities import NPC, TOWN, Guild, GuildPolicy, Profession
from questless.sim.guilds import (
    LOAN,
    enrol,
    home_guild,
    loan_target,
    take_over_debt,
    working_capital,
)
from questless.sim.ledger import Asset

if TYPE_CHECKING:
    from questless.sim.world import World

THINK_DAYS = 30  # how often people reconsider their guild
QUEST_TERMS: dict[str, Any] = {
    "emergency_threshold": 0.6,
    "max_contract_share": 0.4,
    "reward_premium": 1.3,
}


def found(world: World, gid: str, terms: dict[str, Any], founder: str) -> Guild:
    """``terms`` as ``charter.parse_guild`` returns them. Callers check it's allowed."""
    offers = {k: v for k, v in terms.items() if k in GuildPolicy.__dataclass_fields__}
    guild = Guild(
        id=gid,
        name=terms["name"],
        policy=GuildPolicy(**QUEST_TERMS, **offers, max_treasury=world.config.law.untaxed),
        dues_rate=terms["dues_rate"],
        founder=founder,
        professions=tuple(Profession(p) for p in terms["professions"]),
        put_in=terms["treasury"],
    )
    world.ledger.add_empty_account(guild.account)
    world.ledger.transfer(
        founder, guild.account, Asset.COIN, guild.put_in, tick=world.tick, reason="guild founded"
    )
    world.guilds[gid] = guild
    return guild


def trades(world: World, guild: Guild) -> tuple[Profession, ...]:
    return guild.professions or world.config.guilds[guild.id].professions


def step(world: World) -> None:
    """In the morning: some people think over their guild, and closed guilds let go of their last
    members and share out what has come back to them from quests nobody finished."""
    mine = [g for _, g in sorted(world.guilds.items()) if g.founder is not None]
    if not mine:
        return
    for guild in mine:
        if not guild.is_open:
            _let_go(world, guild)
            _share_out(world, guild)
    waiting = _waiting(world)
    for i, npc in enumerate(world.npcs_in_order()):
        if (world.tick + i) % THINK_DAYS or npc.id in waiting or npc.guild_id is None:
            continue
        best = preferred(world, npc)
        if best.id != npc.guild_id and take_over_debt(world, npc, best):
            enrol(world, npc, best)


def _waiting(world: World, own: bool = True) -> set[str]:
    """People a quest is being done for. Quests are pooled by guild, so they don't move until it's
    over: their new guild would ask for the same thing again. ``own=False`` leaves out quests that
    people asked for alone."""
    live = [
        c
        for c in world.contracts.live()
        if c.kind in MOVES_GOODS and (own or c.requester not in c.beneficiaries)
    ]
    return {b for c in live for b in c.beneficiaries}


def preferred(world: World, npc: NPC) -> Guild:
    """The guild ``npc`` would rather be in, of those that take its trade."""
    struggled = any(r.unaffordable for r in list(npc.history)[-THINK_DAYS:])
    options = [
        g
        for _, g in sorted(world.guilds.items())
        if g.is_open and npc.profession in trades(world, g)
    ]
    return min(
        options,
        key=lambda g: (
            struggled and not can_help(world, g, npc),
            g.dues_rate,
            g.id != npc.guild_id,
            g.id,
        ),
    )


def can_help(world: World, guild: Guild, npc: NPC) -> bool:
    """Whether the guild could get this person back to work today if they had no coin at all."""
    policy, treasury = guild.policy, world.ledger.balance(guild.account, Asset.COIN)
    relief = min(int(treasury * policy.max_daily_relief_share), treasury - policy.reserve)
    # A day of food for every guild alike, so a bigger promise never counts against one.
    if policy.relief_days and relief >= working_capital(world, npc.id, 1):
        return True
    if not working_capital(world, npc.id, 0):
        return False  # loans are only for what someone needs to work
    loan = loan_target(world, npc.id)
    return 0 < loan <= min(policy.loan_limit, treasury - policy.reserve // 2)


def close(world: World, guild: Guild) -> None:
    """It stops at once: no dues, help or new quests. Anyone a quest is being done for stays on its
    books until that is over."""
    guild.is_open = False
    guild.dues_rate = 0.0
    guild.policy = replace(guild.policy, relief_days=0, loan_limit=0)
    guild.heirs = list(guild.members)
    for member in guild.heirs:
        world.npcs[member].carry.pop(LOAN, None)
    _let_go(world, guild)
    _share_out(world, guild)


def _let_go(world: World, guild: Guild) -> None:
    # Someone's own quest goes with them: a guild never pools for a member who has one.
    waiting = _waiting(world, own=False)
    for member in [m for m in guild.members if m not in waiting]:
        npc = world.npcs[member]
        enrol(world, npc, home_guild(world, npc.profession))


def _share_out(world: World, guild: Guild) -> None:
    left = world.ledger.balance(guild.account, Asset.COIN)
    if not left:
        return
    assert guild.founder is not None
    founders = left * guild.put_in // (guild.put_in + guild.dues_paid)
    _pay(world, guild, guild.founder, founders)
    if guild.heirs:
        each = split(left - founders, [(m, 1) for m in guild.heirs], world.rng.stream("guilds"))
        for member, coin in sorted(each.items()):
            _pay(world, guild, member, coin)
    else:
        _pay(world, guild, TOWN, left - founders)


def _pay(world: World, guild: Guild, to: str, coin: int) -> None:
    if coin:
        world.ledger.transfer(
            guild.account, to, Asset.COIN, coin, tick=world.tick, reason="guild closed"
        )


def state(world: World) -> list[list[Any]]:
    """For the state hash. Empty in a world where nobody has founded a guild."""
    return [
        [
            *(g.id, g.name, g.founder, g.is_open, list(map(str, g.professions))),
            *(g.put_in, g.dues_paid, g.dues_rate, list(astuple(g.policy))),
            *(g.heirs, g.joined, g.left),
        ]
        for _, g in sorted(world.guilds.items())
        if g.founder is not None
    ]

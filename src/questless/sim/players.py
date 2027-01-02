# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""Several players in one world (docs/SHARED_WORLDS.md). Off unless a scenario has ``[players]``.

Each player has a ledger account, ``player:<id>``. Their starting coin comes out of a fund set
aside on day 0, so joining never makes coin.

Two rules keep one person, or a few friends, from taking every job in town and delivering none:

- **The right to hold several jobs at once is earned.** Everyone starts with one at a time and gets
  one more for each delivery, up to ``max_jobs``. Letting a job run out, or giving it back, takes
  one away. Somebody left with none waits ``second_chance_days`` to get one back.
- **Others go first.** On a job's first day on the board, only people who haven't taken a job in
  the last ``turn_days`` can have it. After that anyone can.

Where a world lets players give each other things (``may_give``), nobody can give anything
unless they hold at least their starting coin afterwards. So a second account can pass on what it
earned, never what it was handed for joining.

The engine knows ids and nothing else about anybody. The game has to make sure one person has one.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from questless.sim.entities import NEWCOMERS, PLAYER
from questless.sim.ledger import Asset

if TYPE_CHECKING:
    from questless.contracts.model import Contract
    from questless.sim.world import World


@dataclass
class Player:
    id: str
    joined: int
    last_seen: int  # the last day they did anything
    jobs: int = 1  # how many they may hold at once
    took: int | None = None  # the last day they took a job
    second_chance: int = 0  # with ``jobs`` at 0: the day they may take one again
    # In a town of a realm (docs/REALMS.md), where one person can hold jobs in several:
    away: bool = False  # in another town, or on the road
    elsewhere: int = 0  # jobs they hold in other towns, as this one last heard
    ran_out: int = 0  # jobs from here that ever ran out while they were away
    # For somebody who signs what they do (questless.signing): their public key, and what the next
    # thing they sign has to name.
    public: str | None = None
    chain: str = ""


def account(player_id: str) -> str:
    return f"{PLAYER}:{player_id}"


def id_of(account: str) -> str | None:
    """The player with this ledger account, or ``None`` for the only one in a solo world and for
    everything that isn't a player."""
    prefix, _, player_id = account.partition(":")
    return player_id if prefix == PLAYER and player_id else None


def join(world: World, player_id: str) -> None:
    """Callers check that there is room and that the id is free."""
    world.players[player_id] = Player(player_id, world.tick, world.tick)
    world.ledger.add_empty_account(account(player_id))
    world.ledger.transfer(
        NEWCOMERS,
        account(player_id),
        Asset.COIN,
        world.original.player_wallet,  # what the fund was filled for
        tick=world.tick,
        reason="starting coin",
    )


def jobs_held(world: World, account: str) -> int:
    """Jobs in this town that count towards how many they may hold. A truce that has been agreed
    needs nobody, so it doesn't keep anyone from other work."""
    live = (c for c in world.contracts.live() if c.accepted_by == account)
    return sum("agreed" not in c.progress for c in live)


def job_limit(world: World, holder: str) -> int | None:
    """How many jobs ``holder`` may have at once today. ``None``: no limit, as in a solo world."""
    player = world.players.get(id_of(holder) or "")
    if player is None:
        return None
    if player.jobs == 0 and world.tick >= player.second_chance:
        return 1
    return player.jobs


def must_wait(world: World, holder: str, contract: Contract) -> bool:
    """Whether this job is still kept for people who haven't had one lately."""
    player, rules = world.players.get(id_of(holder) or ""), world.config.players
    if player is None or rules is None or player.took is None:
        return False
    # Posted at the end of ``created_tick``, so the day after is its first on the board.
    new = world.tick <= contract.created_tick + 1
    return new and world.tick - player.took < rules.turn_days


def took(world: World, holder: str) -> None:
    player = world.players.get(id_of(holder) or "")
    if player is not None:
        player.took = world.tick


def delivered(world: World, holder: str) -> None:
    player = world.players.get(id_of(holder) or "")
    if player is not None:
        assert world.config.players is not None
        if player.away:  # their standing is in the town they are in, so this earns them only pay
            return
        limit = job_limit(world, holder)
        assert limit is not None
        player.jobs = min(max(limit, player.jobs) + 1, world.config.players.max_jobs)


def let_down(world: World, holder: str) -> None:
    """``holder`` took a job and it ran out in their hands, or they gave it back."""
    player = world.players.get(id_of(holder) or "")
    if player is not None:
        assert world.config.players is not None
        if player.away:  # the realm tells the town they are in, where their standing now lives
            player.ran_out += 1
            return
        player.jobs = max((job_limit(world, holder) or 0) - 1, 0)
        if player.jobs == 0:
            player.second_chance = world.tick + world.config.players.second_chance_days


def standing(player: Player) -> dict[str, Any]:
    """What a player's record says about taking jobs. It goes with them from town to town."""
    return {"jobs": player.jobs, "took": player.took, "second_chance": player.second_chance}


def arrive(world: World, player_id: str, standing: Mapping[str, Any]) -> None:
    """Somebody who joined in another town of the realm comes into this one. The first time, they
    get an account and no coin: their starting coin was handed out where they joined."""
    if player_id not in world.players:
        world.players[player_id] = Player(player_id, world.tick, world.tick)
        world.ledger.add_empty_account(account(player_id))
    player = world.players[player_id]
    player.away, player.last_seen = False, world.tick
    player.jobs, player.took = standing["jobs"], standing["took"]
    player.second_chance = standing["second_chance"]


def hear(world: World, player_id: str, ran_out: int, elsewhere: int) -> None:
    """News of a player's jobs in other towns: how many just ran out, and how many they hold."""
    for _ in range(ran_out):
        let_down(world, account(player_id))
    world.players[player_id].elsewhere = elsewhere


def spare(world: World, holder: str) -> int:
    """How much more coin than their starting coin ``holder`` has, so how much they may give away.
    Goods don't count. If they did, an account could keep some that nobody will buy in place of
    its starting coin, and pass the coin on. Below zero for somebody who has less than they
    started with."""
    return world.ledger.balance(holder, Asset.COIN) - world.original.player_wallet


def step(world: World) -> None:
    """Posts whose holder has been away too long go back to the deputy."""
    from questless.sim import posts  # it needs the contract engine, which needs this module

    rules = world.config.players
    if rules is None:
        return
    for _, inst in sorted(world.institutions.items()):
        player = world.players.get(id_of(inst.desk.holder) or "") if inst.desk else None
        if player is not None and world.tick - player.last_seen >= rules.idle_post_days:
            posts.leave(world, inst)


def state(world: World) -> dict[str, Any]:
    """For the state hash of a shared world: who is here, and who holds which job."""
    return {
        "here": [
            [p.id, p.joined, p.last_seen, p.jobs, p.took, p.second_chance]
            for p in world.players.values()
        ],
        **(
            {"apart": [[p.id, p.away, p.elsewhere, p.ran_out] for p in world.players.values()]}
            if world.config.traders is not None
            else {}
        ),
        **(
            {"sign": [[p.id, p.public, p.chain] for p in signing]}
            if (signing := [p for p in world.players.values() if p.public])
            else {}
        ),
        "took": {c.id: c.accepted_by for c in world.contracts.contracts.values() if c.accepted_by},
    }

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

Where a world lets players give each other things (``may_give``), nobody can give so much that less
than their starting coin is left. So a second account can pass on what it earned, never what it
was handed for joining.

The engine knows ids and nothing else about anybody. The game has to make sure one person has one.
"""

from __future__ import annotations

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
        limit = job_limit(world, holder)
        assert limit is not None
        player.jobs = min(max(limit, player.jobs) + 1, world.config.players.max_jobs)


def let_down(world: World, holder: str) -> None:
    """``holder`` took a job and it ran out in their hands, or they gave it back."""
    player = world.players.get(id_of(holder) or "")
    if player is not None:
        assert world.config.players is not None
        player.jobs = max((job_limit(world, holder) or 0) - 1, 0)
        if player.jobs == 0:
            player.second_chance = world.tick + world.config.players.second_chance_days


def spare(world: World, holder: str, gift: Asset | None = None, qty: int = 0) -> int:
    """How much more than their starting coin ``holder`` has, so how much they may give away.
    With ``gift``, what would be left of that after giving ``qty`` of it.
    Goods count at today's price or the usual one, whichever is lower: a shortage makes nobody
    richer until they sell. Below zero for somebody who has lost some of it."""
    held = world.ledger.balance(holder, Asset.COIN) - (qty if gift == Asset.COIN else 0)
    for good, config in world.config.goods.items():
        price = min(world.unit_price(good), config.base_price)
        kept = world.ledger.balance(holder, good) - (qty if gift == good else 0)
        held += int(kept * price)
    return held - world.original.player_wallet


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
        "took": {c.id: c.accepted_by for c in world.contracts.contracts.values() if c.accepted_by},
    }

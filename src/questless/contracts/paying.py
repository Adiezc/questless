# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""Who pays for a job beyond bringing or hauling goods, and paying it out: shared by its kinds."""

from __future__ import annotations

from typing import TYPE_CHECKING

from questless.contracts.model import Contract
from questless.contracts.provenance import Evidence
from questless.sim.entities import ESCROW, TOWN, Guild
from questless.sim.ledger import Asset

if TYPE_CHECKING:
    from questless.sim.world import World


def payer(world: World, guild: Guild | None, cost: float) -> tuple[str, int]:
    """Whose coin it is, and the most they'd spend on one job: the guild, or else the town unless it
    is short of its own reserve. The first who can pay ``cost``, or else whoever can pay most."""
    options = []
    if guild is not None:
        held = world.ledger.balance(guild.account, Asset.COIN)
        options.append((guild.account, int(held * guild.policy.max_contract_share)))
    if not world.below_reserve():
        share = world.config.contracts.town_max_share
        options.append((TOWN, int(world.ledger.balance(TOWN, Asset.COIN) * share)))
    return next(
        (o for o in options if o[1] >= cost), max(options, key=lambda o: o[1], default=(TOWN, 0))
    )


def decision(world: World, funder: str, cap: int, reward: int) -> Evidence:
    """The record of somebody deciding to pay, made before the coin is locked away."""
    return Evidence(
        world.tick,
        "funding_decision",
        funder,
        "escrowed_coin",
        reward,
        threshold=cap,
        baseline=world.ledger.balance(funder, Asset.COIN),
    )


def pay_out(world: World, c: Contract, pay: int) -> None:
    """``pay`` goes to whoever did the job, and the rest back to whoever funded it."""
    holder, move = c.accepted_by or "", world.ledger.transfer
    move(ESCROW, holder, Asset.COIN, pay, tick=world.tick, reason=c.id)
    move(ESCROW, c.funder, Asset.COIN, c.reward - pay, tick=world.tick, reason=f"refund {c.id}")

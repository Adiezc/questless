# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""Appeals: an institution in trouble asks for help before it fails, and anyone who answers takes
a real risk.

An appeal is not a contract. A contract's reward is locked away before it's posted, and an
institution that is running out of coin has nothing to lock away. So the coin a rescuer puts in is
at risk: it's paid back, with ``rescue_premium`` on top, only out of money the institution doesn't
need, and only after ``rescue_days``. If the institution fails, customers come first and rescuers
get what is left.

Asking has a price too: from its first appeal until its books are sound again, a bank makes no new
loans, and until its rescuers are paid it keeps ``rescued_keep`` of savings in the vault. Without
that, a rescue mostly pays for the next round of bad ones.

Every appeal has a cause: it's posted only when the books show trouble or a treasury about to run
out, and it carries the same kind of re-measurable evidence as a quest.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, Any

from questless.contracts.provenance import Evidence
from questless.sim import institutions as kit
from questless.sim.institutions import Institution, Rescue

if TYPE_CHECKING:
    from questless.sim.world import World

# An appeal goes out when a shrinking treasury covers fewer days of wages than this. It asks for as
# many days' wages on top of what is needed, so the next appeal isn't tomorrow.
SOON = 10


class AppealStatus(StrEnum):
    OPEN = "open"
    ANSWERED = "answered"  # people put in enough
    WITHDRAWN = "withdrawn"  # it got back on its feet alone, or its founder closed it
    FAILED = "failed"  # help didn't come, or didn't come in full


@dataclass
class Appeal:
    id: str  # "bank-1": the institution's first
    institution: str
    posted: int  # tick
    asked: int  # on the day it was posted
    left: int  # still wanted; read from the books daily while open
    expected_failure: int  # tick, if nothing changes; updated daily while open
    why: tuple[Evidence, ...]
    given: int = 0
    status: AppealStatus = AppealStatus.OPEN
    closed: int | None = None


def step(world: World) -> None:
    """After today's books are closed and failures settled: pay rescuers, then update appeals."""
    for _, inst in sorted(world.institutions.items()):
        if inst.is_open:
            _repay(world, inst)
            if inst.careful and not world.stats[-1].institutions[inst.id].needed:
                inst.careful = False
                kit.tell(world, inst, "recovered")
        appeal = live_for(world, inst.id)
        if appeal is not None:
            _update(world, inst, appeal)
        elif inst.is_open and _in_need(world, inst):
            _post(world, inst)


def live_for(world: World, inst_id: str) -> Appeal | None:
    return next(
        (
            a
            for a in world.appeals.values()
            if a.institution == inst_id and a.status is AppealStatus.OPEN
        ),
        None,
    )


def rescue(world: World, appeal: Appeal, giver: str, coin: int) -> None:
    """Put ``coin`` into the institution. Callers check it isn't more than was asked for."""
    inst = world.institutions[appeal.institution]
    law = world.config.law
    kit.add_money(world, inst, giver, coin, "rescue")
    bonus = int(coin * law.rescue_premium)
    inst.rescues.append(Rescue(giver, coin, coin, bonus, world.tick + law.rescue_days))
    appeal.given += coin
    appeal.left -= coin
    kit.tell(world, inst, "rescue", founder=giver, coin=coin, left=appeal.left)
    if not appeal.left:
        inst.trouble_days = 0  # it has what it asked for, so it gets a fresh start
        _close(world, appeal, AppealStatus.ANSWERED)


def _in_need(world: World, inst: Institution) -> bool:
    books = world.stats[-1].institutions[inst.id]
    if not books.needed or inst.charter.raids:  # nobody is asked to rescue pirates
        return False
    if inst.trouble_days:
        return True
    earlier = world.stats[-SOON - 1].institutions.get(inst.id) if len(world.stats) > SOON else None
    shrinking = earlier is not None and books.own_money < earlier.own_money
    a_day = inst.wage_bill + kit.claims_a_day(world, inst)
    return shrinking and books.own_money < SOON * a_day


def _post(world: World, inst: Institution) -> None:
    inst.appeals += 1
    inst.careful = True
    asked = _wanted(world, inst)
    appeal = Appeal(
        id=f"{inst.id}-{inst.appeals}",
        institution=inst.id,
        posted=world.tick,
        asked=asked,
        left=asked,
        expected_failure=_expected_failure(world, inst),
        why=kit.reasons(world, inst, "appeal", "needed"),
    )
    world.appeals[appeal.id] = appeal
    kit.tell(world, inst, "appeal", coin=appeal.asked, by=appeal.expected_failure)


def _wanted(world: World, inst: Institution) -> int:
    return world.stats[-1].institutions[inst.id].needed + SOON * inst.wage_bill


def _expected_failure(world: World, inst: Institution) -> int:
    """When it fails if nothing changes: once its own money is spent on wages and its grace is up,
    or sooner if it's already missing payments."""
    grace = inst.charter.if_it_fails.grace_days
    if inst.trouble_days:
        return world.tick + max(grace - inst.trouble_days, 1)
    a_day = max(math.ceil(inst.wage_bill + kit.claims_a_day(world, inst)), 1)
    left = max(kit.own_money(world, inst), 0) // a_day
    return world.tick + left + grace


def _update(world: World, inst: Institution, appeal: Appeal) -> None:
    if not inst.is_open:
        failed = bool(inst.why)
        _close(world, appeal, AppealStatus.FAILED if failed else AppealStatus.WITHDRAWN)
    elif not inst.careful:
        _close(world, appeal, AppealStatus.ANSWERED if appeal.given else AppealStatus.WITHDRAWN)
    else:
        appeal.left = _wanted(world, inst)
        appeal.expected_failure = _expected_failure(world, inst)


def withdraw(world: World, appeal: Appeal) -> None:
    _close(world, appeal, AppealStatus.WITHDRAWN)


def _close(world: World, appeal: Appeal, status: AppealStatus) -> None:
    appeal.status, appeal.closed = status, world.tick


def _repay(world: World, inst: Institution) -> None:
    """Oldest rescue first, only from coin savers aren't owed, and always leaving a month of wages
    after grants, and ten days of them even if the grant covers it all."""
    if inst.trouble_days:
        return
    for r in list(inst.rescues):
        if world.tick < r.ready:
            break
        reserve = inst.doubtful + max(kit.month_of_wages(world, inst), SOON * inst.wage_bill)
        soon = math.ceil(kit.CLAIM_DAYS * kit.claims_a_day(world, inst))
        reserve += max(soon, kit.feared_claims(world, inst))
        spare = min(kit.own_money(world, inst) - reserve, kit.free_cash(world, inst))
        spare -= kit.not_for(inst, r.giver)
        coin = min(spare, r.principal + r.bonus)
        if coin <= 0:
            if kit.not_for(inst, r.giver):
                continue  # only the founder waits for that
            break
        kit.pay(world, inst.account, r.giver, coin, "rescue repaid")
        principal = min(coin, r.principal)
        r.principal -= principal
        r.bonus -= coin - principal
        if not r.principal and not r.bonus:
            inst.rescues.remove(r)
            total = r.given + int(r.given * world.config.law.rescue_premium)
            kit.tell(world, inst, "repaid", founder=r.giver, coin=total, bonus=total - r.given)


def state(world: World) -> list[list[Any]]:
    return [
        [a.id, a.posted, a.asked, a.left, a.given, a.expected_failure, str(a.status), a.closed]
        for a in world.appeals.values()
    ]

# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""Guard quests: walk with the wagons and keep a pirate crew off one good.

One is posted when raiders hold up a real part of what is made of a good (the threshold that makes
raids a cause of a shortage), whether or not its owners can buy it back. It asks for a number of
units kept safe, about as many as would be held up in ``GuardTerms.days`` days.

Whoever takes it decides each day how many armed hands to lead. Every hand eats a day's food and
carries the weapon the town's guards use, out of the player's own goods, and weapons wear out as the
guards' do. Hands who can't be fed or armed stay at home. Each keeps up to ``hold`` units a day
safe from what the crew would have got away with, after the town's guards have done their part.

The pay is for units kept safe and nothing else, so a quiet road pays nothing. The job ends when
enough are safe, when the player hands it in, when its time is up, or when nobody robs that good any
more. Those who rob the road can't be paid to guard it.
"""

from __future__ import annotations

import math
from collections import Counter
from typing import TYPE_CHECKING

from questless.contracts.causes import RECENT_DAYS, ROBBED, raid_chain
from questless.contracts.model import Contract, ContractKind, Offer, Status
from questless.contracts.provenance import Evidence, measure
from questless.sim import players
from questless.sim.alloc import allocate
from questless.sim.entities import ESCROW, TOWN, Role, guild_account
from questless.sim.ledger import Asset

if TYPE_CHECKING:
    from questless.quests import GuardTerms
    from questless.sim.transport import TransportReport
    from questless.sim.world import World


# --- posting --------------------------------------------------------------------------------------


def offers(world: World) -> list[Offer]:
    terms = _terms(world)
    if terms is None or world.tick + 1 < RECENT_DAYS:
        return []
    found = [_offer(world, good, terms) for good in world.goods if _held_up_often(world, good)]
    return [o for o in found if o is not None]


def _terms(world: World) -> GuardTerms | None:
    quests = world.config.quests
    return quests.guard if quests else None


def _held_up_often(world: World, good: Asset) -> bool:
    lost = measure(world, ("held_up", str(good), RECENT_DAYS), world.tick)
    made = measure(world, ("produced", str(good), RECENT_DAYS), world.tick)
    return lost > 0 and lost >= ROBBED * made


def _offer(world: World, good: Asset, terms: GuardTerms) -> Offer | None:
    """``None`` when nobody sends the good by road any more. An offer nobody can pay for has a
    reward of 0, and the board counts it."""
    owners = [
        n
        for n in world.npcs_in_order()
        if n.site_account != n.account and good in world.config.professions[n.profession].output
    ]
    if not owners:
        return None
    a_day = measure(world, ("held_up", str(good), RECENT_DAYS), world.tick)
    wanted = max(round(a_day * terms.days), 1)
    each = world.unit_price(good) * terms.pay

    guild_ids = {n.guild_id for n in owners}
    guild = world.guilds.get(guild_ids.pop() or "") if len(guild_ids) == 1 else None
    if guild is not None and not guild.is_open:
        guild = None
    payers = []
    if guild is not None:
        held = world.ledger.balance(guild.account, Asset.COIN)
        payers.append((guild.account, int(held * guild.policy.max_contract_share)))
    if not world.below_reserve():
        share = world.config.contracts.town_max_share
        payers.append((TOWN, int(world.ledger.balance(TOWN, Asset.COIN) * share)))
    # The first who can pay for everything, or else whoever can pay for most.
    funder, cap = next(
        (p for p in payers if p[1] >= wanted * each),
        max(payers, key=lambda p: p[1], default=(TOWN, 0)),
    )
    qty = min(wanted, int(cap // each))
    reward = min(round(qty * each), cap)
    requester = guild_account(guild.id) if guild is not None else TOWN
    crews = _busy_crews(world)
    since = _since(world, good)
    chain = []
    if qty > 0:
        paid = Evidence(
            world.tick,
            "funding_decision",
            funder,
            "escrowed_coin",
            reward,
            threshold=cap,
            baseline=world.ledger.balance(funder, Asset.COIN),
        )
        chain = raid_chain(world, good, since, crews, paid)
    return Offer(
        kind=ContractKind.GUARD,
        requester=requester,
        funder=funder,
        good=good,
        qty=qty,
        beneficiaries=allocate(qty, [(n.id, qty) for n in owners]),
        reward=reward,
        rep_reward=10 if guild is not None else 5,
        chain=chain,
        reason=_reason(world, good, a_day, qty, crews),
    )


def _busy_crews(world: World) -> list[str]:
    books = [s.institutions for s in world.stats[-RECENT_DAYS:]]
    crews = [i for i, inst in sorted(world.institutions.items()) if inst.charter.raids]
    return [i for i in crews if any(i in b and b[i].income for b in books)]


def _since(world: World, good: Asset) -> int:
    """The first day of the robberies, allowing for a day without."""
    first = calm = 0
    for s in reversed(world.stats):
        if s.transport and _taken_from(s.transport, good):
            first, calm = s.tick, 0
        elif calm:
            break
        else:
            calm = 1
    return first


def _taken_from(trip: TransportReport, good: Asset) -> int:
    return trip.robbed.get(good, 0) + trip.ransomed.get(good, 0)


def _reason(world: World, good: Asset, a_day: float, qty: int, crews: list[str]) -> str:
    what = str(good).replace("_", " ")
    names = [world.institutions[c].charter.name for c in crews]
    who = " and ".join(names) if len(names) < 3 else f"{len(names)} crews"
    verb = "is" if len(names) == 1 else "are"
    return (
        f"{who} {verb} holding up about {max(round(a_day), 1)} {what} a day on the way to "
        f"market; guard it until {qty} {'has' if qty == 1 else 'have'} come through safely."
    )


# --- a day on the road ----------------------------------------------------------------------------


def takes_part_in_raids(world: World, account: str) -> bool:
    return any(
        inst.charter.raids
        and inst.is_open
        and (inst.founder == account or (inst.desk is not None and inst.desk.holder == account))
        for inst in world.institutions.values()
    )


def gear(world: World) -> tuple[Asset | None, float]:
    """What the town's guards carry, and how much of one is worn out in a day."""
    for pc in world.config.professions.values():
        if pc.role is Role.GUARD and pc.equipment is not None:
            return pc.equipment, pc.wear
    return None, 0.0


def able(world: World, contract: Contract, hands: int) -> int:
    """How many of ``hands`` the player can feed and arm today."""
    holder = contract.accepted_by or ""
    weapon, wear = gear(world)
    needs, p = world.config.needs, contract.progress
    in_use = p.get("used", 0) > p.get("hand_days", 0) * wear + 1e-9
    for n in range(hands, 0, -1):
        takes = Counter({needs.staple: n * needs.food_per_day})
        if weapon is not None:
            takes[weapon] += n - in_use
        if all(world.ledger.balance(holder, good) >= qty for good, qty in takes.items()):
            return n
    return 0


def set_out(world: World, consumed: Counter[Asset]) -> None:
    """In the morning: feed and arm the hands each player leads today."""
    weapon, wear = gear(world)
    staple, a_day = world.config.needs.staple, world.config.needs.food_per_day
    for c in _taken(world):
        p, holder = c.progress, c.accepted_by or ""
        out = 0
        if p.get("hands") and not takes_part_in_raids(world, holder):
            out = able(world, c, p["hands"])
        p["out"] = out
        if not out:
            continue
        p["days"] = p.get("days", 0) + 1
        p["hand_days"] = p.get("hand_days", 0) + out
        eaten = out * a_day
        world.ledger.consume(holder, staple, eaten, tick=world.tick, reason="guards eat")
        consumed[staple] += eaten
        worn = math.ceil(p["hand_days"] * wear - 1e-9) - p.get("used", 0) if weapon else 0
        if weapon and worn:
            world.ledger.consume(holder, weapon, worn, tick=world.tick, reason="guards' weapons")
            consumed[weapon] += worn
            p["used"] = p.get("used", 0) + worn


def _taken(world: World) -> list[Contract]:
    live = (c for c in world.contracts.live() if c.kind is ContractKind.GUARD)
    return sorted((c for c in live if c.status is Status.ACCEPTED), key=lambda c: c.id)


class Escort:
    """Everyone leading hands today, while the crews come one after another."""

    def __init__(self, world: World) -> None:
        self.world = world
        self.kept: Counter[Asset] = Counter()
        terms = _terms(world)
        self.room = (
            {c.id: c.progress["out"] * terms.hold for c in _taken(world) if c.progress.get("out")}
            if terms
            else {}
        )

    def hold(self, good_of: dict[str, Asset], taken: dict[str, int]) -> dict[str, int]:
        """Of what a crew is about to take, by owner and good, the units it doesn't get."""
        out: Counter[str] = Counter()
        for contract_id, room in self.room.items():
            c = self.world.contracts.contracts[contract_id]
            marks = [(k, qty - out[k]) for k, qty in sorted(taken.items()) if good_of[k] is c.good]
            safe = min(room, sum(qty for _, qty in marks))
            if not safe:
                continue
            out.update(allocate(safe, marks, self.world.rng.stream("guarding")))
            self.room[contract_id] -= safe
            self.kept[c.good] += safe
            c.progress["kept"] = c.progress.get("kept", 0) + safe
        return {k: qty for k, qty in out.items() if qty}


# --- how it ends ----------------------------------------------------------------------------------


def evening(world: World, c: Contract) -> Status | None:
    """What today makes of a live job: how it ended, or ``None`` if it goes on. A finished one has
    been paid; the board gives the coin back for any other."""
    p, today = c.progress, world.stats[-1].transport
    if c.status is Status.ACCEPTED and today is not None:
        p["lost"] = p.get("lost", 0) + _taken_from(today, c.good)
    kept, over, calm = p.get("kept", 0), world.tick >= c.deadline_tick, _calm(world, c.good)
    if c.status is Status.ACCEPTED and kept and (kept >= c.qty or over or calm):
        finish(world, c)
        return Status.FULFILLED
    if calm:
        return Status.CANCELLED
    if over:  # somebody who stood guard while the crew went after other goods is not to blame
        waited = p.get("days") and not p.get("lost")
        return Status.CANCELLED if waited else Status.EXPIRED
    return None


def _calm(world: World, good: Asset) -> bool:
    days = world.stats[-world.config.contracts.resolve_days :]
    trips = [s.transport for s in days if s.transport]
    return not any(_taken_from(t, good) or t.kept.get(good, 0) for t in trips)


def finish(world: World, c: Contract) -> int:
    """Pay for what was kept safe, and give the rest back to whoever funded it. Returns the pay."""
    from questless.contracts.engine import adjust_reputation, outcome_snapshot

    holder, kept = c.accepted_by or "", min(c.progress.get("kept", 0), c.qty)
    if not kept:
        raise ValueError(f"you haven't kept any {c.good} safe yet")
    pay = c.reward * kept // c.qty
    world.ledger.transfer(ESCROW, holder, Asset.COIN, pay, tick=world.tick, reason=c.id)
    world.ledger.transfer(
        ESCROW, c.funder, Asset.COIN, c.reward - pay, tick=world.tick, reason=f"refund {c.id}"
    )
    c.status, c.closed_tick = Status.FULFILLED, world.tick
    c.progress["hands"] = c.progress["out"] = 0
    c.outcome = {
        "before": outcome_snapshot(world, c),
        "after": None,
        "kept": c.progress["kept"],
        "paid": pay,
    }
    adjust_reputation(world, c, c.rep_reward * kept // c.qty)
    # Keeping a token unit safe earns nobody the right to hold more jobs.
    if 2 * kept >= c.qty:
        players.delivered(world, holder)
    elif c.progress.get("lost", 0) > kept:
        players.let_down(world, holder)
    return pay


def cost(world: World, c: Contract) -> int:
    """Roughly what the food and weapons for the rest of the job cost at today's prices."""
    terms = _terms(world)
    assert terms is not None  # or there would be no such job
    left = max(c.qty - c.progress.get("kept", 0), 0)
    hand_days = math.ceil(left / terms.hold)
    weapon, wear = gear(world)
    needs = world.config.needs
    coin = hand_days * needs.food_per_day * world.unit_price(needs.staple)
    if weapon is not None:
        coin += math.ceil(hand_days * wear) * world.unit_price(weapon)
    return coin

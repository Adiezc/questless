# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""Truce quests: get a pirate crew and the people it robs to agree on a toll.

One is posted when a crew has robbed the road every day for a week and no other crew is about. The
crew has a least it would take: ``sure`` of what it has been making, since coin nobody has to fight
for is worth less trouble. The owners have a most they would pay: what the raids have been costing
them. Neither tells the go-between, who names a toll and hears two answers. Whoever has read the
crew's books knows roughly where both lie.

Once both agree, the crew leaves the road alone and the owners pay it the toll as they ship. The
truce lasts only while it is worth it to the crew. When the toll has been less than ``sure`` of what
a day's raid would have made for three days running, because goods got dearer, more came by or the
owners couldn't pay, the crew goes back to robbing. So a low toll saves the owners more a day, and a
higher one may last longer.

The go-between is paid when the truce ends: a share of what it saved the owners, and nothing for a
day it didn't hold or another crew robbed the road instead. Nobody who takes part in raids can have
the job or be paid for it, and nobody asks for a truce with a crew that a player founded.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from statistics import fmean
from typing import TYPE_CHECKING, Any

from questless.contracts import guarding
from questless.contracts.causes import raid_chain
from questless.contracts.model import Contract, ContractKind, Offer, Status
from questless.contracts.paying import decision, pay_out, payer
from questless.sim import institutions as kit
from questless.sim import players
from questless.sim.alloc import allocate, split
from questless.sim.entities import TOWN, guild_account
from questless.sim.ledger import Asset

if TYPE_CHECKING:
    from questless.quests import TruceTerms
    from questless.sim.institutions import Institution
    from questless.sim.world import World

WEEK = 7  # days of raids that both sides judge by
PATIENCE = 3  # days in a row on which robbing would have paid better before a crew breaks a truce


@dataclass(slots=True)
class Talks:
    """What lies behind one job. The first two are what each side keeps to itself."""

    least: int  # coin a day the crew would take
    most: int  # coin a day the raids cost the owners
    crew: str
    yields: float  # coin the crew made for each coin's worth of goods it held up
    spoke_on: int = -1  # the last day a toll was named
    toll: int | None = None  # once agreed
    until: int = 0  # the last day of the truce
    held: int = 0  # days so far
    spoilt: int = 0  # of those, days on which another crew robbed the road
    strikes: int = 0
    ended: str | None = None  # "over" or "broken"


# --- posting --------------------------------------------------------------------------------------


def offers(world: World) -> list[Offer]:
    terms = _terms(world)
    if terms is None or len(world.stats) < WEEK:
        return []
    crews = _on_the_road(world)
    # With two crews about, each would only take what the other left alone.
    if len(crews) != 1 or crews[0] not in guarding.town_crews(world) or world.talks:
        return []
    found = _offer(world, crews[0], terms)
    return [found] if found is not None else []


def _on_the_road(world: World) -> list[str]:
    return [i for i, inst in world.institutions.items() if inst.charter.raids and inst.is_open]


def _terms(world: World) -> TruceTerms | None:
    quests = world.config.quests
    return quests.truce if quests else None


def _offer(world: World, crew: str, terms: TruceTerms) -> Offer | None:
    talks = _limits(world, crew, terms)
    if talks is None:
        return None
    days = world.stats[-WEEK:]
    a_day = {g: fmean(guarding.held_up(s, g, [crew]) for s in days) for g in world.goods}
    good = max(world.goods, key=lambda g: a_day[g] * world.unit_price(g))
    owners = guarding.owners_of(world, good)
    if not owners:
        return None
    guild = guarding.only_guild(world, owners)
    funder, cap = payer(world, guild, terms.coin)
    reward = min(terms.coin, cap)
    paid = decision(world, funder, cap, reward)
    qty = max(round(a_day[good] * terms.days), 1)
    name = world.institutions[crew].charter.name
    return Offer(
        kind=ContractKind.TRUCE,
        requester=guild_account(guild.id) if guild is not None else TOWN,
        funder=funder,
        good=good,
        qty=qty,
        beneficiaries=allocate(qty, [(n.id, qty) for n in owners]),
        reward=reward,
        rep_reward=10 if guild is not None else 5,
        chain=raid_chain(world, good, guarding.since(world, good, [crew]), [crew], paid),
        reason=(
            f"{name} has robbed the road every day for a week. Find a toll that it and the owners "
            f"can both live with, and it will leave the road alone for up to {terms.days} days."
        ),
        progress={"offers": []},
        talks=talks,
    )


def _limits(world: World, crew: str, terms: TruceTerms) -> Talks | None:
    """What each side would settle for, from a week of records. ``None`` if there was a day without
    raids, or if no toll would suit both."""
    made = lost = value = 0.0
    for day in world.stats[-WEEK:]:
        books = day.institutions.get(crew)
        taken = day.transport.held_up.get(crew, {}) if day.transport else {}
        units = sum(taken.values())
        if books is None or not units:
            return None
        worth = sum(q * max(1, round(day.prices[g])) for g, q in taken.items())
        made += books.income
        value += worth
        lost += books.ransoms + books.loot * worth / units
    least, most = math.ceil(terms.sure * made / WEEK), math.floor(lost / WEEK)
    if not 1 <= least < most:
        return None
    return Talks(least, most, crew, made / value)


# --- talking --------------------------------------------------------------------------------------


def propose(world: World, c: Contract, toll: int) -> dict[str, bool]:
    """Name a toll, in coin a day. Returns what each side said. Raises ``ValueError``, before
    anything changes, if that can't be done."""
    from questless.contracts.engine import ContractTickReport

    talks, terms = world.talks.get(c.id), _terms(world)
    if talks is None or terms is None:
        raise ValueError(f"{c.id} is closed")
    if talks.toll is not None:
        raise ValueError(f"they have agreed on {talks.toll} coin a day already")
    if not world.institutions[talks.crew].is_open:
        raise ValueError("the crew has broken up, so there is nobody to talk to")
    if talks.spoke_on == world.tick:
        raise ValueError("they'll hear one proposal a day: try again tomorrow")
    talks.spoke_on = world.tick
    said = {"crew": toll >= talks.least, "owners": toll <= talks.most}
    c.progress["offers"].append({"day": world.tick, "toll": toll, **said})
    if all(said.values()):
        talks.toll, talks.until = toll, world.tick + terms.days - 1
        c.progress.update(agreed=toll, until=talks.until, held=0)
        c.deadline_tick = talks.until + 1
        crew = world.institutions[talks.crew]
        kit.tell(world, crew, "truce", holder=c.accepted_by, toll=toll, until=talks.until)
    elif len(c.progress["offers"]) >= terms.rounds:
        c.outcome = {"talks": "failed"}
        del world.talks[c.id]
        world.contracts._close(world, c, Status.EXPIRED, ContractTickReport())
    return said


# --- a day of truce -------------------------------------------------------------------------------


def at_peace(world: World) -> dict[str, Talks]:
    """Truces in force today, by crew."""
    board = world.contracts.contracts
    agreed = (t for k, t in world.talks.items() if t.toll is not None and board[k].live)
    return {t.crew: t for t in agreed if t.ended is None}


def keep(
    world: World, crew: Institution, talks: Talks, arrived: Mapping[tuple[str, Asset], int]
) -> int:
    """Owners who shipped today pay the toll, and the crew weighs it against robbing them. Returns
    the coin paid."""
    from questless.sim.raiders import guarded, reserve

    terms, raids = _terms(world), crew.charter.raids
    assert terms is not None and raids is not None and talks.toll is not None
    sent: dict[str, int] = {}
    for (owner, good), qty in arrived.items():
        if owner not in crew.staff:
            sent[owner] = sent.get(owner, 0) + qty * world.unit_price(good)
    paid = 0
    shares = split(talks.toll, sorted(sent.items()), world.rng.stream("raids")) if sent else {}
    for owner, share in sorted(shares.items()):
        coin = min(share, max(kit.coin_of(world, owner) - reserve(world, owner), 0))
        kit.pay(world, owner, crew.account, coin, "toll")
        paid += coin
    crew.today["income"] += paid

    units = sum(q for (owner, _), q in arrived.items() if owner in sent)
    # The road has room for only so many raids, and the guards face every crew.
    everyone = sum(
        i.charter.raids.reach * i.working
        for i in world.institutions.values()
        if i.charter.raids and i.is_open
    )
    ours = raids.reach * crew.working / everyone if everyone else 0.0
    reach = min(units, min(everyone, world.config.law.max_reach) * ours)
    reach = max(reach - guarded(world) * ours, 0)
    robbing = talks.yields * reach * sum(sent.values()) / units if units else 0.0
    talks.held += 1
    talks.strikes = talks.strikes + 1 if paid < terms.sure * robbing else 0
    if world.tick >= talks.until:
        talks.ended = "over"
        kit.tell(world, crew, "truce_over", days=talks.held)
    elif talks.strikes >= PATIENCE:
        talks.ended = "broken"
        kit.tell(world, crew, "truce_broken", days=talks.held, paid=paid, robbing=round(robbing))
    return paid


# --- how it ends ----------------------------------------------------------------------------------


def evening(world: World, c: Contract) -> Status | None:
    """What today makes of a live job. A finished one has been paid; the board gives the coin back
    for any other."""
    talks = world.talks[c.id]
    if talks.toll is not None:
        c.progress["held"] = talks.held
        others = [i for i in world.institutions if i != talks.crew]
        talks.spoilt += any(guarding.held_up(world.stats[-1], g, others) for g in world.goods)
        if guarding.takes_part_in_raids(world, c.accepted_by or ""):
            c.progress["with_raiders"] = True
        if talks.ended is None and world.institutions[talks.crew].is_open:
            return None
        _finish(world, c, talks)
        return Status.FULFILLED
    calm = world.stats[-world.config.contracts.resolve_days :]
    if not any(guarding.held_up(s, g, [talks.crew]) for s in calm for g in world.goods):
        return Status.CANCELLED
    return Status.EXPIRED if world.tick >= c.deadline_tick else None


def _finish(world: World, c: Contract, talks: Talks) -> None:
    from questless.contracts.engine import adjust_reputation, outcome_snapshot

    terms = _terms(world)
    assert terms is not None and talks.toll is not None
    saved = (talks.most - talks.toll) * (talks.held - talks.spoilt)
    trusted = not c.progress.get("with_raiders")
    pay = min(round(terms.share * saved), c.reward) if trusted else 0
    pay_out(world, c, pay)
    c.status, c.closed_tick = Status.FULFILLED, world.tick
    c.outcome = {
        "before": outcome_snapshot(world, c),
        "after": None,
        "toll": talks.toll,
        "held": talks.held,
        "saved": saved,
        "paid": pay,
    }
    if talks.ended == "over" and trusted:
        adjust_reputation(world, c, c.rep_reward)
        players.delivered(world, c.accepted_by or "")


def tidy(world: World) -> None:
    """Forget what lay behind jobs that are closed."""
    board = world.contracts.contracts
    world.talks = {k: t for k, t in world.talks.items() if board[k].live}


def state(world: World) -> dict[str, Any]:
    return {
        k: [t.least, t.most, t.crew, round(t.yields, 9), t.spoke_on, t.toll, t.until, t.held]
        + [t.spoilt, t.strikes, t.ended]
        for k, t in sorted(world.talks.items())
    }

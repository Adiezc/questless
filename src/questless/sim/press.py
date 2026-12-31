# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""Newspapers: check a rumour, print what was found, and sell it.

A rumour makes people hoard a good whether or not it's really running short (``ShockEffect.
HOARDING``). A newspaper compares what the town has made since the talk began with what it made
before. Whoever reads that there is no shortage goes back to keeping their usual stock. Everyone
else goes on hoarding. If the good really is running short the paper says so, and its readers hoard
on.

People buy a report if it costs less than ``CharteringConfig.news_share`` of the coin the rumour
would tie up for them, so nobody buys a paper when nothing is being said, and people with little
coin are the last to know.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from typing import TYPE_CHECKING, Any

from questless.config import ShockEffect, hoarded
from questless.sim import institutions as kit
from questless.sim.entities import NPC, TOWN
from questless.sim.ledger import Asset
from questless.sim.shocks import Shock

if TYPE_CHECKING:
    from questless.sim.institutions import Institution
    from questless.sim.world import World

SHORT = 0.8  # a good is running short if less than this share of the usual amount is being made
FEWEST_DAYS = 7  # days of records from before the rumour, without which nobody can say
SINCE_DAYS = 3  # days of records since it began, likewise
NOISE = 3.0  # a shortfall smaller than this many square roots of the usual amount may be luck

PRINT, HOLD = "print", "hold"


@dataclass
class Story:
    """What one newspaper knows about one rumour."""

    good: Asset
    worked: int = 0  # days of reporters' work so far
    days: int = 0  # days since the rumour began that ``made`` covers, up to a week
    made: float = 0.0  # units a day over those days
    usual: float = 0.0  # units a day before the rumour
    short: bool | None = None  # whether it's really running short; None until anyone can say
    held: bool = False  # an editor has kept it back at least once
    printed: int | None = None  # tick
    readers: set[str] = field(default_factory=set)


def rumours(world: World) -> dict[int, Shock]:
    """Rumours going round today, by their place in the list of shocks."""
    return {
        i: s
        for i, s in enumerate(world.modifiers.shocks)
        if s.effect is ShockEffect.HOARDING and s.good is not None and s.active(world.tick)
    }


def hoarding(world: World, npc: NPC, good: Asset) -> float:
    """How many times their usual stock of ``good`` this person tries to keep, leaving out any
    rumour they've read isn't true."""
    if not any(i.stories for i in world.institutions.values()):
        return world.modifiers.hoarding(good, world.tick)
    return max(_believed(world, npc, good).values(), default=1.0)


def heeded(world: World, npc: NPC, good: Asset) -> list[int]:
    """The rumours behind ``hoarding``: the strongest this person believes."""
    believed = _believed(world, npc, good)
    return [i for i, factor in believed.items() if factor == max(believed.values())]


def _believed(world: World, npc: NPC, good: Asset) -> dict[int, float]:
    denied = {
        i
        for paper in world.institutions.values()
        for i, story in paper.stories.items()
        if npc.id in story.readers and not story.short
    }
    return {i: s.factor for i, s in rumours(world).items() if s.good == good and i not in denied}


def publish(world: World, inst: Institution) -> None:
    """The evening's work: print and sell what was found by last night. The night in between lets
    a player who works here see a story before it goes out."""
    terms = inst.charter.news
    if terms is None:
        return
    for i, rumour in rumours(world).items():
        story = inst.stories.get(i)
        if story is None or story.short is None:
            continue
        if story.printed is None:
            decision = kit.decision_on(inst, f"story:{i}")
            if inst.desk and decision:
                first = not story.held  # holding it again is no more work, and no more news
                inst.desk.done += decision.choice == PRINT or first
                if decision.choice == HOLD:
                    story.held = True
                    if first:
                        kit.tell(world, inst, "held", holder=inst.desk.holder, good=named(story))
                    continue
            if not inst.working:
                continue
            story.printed = world.tick
            kit.tell(
                world,
                inst,
                "printed_short" if story.short else "printed_calm",
                good=named(story),
                made=story.made,
                days=story.days,
                usual=story.usual,
            )
        if rumour.end > world.tick + 1:  # nobody buys news about talk that ends tonight
            _sell(world, inst, i, story, terms.price)


def named(story: Story) -> str:
    return str(story.good).replace("_", " ")


def investigate(world: World) -> None:
    """At night, once today's output is on record. Reporters work on one rumour at a time, the
    oldest first. Until a story is printed its figures are brought up to date every night."""
    for inst in world.institutions.values():
        terms = inst.charter.news
        if terms is None or not inst.is_open:
            continue
        about = {i: s for i, s in rumours(world).items() if _can_check(inst, s)}
        todo = [
            i
            for i in sorted(about, key=lambda i: (about[i].start, i))
            if i not in inst.stories or inst.stories[i].worked < terms.check_days
        ]
        if todo:
            good = about[todo[0]].good
            assert good is not None
            inst.stories.setdefault(todo[0], Story(good)).worked += inst.working
        for i, rumour in about.items():
            story = inst.stories.get(i)
            if story and story.worked >= terms.check_days and story.printed is None:
                _measure(world, story, rumour)


def _can_check(inst: Institution, rumour: Shock) -> bool:
    """There must be something to compare with, and nobody checks talk their own founder began."""
    own = rumour.source == "user" and inst.founder != TOWN
    return rumour.start >= FEWEST_DAYS and not own


def _measure(world: World, story: Story, rumour: Shock) -> None:
    """Compare what was made since the rumour began with what was made before it. Days from before
    it began would hide a shortage that has only just started."""
    before = [s for s in world.stats if s.tick < rumour.start][-kit.MONTH :]
    since = [s for s in world.stats if s.tick >= rumour.start][-kit.WEEK :]
    if len(since) < SINCE_DAYS:
        return
    usual = sum(s.produced[story.good] for s in before) / len(before)
    made = sum(s.produced[story.good] for s in since)
    expected = usual * len(since)
    story.days, story.usual = len(since), round(usual, 1)
    story.made = round(made / len(since), 1)
    if not expected:
        story.short = None
    elif made >= SHORT * expected:
        story.short = False
    else:  # a shortfall that could be luck is left for another night
        story.short = True if expected - made > NOISE * math.sqrt(expected) else None


def _sell(world: World, inst: Institution, i: int, story: Story, price: int) -> None:
    if not inst.is_open:
        return
    read = {n for p in world.institutions.values() if i in p.stories for n in p.stories[i].readers}
    for npc in world.npcs_in_order():
        if npc.id in read or price > worth(world, npc, i):
            continue
        kit.pay(world, npc.id, inst.account, price, "newspaper")
        story.readers.add(npc.id)
        inst.today["copies"] += 1
        inst.today["income"] += price


def worth(world: World, npc: NPC, rumour: int) -> float:
    """Coin ``npc`` would pay to know whether a rumour is true."""
    from questless.sim.market import usual_target

    shock = world.modifiers.shocks[rumour]
    assert shock.good is not None
    usual = usual_target(world, npc, shock.good)
    extra = (hoarded(usual, shock.factor) - usual) * world.unit_price(shock.good)
    return world.config.law.news_share * min(extra, kit.coin_of(world, npc.id))


def state(inst: Institution) -> list[Any]:
    return [[i, *list(asdict(s).values())[:-1], sorted(s.readers)] for i, s in inst.stories.items()]

# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""Newspapers: check a rumour, print what was found, and sell it.

A rumour makes people hoard a good whether or not it's really running short (``ShockEffect.
HOARDING``). A newspaper compares what the town has made lately with what it made before the talk
began. Whoever reads that there is no shortage goes back to keeping their usual stock. Everyone else
goes on hoarding. If the good really is running short the paper says so, and its readers hoard on.

People buy a report if it costs less than ``CharteringConfig.news_share`` of the coin the rumour
would tie up for them, so nobody buys a paper when nothing is being said, and people with little
coin are the last to know.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from questless.config import ShockEffect, hoarded
from questless.sim import institutions as kit
from questless.sim.entities import NPC
from questless.sim.ledger import Asset
from questless.sim.shocks import Shock

if TYPE_CHECKING:
    from questless.sim.institutions import Institution
    from questless.sim.world import World

SHORT = 0.8  # a good is running short if less than this share of the usual amount is being made
FEWEST_DAYS = 7  # days of records from before the rumour, without which nobody can say

PRINT, HOLD = "print", "hold"


@dataclass
class Story:
    """What one newspaper knows about one rumour."""

    good: Asset
    worked: int = 0  # days of reporters' work so far
    made: float | None = None  # units a day over the last week, once checked
    usual: float | None = None  # units a day before the rumour
    held: bool = False  # an editor has kept it back at least once
    printed: int | None = None  # tick
    readers: set[str] = field(default_factory=set)

    @property
    def checked(self) -> bool:
        return self.usual is not None

    @property
    def short(self) -> bool:
        """What it found: whether the good really is running short."""
        if self.made is None or self.usual is None:
            return False
        return not self.made or self.made < SHORT * self.usual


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
    papers = [i for i in world.institutions.values() if i.stories]
    if not papers:
        return world.modifiers.hoarding(good, world.tick)
    return max(
        (
            s.factor
            for i, s in rumours(world).items()
            if s.good == good and not _knows_better(papers, i, npc.id)
        ),
        default=1.0,
    )


def _knows_better(papers: list[Institution], rumour: int, npc_id: str) -> bool:
    stories = [p.stories[rumour] for p in papers if rumour in p.stories]
    return any(npc_id in s.readers and not s.short for s in stories)


def publish(world: World, inst: Institution) -> None:
    """The evening's work: print and sell what was checked by yesterday, then check the rest. The
    night in between lets a player who works here see it before it goes out."""
    terms = inst.charter.news
    if terms is None:
        return
    about = rumours(world)
    for i in about:
        story = inst.stories.get(i)
        if story is None or not story.checked:
            continue
        if story.printed is None:
            decision = kit.decision_on(inst, f"story:{i}")
            if inst.desk and decision:
                inst.desk.done += 1
                if decision.choice == HOLD:
                    if not story.held:  # news once, however many days it's held
                        kit.tell(world, inst, "held", holder=inst.desk.holder, good=str(story.good))
                    story.held = True
                    continue
            if not inst.working:
                continue
            story.printed = world.tick
            kit.tell(
                world,
                inst,
                "printed_short" if story.short else "printed_calm",
                good=str(story.good),
                made=story.made,
                usual=story.usual,
            )
        _sell(world, inst, i, story, terms.price)
    waiting = [
        i
        for i, rumour in about.items()
        if (i not in inst.stories or not inst.stories[i].checked) and rumour.start >= FEWEST_DAYS
    ]
    if waiting:  # one at a time, the oldest first
        _check(world, inst, waiting[0], about[waiting[0]], terms.check_days)


def _check(world: World, inst: Institution, i: int, rumour: Shock, days: int) -> None:
    assert rumour.good is not None
    story = inst.stories.setdefault(i, Story(rumour.good))
    story.worked += inst.working
    if story.worked < days:
        return
    before = [s for s in world.stats if s.tick < rumour.start][-kit.MONTH :]
    week = world.stats[-kit.WEEK :]
    story.usual = round(sum(s.produced[rumour.good] for s in before) / len(before), 1)
    story.made = round(sum(s.produced[rumour.good] for s in week) / len(week), 1)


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
    return [
        [i, str(s.good), s.worked, s.made, s.usual, s.held, s.printed, sorted(s.readers)]
        for i, s in inst.stories.items()
    ]

# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""The most dramatic true stories in a world's history, for a storyteller to write from.

A *tale* is one stretch of trouble over one good: every quest for it, from the first until a quiet
week goes by. Goods stuck on the way make a tale of their own, because the people in it own the
good rather than lack it. A tale's drama is a plain count, the days people had a quest open for
them. So it ranks high because it touched many people, or for long, and the number can be checked
against its quests.

Every sentence says only what the quests' own records show. Nothing here changes the world, and
only what has already happened is told.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from typing import TYPE_CHECKING

from questless.contracts.model import MOVES_GOODS, Contract, ContractKind, Status
from questless.contracts.provenance import _label, _num, _pct
from questless.sim.shocks import ROOT_KINDS

if TYPE_CHECKING:
    from questless.contracts.provenance import Evidence
    from questless.sim.world import World

# Who was behind a cause that somebody, or the dice, chose.
CHOSEN = {
    "pressure": " A storyteller chose this.",
    "pressure_vote": " A vote chose this.",
    "pressure_anyone": " Someone with the right to chose this.",
    "pressure_chance": " Chance brought this.",
}
SPREAD = {**CHOSEN, "pressure": " A storyteller spread this."}
QUIET_DAYS = 7  # this long with no quest open for the good ends its tale


@dataclass(frozen=True)
class Tale:
    good: str
    stuck: bool  # the good was waiting to be hauled; otherwise people were short of it
    first_day: int
    last_day: int | None  # None while a quest is still open
    drama: int  # days people had a quest open for them, added up
    people: tuple[str, ...]  # ids of everyone a quest was posted for
    quests: tuple[str, ...]
    after: tuple[str, ...]  # quests outside this tale that its own trace back to
    lines: tuple[str, ...]  # the tale, in sentences

    @property
    def title(self) -> str:
        good = _words(self.good)
        return f"The {good} stuck on the way" if self.stuck else f"The {good} shortage"


def tales(world: World, limit: int = 10) -> list[Tale]:
    """The ``limit`` most dramatic tales so far, most dramatic first."""
    if limit < 1:
        raise ValueError("limit must be at least 1")
    found = [_tale(world, quests) for quests in _episodes(world)]
    return sorted(found, key=lambda t: (-t.drama, t.first_day, t.good, t.stuck))[:limit]


def _episodes(world: World) -> list[list[Contract]]:
    out: list[list[Contract]] = []
    latest: dict[tuple[str, bool], tuple[list[Contract], int]] = {}  # last tale, and its end
    for c in world.contracts.contracts.values():  # in the order they were posted
        if c.kind not in MOVES_GOODS:  # nobody went without because a job was open
            continue
        key = (c.good, _stuck(c))
        episode, last = latest.get(key, ([], 0))
        if not episode or c.created_tick > last + QUIET_DAYS:
            episode, last = [], 0
            out.append(episode)
        episode.append(c)
        latest[key] = (episode, max(last, _end(world, c)))
    return out


def _stuck(c: Contract) -> bool:
    return c.kind is ContractKind.TRANSPORT


def _end(world: World, c: Contract) -> int:
    return c.closed_tick if c.closed_tick is not None else world.tick


def _tale(world: World, quests: list[Contract]) -> Tale:
    # Someone with two quests open on one day still lived through one day.
    waited = Counter(
        npc
        for npc, _ in {
            (npc, day)
            for c in quests
            for npc in c.beneficiaries
            for day in range(c.created_tick, _end(world, c))
        }
    )
    ids = {c.id for c in quests}
    return Tale(
        good=str(quests[0].good),
        stuck=_stuck(quests[0]),
        first_day=quests[0].created_tick,
        last_day=None if any(c.live for c in quests) else max(_end(world, c) for c in quests),
        drama=sum(waited.values()),
        people=tuple(sorted({npc for c in quests for npc in c.beneficiaries})),
        quests=tuple(c.id for c in quests),
        after=tuple(sorted({c.parent_id for c in quests if c.parent_id} - ids)),
        lines=tuple(_lines(world, quests, waited)),
    )


def _lines(world: World, quests: list[Contract], waited: Counter[str]) -> list[str]:
    names = world.display_names()
    board = world.contracts
    first = quests[0]
    own = _roots(quests)
    ancestors = sorted({a for c in quests for a in board.ancestors(c.id)})
    inherited = {
        shock: e
        for shock, e in _roots([board.contracts[a] for a in ancestors]).items()
        if shock not in own
    }

    out = [_cause(e, names) for e in own.values() if e.tick <= first.created_tick]
    out.append(f"Day {first.created_tick}: {first.reason}")
    out += [_cause(e, names) for e in own.values() if e.tick > first.created_tick]
    if waited:
        out.append(_waiting(world, first, waited))
    traced = Counter(
        board.contracts[c.parent_id].good
        for c in quests
        if c.parent_id and board.contracts[c.parent_id].good != first.good
    )
    for good, n in sorted(traced.items()):
        which = (
            ("Every quest traces" if n > 1 else "The quest traces")
            if n == len(quests)
            else f"{n} of the {len(quests)} quests {'traces' if n == 1 else 'trace'}"
        )
        out.append(f"{which} back to trouble with {_words(good)}.")
    out += [f"Behind that earlier trouble: {_cause(e, names)}" for e in inherited.values()]
    if not own and not inherited:
        out.append("No outside cause is on record.")
    out.append(_endings(quests))
    out += [
        f"Day {c.closed_tick}: {c.id} was delivered on its last possible day."
        for c in quests
        if c.status is Status.FULFILLED and c.closed_tick == c.deadline_tick - 1
    ]
    return out


def _waiting(world: World, first: Contract, waited: Counter[str]) -> str:
    good = _words(first.good)
    who = _count(len(waited), "person", "people")
    had = f"{who} had {good} waiting to be hauled" if _stuck(first) else f"{who} needed {good}"
    longest = max(waited.values())
    tied = sorted(npc for npc, days in waited.items() if days == longest)
    npc = world.npcs[tied[0]]
    name = f"{npc.name} ({_words(npc.profession)})"
    if len(tied) == 1:
        return f"{had}. {name} had a quest open the longest, {_count(longest, 'day')}."
    if len(tied) == len(waited):
        return f"{had}, {name} among them. Each had a quest open for {_count(longest, 'day')}."
    return (
        f"{had}. {len(tied)} of them had a quest open the longest, {_count(longest, 'day')}, "
        f"{name} among them."
    )


def _endings(quests: list[Contract]) -> str:
    ends = Counter(_ending(c) for c in quests)
    order = (
        "delivered",
        "delivered in part",
        "ran out of time",
        "withdrawn",
        "accepted but not delivered yet",
        "still open",
    )
    told = [f"{ends[e]} {e}" for e in order if ends[e]]
    return f"{_count(len(quests), 'quest')} in all: {_and(told)}."


def _ending(c: Contract) -> str:
    if c.status is Status.FULFILLED:
        return "delivered in part" if c.outcome.get("hauled", c.qty) < c.qty else "delivered"
    return {
        Status.EXPIRED: "ran out of time",
        # Not "no longer needed": the engine withdraws a quest once nobody it is for is both
        # going without and bidding in vain, and people who have run out of money don't bid.
        Status.CANCELLED: "withdrawn",
        Status.ACCEPTED: "accepted but not delivered yet",
        Status.OPEN: "still open",
    }[c.status]


def _cause(e: Evidence, names: dict[str, str]) -> str:
    name = _words(e.metric.removesuffix("_factor")).capitalize()
    if e.is_hoarding:
        good = _words(e.subject.partition(":")[2])
        spread = SPREAD.get(e.kind, "")
        wanted = f"People wanted up to {_num(e.value)} times their usual {good}."
        return f"Day {e.tick}: {name}. {wanted}{spread}"
    place = names.get(e.subject) or _label(e.subject)
    what = "capacity" if e.subject.startswith("road") else "output"
    chosen = CHOSEN.get(e.kind, "")
    return f"Day {e.tick}: {name}. {place}: {what} at {_pct(e.value)} of normal.{chosen}"


def _roots(quests: list[Contract]) -> dict[int, Evidence]:
    """The shocks and pressures the quests name, by index in the world's list, oldest first."""
    found = {
        int(e.measure[0][1]): e
        for c in quests
        for e in c.provenance.chain
        if e.kind in ROOT_KINDS and e.measure
    }
    return dict(sorted(found.items(), key=lambda item: (item[1].tick, item[0])))


def _words(name: str) -> str:
    return str(name).replace("_", " ")


def _count(n: int, one: str, many: str | None = None) -> str:
    return f"{n} {one if n == 1 else many or one + 's'}"


def _and(items: list[str]) -> str:
    return items[0] if len(items) == 1 else f"{', '.join(items[:-1])} and {items[-1]}"

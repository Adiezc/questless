# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""The most dramatic true stories in a world's history, for a storyteller to write from.

A *tale* is one stretch of trouble over one good: every quest for it, from the first until a quiet
week goes by. Its drama is a plain count, the days people spent waiting for help: one person with
a quest open for them on one day. So a tale ranks high because it hurt many people, or for long,
and the number can be checked against its quests.

Every sentence is rendered from the quests' own records and names, like the rest of the engine's
text. Nothing here changes the world, and only what has already happened is told.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from typing import TYPE_CHECKING

from questless.contracts.model import Contract, ContractKind, Status
from questless.contracts.provenance import _label, _pct

if TYPE_CHECKING:
    from questless.contracts.provenance import Evidence
    from questless.sim.world import World

QUIET_DAYS = 7  # this long with no quest for the good ends its tale


@dataclass(frozen=True)
class Tale:
    good: str
    first_day: int
    last_day: int | None  # None while a quest is still open
    drama: int  # days people spent waiting for help
    people: tuple[str, ...]  # ids of everyone a quest was posted for
    quests: tuple[str, ...]
    after: tuple[str, ...]  # quests for other goods that these ones followed from
    lines: tuple[str, ...]  # the tale, a sentence each


def tales(world: World, limit: int = 10) -> list[Tale]:
    """The ``limit`` most dramatic tales so far, most dramatic first."""
    if limit < 1:
        raise ValueError("limit must be at least 1")
    found = [_tale(world, quests) for quests in _episodes(world)]
    return sorted(found, key=lambda t: (-t.drama, t.first_day, t.good))[:limit]


def _episodes(world: World) -> list[list[Contract]]:
    out: list[list[Contract]] = []
    latest: dict[str, tuple[list[Contract], int]] = {}  # good -> its last tale, and that one's end
    for c in sorted(world.contracts.contracts.values(), key=lambda c: (c.created_tick, c.id)):
        end = _end(world, c)
        episode, last = latest.get(c.good, ([], -1))
        if not episode or c.created_tick > last + QUIET_DAYS:
            episode = []
            out.append(episode)
            last = end
        episode.append(c)
        latest[c.good] = (episode, max(last, end))
    return out


def _end(world: World, c: Contract) -> int:
    return c.closed_tick if c.closed_tick is not None else world.tick


def _tale(world: World, quests: list[Contract]) -> Tale:
    waiting: Counter[str] = Counter()  # days each person had a quest open for them
    for npc, _ in {
        (npc, day)
        for c in quests
        for npc in c.beneficiaries
        for day in range(c.created_tick, _end(world, c))
    }:
        waiting[npc] += 1
    ids = {c.id for c in quests}
    parents = {c.parent_id for c in quests if c.parent_id} - ids
    return Tale(
        good=str(quests[0].good),
        first_day=quests[0].created_tick,
        last_day=None if any(c.live for c in quests) else max(_end(world, c) for c in quests),
        drama=sum(waiting.values()),
        people=tuple(sorted({npc for c in quests for npc in c.beneficiaries})),
        quests=tuple(c.id for c in quests),
        after=tuple(sorted(parents)),
        lines=tuple(_lines(world, quests, waiting, sorted(parents))),
    )


def _lines(
    world: World, quests: list[Contract], waiting: Counter[str], parents: list[str]
) -> list[str]:
    good = _words(quests[0].good)
    names = world.display_names()
    first = quests[0]
    board = world.contracts
    ancestors = sorted({a for c in quests for a in board.ancestors(c.id)})
    out = [
        _cause(e, names) for e in _roots([*quests, *(board.contracts[a] for a in ancestors)])
    ] or ["No outside cause is on record."]
    causes = [board.contracts[p] for p in parents]
    before = {c.good for c in causes if c.created_tick < first.created_tick}
    during = {c.good for c in causes} - before
    if before:
        out.append(f"It followed from a shortage of {_and(sorted(map(_words, before)))}.")
    out.append(f"Day {first.created_tick}: {first.reason}")
    if during:
        out.append(f"A shortage of {_and(sorted(map(_words, during)))} then kept it going.")

    if waiting:
        npc_id, days = min(waiting.items(), key=lambda item: (-item[1], item[0]))
        npc = world.npcs[npc_id]
        more = len(waiting) - 1
        others = f" {more} other{'s' if more > 1 else ''} waited too." if more else ""
        what = (
            f"for {good} to be hauled"
            if all(c.kind is ContractKind.TRANSPORT for c in quests)
            else f"for {good}"
        )
        trade = _words(npc.profession)
        out.append(f"{npc.name} ({trade}) waited longest {what}: {_count(days, 'day')}.{others}")

    ends = Counter(c.status for c in quests)
    told = [
        f"{ends[status]} {words}"
        for status, words in (
            (Status.FULFILLED, "answered"),
            (Status.EXPIRED, "ran out of time"),
            (Status.CANCELLED, "withdrawn once the need had passed"),
            (Status.ACCEPTED, "taken on but not delivered yet"),
            (Status.OPEN, "still open"),
        )
        if ends[status]
    ]
    out.append(f"{_count(len(quests), 'quest')} in all: {_and(told)}.")
    for c in quests:
        if c.status is Status.FULFILLED and c.closed_tick == c.deadline_tick - 1:
            out.append(f"Day {c.closed_tick}: {c.id} was delivered on its last possible day.")
    return out


def _cause(e: Evidence, names: dict[str, str]) -> str:
    name = _words(e.metric.removesuffix("_factor"))
    place = names.get(e.subject) or _label(e.subject)
    chosen = " A storyteller chose this." if e.kind == "pressure" else ""
    return (
        f"Day {e.tick}: {name.capitalize()}. {place} was left at {_pct(e.value)} of normal.{chosen}"
    )


def _roots(quests: list[Contract]) -> list[Evidence]:
    """The shocks and pressures the quests name, each once, in the order they hit."""
    found = {
        (e.tick, e.subject, e.metric, e.value): e
        for c in quests
        for e in c.provenance.chain
        if e.kind in ("shock", "pressure")
    }
    return [found[k] for k in sorted(found)]


def _words(name: str) -> str:
    return str(name).replace("_", " ")


def _count(n: int, what: str) -> str:
    return f"{n} {what}{'' if n == 1 else 's'}"


def _and(items: list[str]) -> str:
    return items[0] if len(items) == 1 else f"{', '.join(items[:-1])} and {items[-1]}"

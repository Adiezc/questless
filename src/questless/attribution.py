# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""Tested causes: which shocks a quest really needed, found by replaying the run without them.

A contract's evidence chain records what the engine measured when it posted the quest. It can miss
a shock (one in the first days of a run, or one whose effect arrived by a long route) and it can
cite one that made no difference. This module tests every shock that had started by the day the
quest was posted, cited or not, with one question: without it, does anyone post a quest for this
good within ``WINDOW`` days of that day?

One replay can't answer that. The economy is chaotic: a change too small to matter still moves
quests by days, so a harmless shock sometimes looks necessary by luck. Each test is therefore
repeated with ``nudges``, changes of about 0.1% to a site's output, and a verdict is given only
when all the repeats agree. Everything else is "can't tell".

``audit.but_for`` asks a narrower question (did the *same NPC's* need post within 7 days, for cited
shocks only, in a single replay), so the two can disagree.

    from questless.attribution import CauseTester
    CauseTester(world).test("C-0001")  # [TestedCause, ...], one per shock
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass
from enum import StrEnum
from itertools import combinations

from questless.audit import HARMLESS, cited_shock_indexes, rebuild
from questless.config import ScenarioConfig, ShockEffect
from questless.contracts.model import MOVES_GOODS, Contract
from questless.sim.entities import Site
from questless.sim.ledger import Asset
from questless.sim.shocks import Shock
from questless.sim.world import World, build_world
from questless.steering import enact

WINDOW = 14  # days either side of the quest's own within which a quest for its good counts
MAX_JOINT = 3  # shocks tested in combination: every subset is replayed, so the cost doubles each
_FOREVER = 10**9


def nudges(config: ScenarioConfig) -> tuple[Shock | None, ...]:
    """The repeats each test runs: the world as it was, then three tiny changes to the output of
    one or two of its sites. Only sites where someone makes something count: a nudge anywhere else
    would change nothing, and the repeats would agree without testing anything."""
    busy = {pc.site for pc in config.professions.values() if pc.count and (pc.output or pc.recipes)}
    sites = [s for s in config.sites if s in busy and s is not Site.MARKET] or [Site.MARKET]
    changes = (
        (sites[0], 0.999),
        (sites[1], 0.999) if len(sites) > 1 else (sites[0], 0.998),
        (sites[0], 1.001),
    )
    return (
        None,
        *(
            Shock("nudge", ShockEffect.SITE_OUTPUT, 1, _FOREVER, factor, site)
            for site, factor in changes
        ),
    )


class Verdict(StrEnum):
    NEEDED = "needed"  # without this shock, no quest for the good
    NEEDED_TOGETHER = "needed together"  # not needed alone, but part of a set that is
    NOT_NEEDED = "not needed"  # without this shock, a quest for the good is posted anyway
    CANT_TELL = "can't tell"


@dataclass(frozen=True, slots=True)
class TestedCause:
    """The verdict on one shock for one quest."""

    __test__ = False  # not a pytest class, despite the name

    shock: int  # index in world.modifiers.shocks
    name: str
    verdict: Verdict
    cited: bool  # whether the quest's own evidence chain names this shock
    together_with: tuple[str, ...] = ()  # the other shocks in the set, for NEEDED_TOGETHER
    reason: str = ""  # why there is no verdict, for CANT_TELL
    # Quests for the good, and the units they ask for, posted within the window without this shock
    # (in the replay without nudges). None when nothing was replayed.
    quests_without: int | None = None
    units_without: int | None = None

    def render(self) -> str:
        """The verdict as a sentence."""
        if self.verdict is Verdict.NEEDED:
            text = f"needed. Without it, nobody posts a quest for this good within {WINDOW} days."
        elif self.verdict is Verdict.NEEDED_TOGETHER:
            others = " and ".join(self.together_with)
            text = f"needed together with {others}. Without all of them, there is no such quest."
        elif self.verdict is Verdict.NOT_NEEDED:
            quests = "a quest" if self.quests_without == 1 else f"{self.quests_without} quests"
            text = (
                f"not needed. Without it, {quests} for this good ({self.units_without} units in "
                f"all) would be posted within {WINDOW} days anyway."
            )
        else:
            text = f"can't tell. {self.reason}"
        return f"{self.name}: {text}"


PLAYER_ACTED = (
    "The player acted before this quest was posted, and what they would have done without the "
    "shock is unknown."
)
UNSTABLE = "Tiny changes to the world change the answer."
TOO_MANY = (
    f"It isn't needed alone, and combinations aren't tested with more than {MAX_JOINT} shocks."
)

_Posting = tuple[Asset, int, int, str]  # good, day, units, and what sort of job


class CauseTester:
    """Tests the quests of one world, sharing replays between them.

    Each replay starts from day 0 with only the shocks that had started by the quest's day, minus
    the ones under test. It runs past today when the window needs it, so a live quest gets the same
    verdict as an old one, and a shock that hasn't started can't influence or leak into it. Shocks
    already running keep their real end, so with several of them the counts of quests posted
    without one can hint at when another ends.

    Raises ``NotReplayable`` if the world doesn't replay from its scenario and action log."""

    def __init__(self, world: World, *, replayed: bool = False) -> None:
        if not replayed:
            rebuild(world)
        self._world = world
        self._nudges = nudges(world.config)
        self._until = world.tick + WINDOW  # the newest quest is from world.tick - 1
        self._laws = 0  # how many of the rules changed by vote held on the day of the quest
        self._runs: dict[tuple[frozenset[int], int, int], list[_Posting]] = {}
        self._player_from = min(
            (a["tick"] for a in world.actions if a["action"] not in HARMLESS), default=None
        )

    def test(self, contract: Contract | str) -> list[TestedCause]:
        """One verdict per shock that had started by the day ``contract`` was posted."""
        c = self._world.contracts.contracts[contract] if isinstance(contract, str) else contract
        shocks = self._world.modifiers.shocks
        started = frozenset(i for i, s in enumerate(shocks) if s.start <= c.created_tick)
        self._laws = sum(change.tick <= c.created_tick for change in self._world.rule_changes)
        cited = cited_shock_indexes(self._world, c)
        # Actions are applied before the day runs, so one on the quest's own day counts.
        if self._player_from is not None and self._player_from <= c.created_tick:
            unknown = Verdict.CANT_TELL
            return [
                TestedCause(i, self._name(i), unknown, i in cited, reason=PLAYER_ACTED)
                for i in sorted(started)
            ]
        return [self._judge(c, i, started, i in cited) for i in sorted(started)]

    def _name(self, i: int) -> str:
        """The shock's name, numbered when another shock that has started shares it."""
        shocks = self._world.modifiers.shocks
        twins = [
            j
            for j, s in enumerate(shocks)
            if s.name == shocks[i].name and s.start < self._world.tick
        ]
        if len(twins) == 1:
            return shocks[i].name
        return f"{shocks[i].name} #{twins.index(i) + 1}"

    def _judge(self, c: Contract, i: int, started: frozenset[int], cited: bool) -> TestedCause:
        without = [p for p in self._postings(started - {i}, 0) if _near(p, c)]

        def result(verdict: Verdict, others: frozenset[int] = frozenset(), reason: str = ""):
            names = tuple(self._name(j) for j in sorted(others))
            units = sum(qty for _, _, qty, _ in without)
            return TestedCause(i, self._name(i), verdict, cited, names, reason, len(without), units)

        if self._posted(c, started) is not True:
            return result(Verdict.CANT_TELL, reason=UNSTABLE)
        alone = self._posted(c, started - {i})
        if alone is None:
            return result(Verdict.CANT_TELL, reason=UNSTABLE)
        if not alone:
            return result(Verdict.NEEDED)
        # Not needed alone. It can still be needed as one of several shocks that would each have
        # been enough: look for others whose removal leaves the quest standing until this one goes
        # too. Asking only whether removing them all stops the quest would blame every harmless
        # shock next to a real one.
        others = started - {i}
        if not others:
            return result(Verdict.NOT_NEEDED)
        if len(started) > MAX_JOINT:
            return result(Verdict.CANT_TELL, reason=TOO_MANY)
        unsure = False
        for size in range(1, len(others) + 1):
            for rest in map(frozenset, combinations(sorted(others), size)):
                if self._posted(c, started - rest) is not True:
                    continue  # the others stop the quest, or might, without this shock's help
                joint = self._posted(c, started - rest - {i})
                if joint is False:
                    return result(Verdict.NEEDED_TOGETHER, rest)
                unsure |= joint is not True
        if unsure:
            return result(Verdict.CANT_TELL, reason=UNSTABLE)
        return result(Verdict.NOT_NEEDED)

    def _posted(self, c: Contract, kept: frozenset[int]) -> bool | None:
        """Whether a quest for ``c``'s good is posted near its day in a world with only the
        ``kept`` shocks. ``None`` when the nudged replays disagree."""
        first = any(_near(p, c) for p in self._postings(kept, 0))
        for nudge in range(1, len(self._nudges)):
            if any(_near(p, c) for p in self._postings(kept, nudge)) != first:
                return None
        return first

    def _postings(self, kept: frozenset[int], nudge: int) -> list[_Posting]:
        key = (kept, nudge, self._laws)
        if key not in self._runs:
            world = _replay(self._world, kept, self._nudges[nudge], self._until, self._laws)
            self._runs[key] = [
                (c.good, c.created_tick, c.qty, _sort(c))
                for c in world.contracts.contracts.values()
            ]
        return self._runs[key]


def _sort(contract: Contract) -> str:
    """Bringing goods and hauling them answer the same shortage. Any other kind is its own."""
    return "goods" if contract.kind in MOVES_GOODS else str(contract.kind)


def _near(posting: _Posting, contract: Contract) -> bool:
    good, day, _, sort = posting
    return (
        good == contract.good
        and sort == _sort(contract)
        and abs(day - contract.created_tick) <= WINDOW
    )


def _replay(
    real: World, kept: frozenset[int], nudge: Shock | None, until: int, laws: int = 0
) -> World:
    """The same scenario and seed, no player, with only the ``kept`` shocks. A shock the player
    added is kept like any other: it applies from its first day either way. So are the first
    ``laws`` rules changed by vote: only the shocks are being tested."""
    world = build_world(dataclasses.replace(real.original, shocks=()))
    world.steers_itself = False  # what votes and dice started is among the shocks
    for i in sorted(kept):
        world.modifiers.add(real.modifiers.shocks[i])
    if nudge is not None:
        world.modifiers.add(nudge)
    for change in real.rule_changes[:laws]:
        world.step(change.tick - world.tick)
        enact(world, change)
    world.step(until - world.tick)
    return world

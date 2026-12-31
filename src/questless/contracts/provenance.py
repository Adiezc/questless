# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""Quest provenance: the recorded evidence chain that explains why a contract exists.

Every ``Evidence`` item is a fact read from the simulation's own records. Items that come from
recorded statistics carry a ``measure``: a key into ``METRICS`` plus the tick it was read at, so
``verify`` can recompute the value later and prove the explanation was not made up. Decision
records (a need's streak length, a funding decision) are written at the moment the decision is
made and have no ``measure``.

Human-readable text is rendered *from* the chain, so the UI can only claim what the data shows.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass, field
from statistics import fmean
from typing import TYPE_CHECKING

from questless.sim.entities import Profession, Site
from questless.sim.ledger import Asset
from questless.sim.shocks import ROOT_KINDS

if TYPE_CHECKING:
    from questless.contracts.model import Contract
    from questless.sim.world import World

Measure = tuple[tuple, int]  # (metric key, tick)


@dataclass(frozen=True, slots=True)
class Evidence:
    tick: int
    # kind: "shock" | "pressure" (a shock a storyteller started)
    #       | "pressure_vote" | "pressure_anyone" | "pressure_chance"
    #       | "shock_aftermath" | "production_drop" | "equipment_shortage"
    #       | "input_shortage" | "hunger"
    #       | "price_spike" | "stocking_up" | "robbed" | "raiding" | "held_up" | "imports_fell"
    #       | "many_hungry" | "thefts"
    #       | "unfilled_demand" | "need_persisted" | "guild_emergency"
    #       | "loans_lost" | "grant_missed" | "income_short" | "savers_refused" | "staff_unpaid"
    #       | "claims_high" | "claims_unpaid"
    #       | "insolvent" | "institution_failed" | "appeal" (institutions)
    #       | "town_emergency" | "transport_backlog" | "partial_funding" | "funding_decision"
    kind: str
    subject: str  # "site:mine", "npc_031", "market:iron_ore", "guild:blacksmiths"
    metric: str
    value: float
    threshold: float | None = None
    baseline: float | None = None
    caused_by: tuple[int, ...] = ()  # indexes of earlier evidence in the chain
    measure: Measure | None = None  # how to recompute ``value``
    baseline_measure: Measure | None = None  # how to recompute ``baseline``

    @property
    def is_hoarding(self) -> bool:
        """Whether this is a shock that made people hoard a good, not one at a place or a road."""
        return self.kind in ROOT_KINDS and self.subject.startswith("market:")

    def render(self, names: dict[str, str] | None = None) -> str:
        """One sentence. ``names`` maps subjects to what this world calls them
        (``world.display_names()``)."""
        kind = f"{self.kind}:hoarding" if self.is_hoarding else self.kind
        text = TEMPLATES.get(kind, "{subject} {metric} = {value}")
        if self.threshold == 1:
            text = text.replace("{threshold} days", "{threshold} day")
        if self.value == 1:
            text = text.replace("{value} times in", "once in")
        return f"Day {self.tick}: " + text.format(
            subject=(names or {}).get(self.subject) or _label(self.subject),
            metric=self.metric.replace("_", " "),
            value=_num(self.value),
            baseline=_num(self.baseline) if self.baseline is not None else "?",
            threshold=_num(self.threshold) if self.threshold is not None else "?",
            pct=_pct(self.value),
            base_pct=_pct(self.baseline) if self.baseline is not None else "?",
            guards=(names or {}).get("guards", "guards"),
            hungry=(names or {}).get("hungry", "hungry"),
            usual=f" (normally {_num(self.baseline)})" if self.baseline is not None else "",
            thr_pct=_pct(self.threshold) if self.threshold is not None else "?",
        )


@dataclass(frozen=True, slots=True)
class Provenance:
    chain: tuple[Evidence, ...]
    world_hash: str  # state hash on the tick the contract was created
    parent_contract: str | None = None
    notes: tuple[str, ...] = field(default=())

    def render(self, names: dict[str, str] | None = None) -> list[str]:
        return [e.render(names) for e in self.chain]

    def roots(self) -> list[Evidence]:
        return [e for e in self.chain if not e.caused_by]


TEMPLATES = {
    "shock": "{subject}: {metric} set to {value} by an external shock.",
    "pressure": "{subject}: {metric} set to {value} by the storyteller.",
    "pressure_vote": "{subject}: {metric} set to {value} by a vote.",
    "pressure_anyone": "{subject}: {metric} set to {value} by someone with the right to.",
    "pressure_chance": "{subject}: {metric} set to {value} by chance.",
    "shock:hoarding": "{subject}: people wanted up to {value} times their usual stock ({metric}).",
    "pressure:hoarding": (
        "{subject}: people wanted up to {value} times their usual stock ({metric}, spread by the "
        "storyteller)."
    ),
    "pressure_vote:hoarding": (
        "{subject}: people wanted up to {value} times their usual stock ({metric}, started by a "
        "vote)."
    ),
    "pressure_anyone:hoarding": (
        "{subject}: people wanted up to {value} times their usual stock ({metric}, spread by "
        "someone with the right to)."
    ),
    "pressure_chance:hoarding": (
        "{subject}: people wanted up to {value} times their usual stock ({metric}, started by "
        "chance)."
    ),
    "production_drop": "{subject} output fell to {value}/day (normal {baseline}/day).",
    "shock_aftermath": (
        "{subject} has not recovered: at best {value}/day since the shock ended "
        "(normal {baseline}/day)."
    ),
    "equipment_shortage": (
        "{pct} of {subject} worked without usable equipment (normally {base_pct})."
    ),
    "input_shortage": "{pct} of {subject} sat idle for lack of inputs (normally {base_pct}).",
    "hunger": "{pct} of {subject} went {hungry} (normally {base_pct}).",
    "price_spike": "{subject} price rose to {value} (was {baseline}).",
    "stocking_up": "{subject}: buyers asked for {baseline}/day, {value} of them only to put by.",
    "imports_fell": "{subject}: {value}/day came by road (normal {baseline}/day).",
    "robbed": "{subject}: raiders carried off {value}/day, when {baseline}/day was being made.",
    "raiding": "{subject} held up {value} {metric} a day on the road.",
    "held_up": (
        "{subject}: raiders held up {value}/day on the way there, when {baseline}/day was being "
        "made."
    ),
    "many_hungry": "{value} people a day went {hungry}{usual}.",
    "thefts": "{subject}: {metric} was stolen from its people {value} times in {threshold} days.",
    "unfilled_demand": "{subject}: {value} units wanted by buyers who could pay went unsold.",
    "need_persisted": "{subject} went {value} {metric} (patience {threshold} days).",
    "guild_emergency": "{subject}: {pct} of members who use it are short (emergency at {thr_pct}).",
    "town_emergency": "{subject}: {pct} of {guards} are short (emergency at {thr_pct}).",
    "transport_backlog": "{subject}: {value} units waiting at production sites.",
    "partial_funding": "{subject} could fund {value} of the {threshold} units needed.",
    "funding_decision": "{subject} escrowed {value} coin (had {baseline}, limit {threshold}).",
    "loans_lost": "{subject} lost {value} coin on bad loans in {threshold} days.",
    "grant_missed": "{subject} went without {value} coin of its public grant in {threshold} days.",
    "income_short": (
        "{subject} earned {value} coin in {threshold} days and paid {baseline} in wages."
    ),
    "savers_refused": "{subject} had to turn savers away, {value} coin short.",
    "claims_high": (
        "Members of {subject} claimed {value} coin in {threshold} days and paid {baseline} in "
        "premiums."
    ),
    "claims_unpaid": "{subject} still owed members {value} coin in claims.",
    "staff_unpaid": "{subject} couldn't pay {value} coin of wages in the last {threshold} days.",
    "insolvent": "{subject} owed more than it had: its own money stood at {value} coin.",
    "appeal": "{subject} needs {value} coin to get back on its feet.",
    "institution_failed": "{subject} failed after {value} days in a row of missed obligations.",
}


# --- metrics ------------------------------------------------------------------------------------


def _window(world: World, tick: int, days: int) -> list:
    return world.stats[max(tick - days + 1, 0) : tick + 1]


def _produced(world: World, tick: int, good: str, days: int) -> float:
    return round(fmean(s.produced.get(Asset(good), 0) for s in _window(world, tick, days)), 2)


def _demand(world: World, tick: int, good: str, days: int) -> float:
    """Units a day that buyers asked for and could pay for."""
    return round(fmean(s.market[Asset(good)].demand for s in _window(world, tick, days)), 2)


def _put_by(world: World, tick: int, good: str, days: int) -> float:
    """Units a day of ``_demand`` that people asked for only because they were hoarding."""
    return round(fmean(s.market[Asset(good)].put_by for s in _window(world, tick, days)), 2)


def _robbed(world: World, tick: int, good: str, days: int) -> float:
    """Units a day that pirate crews carried off, not counting what was bought back."""
    trips = [s.transport for s in _window(world, tick, days)]
    return round(fmean(t.robbed.get(Asset(good), 0) if t else 0 for t in trips), 2)


def _held_up(world: World, tick: int, good: str, days: int, *crews: str) -> float:
    """Units a day that these crews got hold of, whether or not they were bought back."""
    trips = [s.transport for s in _window(world, tick, days)]
    held = (t.held_up.get(c, {}).get(Asset(good), 0) for t in trips if t for c in crews)
    return round(sum(held) / len(trips), 2)


def _hungry(world: World, tick: int, days: int) -> float:
    """People a day who went without the staple for too long."""
    return round(fmean(s.hungry_npcs for s in _window(world, tick, days)), 2)


def _thefts(world: World, tick: int, account: str, days: int) -> float:
    """How often the people this guild (or the town) speaks for were stolen from."""
    return sum(t.speaks_for == account for s in _window(world, tick, days) for t in s.stolen)


def _landed(world: World, tick: int, good: str, days: int) -> float:
    """Units a day that wagons brought from other towns."""
    return round(fmean(s.landed[Asset(good)] for s in _window(world, tick, days)), 2)


def _share(world: World, tick: int, profession: str, what: str, days: int) -> float:
    values = []
    for s in _window(world, tick, days):
        counts = s.by_profession.get(Profession(profession))
        if counts and counts["count"]:
            values.append(counts[what] / counts["count"])
    return round(fmean(values), 3) if values else 0.0


def _institution(world: World, tick: int, inst_id: str, field_: str, days: int) -> float:
    """A line of an institution's books, added up over ``days``."""
    books = [s.institutions.get(inst_id) for s in _window(world, tick, days)]
    return sum(getattr(b, field_) for b in books if b is not None)


METRICS: dict[str, Callable[..., float]] = {
    "unfilled": lambda w, t, good: w.stats[t].market[Asset(good)].unfilled,
    "price": lambda w, t, good: round(w.stats[t].prices[Asset(good)], 2),
    "produced": _produced,
    "demand": _demand,
    "put_by": _put_by,
    "robbed": _robbed,
    "held_up": _held_up,
    "landed": _landed,
    "hungry": _hungry,
    "thefts": _thefts,
    # Best ``days``-day mean of output from ``since`` to the tick: whether a site ever recovered.
    "produced_peak": lambda w, t, good, days, since: max(
        (_produced(w, u, good, days) for u in range(int(since), t + 1)), default=0.0
    ),
    "share": _share,
    "institution": _institution,
    "site_factor": lambda w, t, site: w.modifiers.site_output(Site(site), t),
    "transport_factor": lambda w, t: w.modifiers.transport_capacity(t),
    # One shock's own factor on a day (1.0 when it is not active). Unlike site_factor, this
    # does not multiply in other shocks that overlap it.
    "shock_factor": lambda w, t, index: w.modifiers.factor_of(int(index), t),
}


def measure(world: World, key: tuple, tick: int) -> float:
    name, *args = key
    return METRICS[name](world, tick, *args)


def series(world: World, key: tuple, start: int = 0, end: int | None = None) -> dict[int, float]:
    """``measure(world, key, t)`` for each recorded day from ``start`` to ``end`` (inclusive,
    default the last recorded day), keyed by tick. Charts built from this agree with the chain
    by construction: they read the very numbers ``verify`` re-checks."""
    last = len(world.stats) - 1 if end is None else min(end, len(world.stats) - 1)
    return {t: measure(world, key, t) for t in range(max(start, 0), last + 1)}


def verify(world: World, contract: Contract) -> list[str]:
    """Recompute every measured evidence value and check the chain's structure.
    Returns a list of problems (empty when the provenance holds)."""
    return verify_chain(world, contract.provenance.chain, contract.created_tick)


def verify_chain(world: World, chain: tuple[Evidence, ...], decided: int) -> list[str]:
    """``verify`` for any evidence chain behind a decision made on tick ``decided``."""
    problems = []
    for i, ev in enumerate(chain):
        if ev.tick > decided:
            problems.append(f"#{i} {ev.kind} is dated after the contract")
        if any(j >= i for j in ev.caused_by):
            problems.append(f"#{i} {ev.kind} is caused by later evidence")
        for recorded, m in ((ev.value, ev.measure), (ev.baseline, ev.baseline_measure)):
            if m is not None:
                actual = measure(world, *m)
                if recorded is None or not math.isclose(
                    actual, recorded, rel_tol=1e-9, abs_tol=1e-9
                ):
                    problems.append(f"#{i} {ev.kind}: recorded {recorded}, measured {actual}")
    return problems


# --- rendering ----------------------------------------------------------------------------------


def _label(subject: str) -> str:
    kind, _, name = subject.partition(":")
    name = name.replace("_", " ")
    return {
        "site": f"The {name}",
        "market": f"Market for {name}",
        "production": f"{name.capitalize()} production",
        "profession": f"{name}s",
        "guild": f"{name.capitalize()} Guild",
        "sites": f"Sites ({name})",
        "road": "The road",
    }.get(kind, subject.capitalize() if subject == "town" else subject)


def _num(v: float) -> str:
    return f"{v:.0f}" if float(v).is_integer() else f"{v:.2f}"


def _pct(v: float | None) -> str:
    return f"{v * 100:.0f}%" if v is not None else "?"

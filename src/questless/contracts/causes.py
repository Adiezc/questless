# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""Causal walk: explain *why* a good is scarce, back to root causes.

Starting from the contract's good, each step asks the recorded statistics a concrete question:

- Did production of the good fall below its normal level?
  - Gathered goods: was the site hit by a shock? Did more producers than usual work without
    equipment (then: why is equipment scarce? recurse) or go hungry (then: why is food scarce?)
  - Crafted goods: was the site hit by a shock? Did more crafters than usual sit idle for lack
    of inputs? (recurse on inputs)
- Was transport capacity cut?
- Did word of a shortage make people hoard it, so that much of what buyers asked for was to put by?
- Did pirates carry much of it off on the way to market?
- In a realm, did less of it than usual come by road? (``questless.realm`` then asks its neighbours)
- Did the price spike?

Only facts that pass their threshold become evidence, every measured fact carries its metric key
so it can be re-verified, and the walk is bounded (depth, visited set). Along the way, a recent
contract for an upstream good becomes this contract's *parent*: the quest lineage.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any

from questless.config import ShockEffect
from questless.contracts.model import ContractKind
from questless.contracts.provenance import Evidence, measure
from questless.sim.entities import Profession, Role, Site
from questless.sim.ledger import Asset
from questless.sim.shocks import PRESSURE_KINDS

if TYPE_CHECKING:
    from questless.contracts.engine import Candidate
    from questless.contracts.model import Contract
    from questless.sim.theft import Stolen
    from questless.sim.world import World

LOOKBACK = 60  # days searched for shocks and parent contracts
BASELINE_DAYS = 30  # length of the "normal" window
RECENT_DAYS = 3  # length of the "now" window
DROP = 0.85  # production below this share of normal counts as a drop
SHARE_RISE = 0.15  # rise in a profession's idle/hungry/broken share that counts
PRICE_SPIKE = 1.25
PUT_BY = 0.2  # share of what buyers ask for that must be hoarding before word of it is a cause
ROBBED = 0.1  # share of what is made that must be carried off before raids are a cause
IMPORTED = 0.1  # share of what people get that must come by road before a fall in it is a cause
IMPORTS_FELL = "imports_fell"
MAX_DEPTH = 3
SHOCK_MARGIN = 7  # days a shock's effect can outlast it (stocks run down after it ends)
# A site's output counts as recovered from a shock once its 7-day mean is back above
# ``DROP`` x its pre-shock normal on any day after the shock ended. Until then the shock is
# still cited, however long ago it ended: the poverty trap after a mine disaster (broke miners
# can't buy tools, so ore stays low) is the shock's doing.
RECOVERY_DAYS = 7


@dataclass
class _Walk:
    world: World
    base_tick: int  # end of the "normal" window
    since: int  # first day of the shortage being explained
    chain: list[Evidence] = field(default_factory=list)
    visited: set[Asset] = field(default_factory=set)
    parent: str | None = None
    exclude_parent: tuple | None = None  # the contract's own need key: a repost is not a parent
    # id(shock) -> evidence index. By identity: two equal shocks are still two causes.
    shocks_seen: dict[int, int] = field(default_factory=dict)

    def add(self, ev: Evidence) -> int:
        self.chain.append(ev)
        return len(self.chain) - 1


def build_chain(
    world: World, cand: Candidate, extra: list[Evidence]
) -> tuple[list[Evidence], str | None]:
    """Root causes first, then the contract-level facts in ``extra`` (whose ``caused_by`` indexes
    are relative to ``extra`` and get shifted). Returns (chain, parent contract id)."""
    since = min(s.since for s in cand.needs)
    walk = _Walk(world, _base_tick(world, since), since, exclude_parent=cand.key)
    top: list[int] = []
    if cand.kind is ContractKind.TRANSPORT:
        top += _transport_shocks(walk)
        # Buyers going short is half of a haul quest.
        top += [*_robbed(walk, cand.good), *_hoarding(walk, cand.good)]
    elif walk.base_tick >= RECENT_DAYS:
        top += _explain_scarcity(walk, cand.good, depth=0)
        if (idx := _price_spike(walk, cand.good, top)) is not None:
            top = [idx]
    else:  # too early to know what is normal, but hoarding is counted without comparing
        top += [*_robbed(walk, cand.good), *_hoarding(walk, cand.good)]

    offset = len(walk.chain)
    for i, ev in enumerate(extra):
        caused = tuple(j + offset for j in ev.caused_by) or (tuple(top) if i == 0 else ())
        walk.chain.append(replace(ev, caused_by=caused))
    return walk.chain, walk.parent


def _base_tick(world: World, since: int) -> int:
    """End of the 'normal' window: the day before the need began, or before the earliest shock in
    the lookback window (or any older shock the economy hasn't recovered from) if that came first,
    so the baseline is not contaminated by the shock or its aftermath."""
    starts = [
        s.start
        for s in world.modifiers.shocks
        if s.start <= since
        and (world.tick - LOOKBACK <= s.start or _unrecovered(world, s, world.tick))
    ]
    return _in_full(world, min([since, *starts]) - 1)


def _in_full(world: World, tick: int) -> int:
    """The last day, up to ``tick``, that ends a "normal" window without days a town ran by habit
    (``questless.sim.quiet``): those say what the rule made, not what is usual there. Going back
    past them mustn't end in an older trouble, so it goes back past that too."""
    if not any(s.quiet for s in world.stats[max(tick - BASELINE_DAYS + 1, 0) : tick + 1]):
        return tick
    while tick >= 0:
        first = max(tick - BASELINE_DAYS + 1, 0)
        unusual = [t for t in range(first, tick + 1) if world.stats[t].quiet]
        unusual += [
            s.start
            for s in world.modifiers.shocks
            if s.effect is ShockEffect.SITE_OUTPUT and s.start <= tick and s.end > first
        ]
        if not unusual:
            break
        tick = min(unusual) - 1
    return tick


def _unrecovered(world: World, shock, tick: int) -> bool:
    """A site-output shock that has ended, was severe enough to count as a drop, and whose site's
    output hasn't been back to ``DROP`` x its pre-shock normal on any day since."""
    return _aftermath_good(world, shock, tick) is not None


def _aftermath_good(world: World, shock, tick: int) -> Asset | None:
    if (
        shock.effect is not ShockEffect.SITE_OUTPUT
        or shock.end > tick
        or shock.factor >= DROP
        or shock.start < 1
    ):
        return None
    for _, pc in sorted(world.config.professions.items()):
        if pc.site is not shock.site:
            continue
        for good in sorted({*pc.output, *pc.recipes}):
            normal = measure(
                world, ("produced", str(good), BASELINE_DAYS), _in_full(world, shock.start - 1)
            )
            peak = measure(world, _peak_key(good, shock), tick)
            if normal > 0 and peak < DROP * normal:
                return good
    return None


def _peak_key(good: Asset, shock) -> tuple:
    return ("produced_peak", str(good), RECOVERY_DAYS, shock.end)


def _explain_scarcity(walk: _Walk, good: Asset, depth: int) -> list[int]:
    """Evidence that less was made than usual, that it was robbed or that people hoarded it."""
    if depth > MAX_DEPTH or good in walk.visited:
        return []
    walk.visited.add(good)
    if depth > 0:
        _note_parent(walk, good)
    drop = _production_drop(walk, good, depth)
    drops = [drop] if drop is not None else []
    return [*drops, *_imports_fell(walk, good), *_robbed(walk, good), *_hoarding(walk, good)]


def _imports_fell(walk: _Walk, good: Asset) -> list[int]:
    """Less than usual brought by wagons, where they bring a real part of what people get. Not while
    plenty waits in the traders' yards: then the road isn't why people go without."""
    world = walk.world
    if world.config.traders is None:
        return []
    key, normal_key = ("landed", str(good), RECENT_DAYS), ("landed", str(good), BASELINE_DAYS)
    now, normal = measure(world, key, world.tick), measure(world, normal_key, walk.base_tick)
    made = measure(world, ("produced", str(good), BASELINE_DAYS), walk.base_tick)
    if not normal or normal < IMPORTED * (normal + made) or now >= DROP * normal:
        return []
    so_far = world.stats[: world.tick + 1]
    if sum(s.landed[good] - s.came_in[good] for s in so_far) >= normal:  # a usual day's, unsold
        return []
    return [
        walk.add(
            Evidence(
                world.tick,
                IMPORTS_FELL,
                f"market:{good}",
                "units_by_road_per_day",
                now,
                threshold=round(DROP * normal, 2),
                baseline=normal,
                measure=(key, world.tick),
                baseline_measure=(normal_key, walk.base_tick),
            )
        )
    ]


def scarcity(world: World, good: Asset, since: int, tick: int) -> list[Evidence]:
    """Why ``good`` was short on day ``tick``, for a shortage that began on day ``since``, from the
    world's records: what ``build_chain`` would have found that day. For a town whose neighbours
    went without because of it."""
    now, world.tick = world.tick, tick
    try:
        walk = _Walk(world, _base_tick(world, since), since)
        if walk.base_tick >= RECENT_DAYS:
            _explain_scarcity(walk, good, depth=0)
        return walk.chain
    finally:
        world.tick = now


def _production_drop(walk: _Walk, good: Asset, depth: int) -> int | None:
    world = walk.world
    key = ("produced", str(good), RECENT_DAYS)
    now = measure(world, key, world.tick)
    normal = measure(world, ("produced", str(good), BASELINE_DAYS), walk.base_tick)
    if normal <= 0 or now >= DROP * normal:
        return None

    causes: list[int] = []
    gatherers = [p for p, pc in world.config.professions.items() if good in pc.output]
    crafters = [p for p, pc in world.config.professions.items() if good in pc.recipes]
    for prof in gatherers:
        causes += _site_shocks(walk, prof)
        if world.config.professions[prof].site is not Site.MARKET:
            # Off-market producers pause when their goods cannot reach the market.
            causes += _transport_shocks(walk)
        pc = world.config.professions[prof]
        if pc.equipment is not None:
            idx = _share_rise(walk, prof, "broken", "equipment_shortage", pc.equipment, depth)
            causes += [idx] if idx is not None else []
        idx = _share_rise(walk, prof, "hungry", "hunger", world.config.needs.staple, depth)
        causes += [idx] if idx is not None else []
    for prof in crafters:
        causes += _site_shocks(walk, prof)
        inputs = sorted(
            {
                a
                for g, ins in world.config.professions[prof].recipes.items()
                if g == good
                for a in ins
            }
        )
        for upstream in inputs:
            idx = _share_rise(walk, prof, "idle", "input_shortage", upstream, depth)
            causes += [idx] if idx is not None else []

    return walk.add(
        Evidence(
            world.tick,
            "production_drop",
            f"production:{good}",
            "units_per_day",
            now,
            threshold=round(DROP * normal, 2),
            baseline=normal,
            caused_by=tuple(dict.fromkeys(causes)),  # two trades can share a cause
            measure=(key, world.tick),
            baseline_measure=(("produced", str(good), BASELINE_DAYS), walk.base_tick),
        )
    )


def _share_rise(
    walk: _Walk, prof: Profession, what: str, kind: str, upstream: Asset, depth: int
) -> int | None:
    world = walk.world
    now = measure(world, ("share", str(prof), what, RECENT_DAYS), world.tick)
    normal = measure(world, ("share", str(prof), what, BASELINE_DAYS), walk.base_tick)
    if now - normal < SHARE_RISE:
        return None
    upstream_causes = _explain_scarcity(walk, upstream, depth + 1)
    return walk.add(
        Evidence(
            world.tick,
            kind,
            f"profession:{prof}",
            f"share_{what}",
            now,
            threshold=round(normal + SHARE_RISE, 3),
            baseline=normal,
            caused_by=tuple(upstream_causes),
            measure=(("share", str(prof), what, RECENT_DAYS), world.tick),
            baseline_measure=(("share", str(prof), what, BASELINE_DAYS), walk.base_tick),
        )
    )


def _robbed(walk: _Walk, good: Asset) -> list[int]:
    """Pirates carrying the good off before it reached the market. What owners bought back doesn't
    count, because it got there."""
    world = walk.world
    key, made_key = ("robbed", str(good), RECENT_DAYS), ("produced", str(good), RECENT_DAYS)
    lost, made = measure(world, key, world.tick), measure(world, made_key, world.tick)
    if not lost or lost < ROBBED * made:
        return []
    return [
        walk.add(
            Evidence(
                world.tick,
                "robbed",
                f"market:{good}",
                "units_carried_off_per_day",
                lost,
                threshold=round(ROBBED * made, 2),
                baseline=made,
                measure=(key, world.tick),
                baseline_measure=(made_key, world.tick),
            )
        )
    ]


def raid_chain(
    world: World, good: Asset, since: int, crews: list[str], paid: Evidence
) -> list[Evidence]:
    """Why somebody pays to have ``good`` guarded: whether the town's guards are hungrier or worse
    armed than usual (and why), who robs the road, what it costs, then the decision to pay."""
    walk = _Walk(world, _base_tick(world, since), since)
    causes: list[int] = []
    for prof, pc in world.config.professions.items():
        if pc.role is not Role.GUARD or walk.base_tick < RECENT_DAYS:
            continue
        if not world.config.law.watch:  # guards here never keep raiders off, however fit they are
            continue
        found = [_share_rise(walk, prof, "hungry", "hunger", world.config.needs.staple, 0)]
        if pc.equipment is not None:
            found.append(_share_rise(walk, prof, "broken", "equipment_shortage", pc.equipment, 0))
        causes += [i for i in found if i is not None]
    for crew in crews:
        took = ("held_up", str(good), RECENT_DAYS, crew)
        causes.append(
            walk.add(
                Evidence(
                    world.tick,
                    "raiding",
                    world.institutions[crew].account,
                    str(good),
                    measure(world, took, world.tick),
                    measure=(took, world.tick),
                )
            )
        )
    key = ("held_up", str(good), RECENT_DAYS, *crews)
    made_key = ("produced", str(good), RECENT_DAYS)
    made = measure(world, made_key, world.tick)
    held_up = walk.add(
        Evidence(
            world.tick,
            "held_up",
            f"market:{good}",
            "units_held_up_per_day",
            measure(world, key, world.tick),
            threshold=round(ROBBED * made, 2),
            baseline=made,
            caused_by=tuple(causes),
            measure=(key, world.tick),
            baseline_measure=(made_key, world.tick),
        )
    )
    walk.add(replace(paid, caused_by=(held_up,)))
    return walk.chain


def theft_chain(
    world: World, theft: Stolen, days: int, enough: int, paid: Evidence
) -> list[Evidence]:
    """Why somebody pays to have a thief found: why the staple is short if it is, how many went
    hungry, and how often food was stolen from the people the payer speaks for."""
    staple = theft.good
    walk = _Walk(world, _base_tick(world, world.tick), world.tick)
    known = walk.base_tick >= RECENT_DAYS  # what is normal
    causes = _explain_scarcity(walk, staple, depth=0) if known else []
    key = ("hungry", RECENT_DAYS)
    normal = ("hungry", BASELINE_DAYS)
    hungry = walk.add(
        Evidence(
            world.tick,
            "many_hungry",
            "people",
            "people_a_day",
            measure(world, key, world.tick),
            baseline=measure(world, normal, walk.base_tick) if known else None,
            caused_by=tuple(causes),
            measure=(key, world.tick),
            baseline_measure=(normal, walk.base_tick) if known else None,
        )
    )
    stolen = ("thefts", theft.speaks_for, days)
    robbed = walk.add(
        Evidence(
            world.tick,
            "thefts",
            theft.speaks_for,
            str(staple),
            measure(world, stolen, world.tick),
            threshold=days,
            baseline=enough,
            caused_by=(hungry,),
            measure=(stolen, world.tick),
        )
    )
    walk.add(replace(paid, caused_by=(robbed,)))
    return walk.chain


def _hoarding(walk: _Walk, good: Asset) -> list[int]:
    """People asking for more of the good than they'd want if nobody had told them it would run
    short. The market counts that as it clears, so a rumour that changed nobody's bid is never
    blamed. Whether the word is true isn't judged here: if it is, output fell too, and that is
    evidence of its own."""
    world = walk.world
    rumours = _rumours(walk, good)
    if not rumours:
        return []
    # Days before anyone had heard say nothing about what the word did.
    days = min(RECENT_DAYS, world.tick - min(s.start for s in rumours) + 1)
    key, asked_key = ("put_by", str(good), days), ("demand", str(good), days)
    put_by = measure(world, key, world.tick)
    asked = measure(world, asked_key, world.tick)
    if put_by <= PUT_BY * asked:
        return []
    for shock in rumours:
        if id(shock) not in walk.shocks_seen:
            walk.shocks_seen[id(shock)] = walk.add(_shock_evidence(walk, shock))
    return [
        walk.add(
            Evidence(
                world.tick,
                "stocking_up",
                f"market:{good}",
                "units_put_by_per_day",
                put_by,
                threshold=round(PUT_BY * asked, 2),
                baseline=asked,
                caused_by=tuple(walk.shocks_seen[id(s)] for s in rumours),
                measure=(key, world.tick),
                baseline_measure=(asked_key, world.tick),
            )
        )
    ]


def _rumours(walk: _Walk, good: Asset) -> list:
    """Hoarding shocks that had people asking for more on one of the last few days, during the
    shortage. The market notes which ones people acted on, since some may have read in a newspaper
    that one isn't true. Once word dies down people sell what they put by, so
    an ended one explains nothing later. Most recent first."""
    world = walk.world
    first = max(walk.since, world.tick - RECENT_DAYS + 1)
    days = range(first, world.tick + 1)
    heeded = {i for t in days for i in world.stats[t].market[good].heeded}
    found = [world.modifiers.shocks[i] for i in sorted(heeded)]
    return sorted(found, key=lambda s: s.start, reverse=True)


def _cited_shocks(walk: _Walk, effect: ShockEffect, site: Site | None = None) -> list:
    """Shocks that can explain the shortage: they cut output (factor < 1), started in the lookback
    window and overlap the shortage, allowing ``SHOCK_MARGIN`` days for their effect to wear off.
    A road shock must also have held something up (``_road_was_short``).
    Most recent first, so the chain's first shock (the summary's root) is the latest cause."""
    tick = walk.world.tick
    found = [
        s
        for s in walk.world.modifiers.shocks
        if s.effect is effect
        and (site is None or s.site is site)
        and s.factor < 1
        and s.start <= tick
        and (
            (tick - LOOKBACK <= s.start and s.end + SHOCK_MARGIN > walk.since)
            or _unrecovered(walk.world, s, tick)
        )
        and (effect is not ShockEffect.TRANSPORT_CAPACITY or _road_was_short(walk.world, s))
    ]
    return sorted(found, key=lambda s: s.start, reverse=True)


def _road_was_short(world: World, shock) -> bool:
    """Whether goods were left waiting on any day of a road shock so far. If the reduced capacity
    still moved the whole backlog every day, the world is exactly the one without the shock, so
    it caused nothing."""
    days = world.stats[shock.start : min(shock.end, world.tick + 1)]
    return any(d.transport.backlog > d.transport.capacity for d in days if d.transport)


def _site_shocks(walk: _Walk, prof: Profession) -> list[int]:
    site = walk.world.config.professions[prof].site
    out = []
    for shock in _cited_shocks(walk, ShockEffect.SITE_OUTPUT, site):
        if id(shock) not in walk.shocks_seen:
            idx = walk.add(_shock_evidence(walk, shock))
            if shock.end + SHOCK_MARGIN <= walk.since:  # cited only because it never recovered
                idx = walk.add(_aftermath_evidence(walk, shock, idx))
            walk.shocks_seen[id(shock)] = idx
        out.append(walk.shocks_seen[id(shock)])
    return out


def _aftermath_evidence(walk: _Walk, shock, shock_idx: int) -> Evidence:
    """The site's best output since the shock ended, against its pre-shock normal: the
    re-measurable claim that the economy has not recovered."""
    world = walk.world
    good = _aftermath_good(world, shock, world.tick)
    assert good is not None  # only called for unrecovered shocks
    peak, normal_key = _peak_key(good, shock), ("produced", str(good), BASELINE_DAYS)
    normal_day = _in_full(world, shock.start - 1)
    normal = measure(world, normal_key, normal_day)
    return Evidence(
        world.tick,
        "shock_aftermath",
        f"production:{good}",
        "best_units_per_day_since",
        measure(world, peak, world.tick),
        threshold=round(DROP * normal, 2),
        baseline=normal,
        caused_by=(shock_idx,),
        measure=(peak, world.tick),
        baseline_measure=(normal_key, normal_day),
    )


def _transport_shocks(walk: _Walk) -> list[int]:
    out = []
    for shock in _cited_shocks(walk, ShockEffect.TRANSPORT_CAPACITY):
        if id(shock) not in walk.shocks_seen:  # one evidence item per shock, however reached
            walk.shocks_seen[id(shock)] = walk.add(_shock_evidence(walk, shock))
        out.append(walk.shocks_seen[id(shock)])
    return out


def _shock_evidence(walk: _Walk, shock) -> Evidence:
    # Report this shock's own factor. The site or transport factor would multiply in
    # any other shock active on the same day, so two overlapping shocks of 0.5 and 0.2 would
    # both read 0.10.
    subject, metric = "road:transport", f"{shock.name.lower().replace(' ', '_')}_factor"
    if shock.good is not None:
        subject, metric = f"market:{shock.good}", metric.removesuffix("_factor")
    elif shock.site:
        subject = f"site:{shock.site}"
    index = next(i for i, s in enumerate(walk.world.modifiers.shocks) if s is shock)
    own = ("shock_factor", str(index))
    return Evidence(
        shock.start,
        PRESSURE_KINDS.get(shock.source, "shock"),
        subject,
        metric,
        measure(walk.world, own, shock.start),
        baseline=1.0,
        measure=(own, shock.start),
    )


def _price_spike(walk: _Walk, good: Asset, causes: list[int]) -> int | None:
    world = walk.world
    key = ("price", str(good))
    now = measure(world, key, world.tick)
    before = measure(world, key, walk.base_tick)
    if now < PRICE_SPIKE * before:
        return None
    return walk.add(
        Evidence(
            world.tick,
            "price_spike",
            f"market:{good}",
            "price",
            now,
            threshold=round(PRICE_SPIKE * before, 2),
            baseline=before,
            caused_by=tuple(causes),
            measure=(key, world.tick),
            baseline_measure=(key, walk.base_tick),
        )
    )


def _note_parent(walk: _Walk, upstream: Asset) -> None:
    """The most recent contract for an upstream good becomes the parent (first found wins)."""
    if walk.parent is not None:
        return
    world = walk.world
    recent = [
        c
        for c in world.contracts.contracts.values()
        if c.good is upstream
        and world.tick - LOOKBACK <= c.created_tick < world.tick
        and c.dedup_key != walk.exclude_parent
    ]
    if recent:
        walk.parent = max(recent, key=lambda c: (c.created_tick, c.id)).id


def graph(world: World, contract: Contract) -> dict[str, Any]:
    """The contract's causal chain as a graph of plain JSON values (M55.0).

    Nodes are the chain's evidence, in chain order, with their rendered sentence and the measure
    keys ``verify()`` re-checks. Edges run from cause to effect, one per ``caused_by`` link, so a
    map (M15) or wiki page (M25) can draw the chain without knowing the engine's types."""
    names = world.display_names()
    chain = contract.provenance.chain
    nodes = [
        {
            "id": i,
            "tick": ev.tick,
            "kind": ev.kind,
            "subject": ev.subject,
            "metric": ev.metric,
            "value": ev.value,
            "threshold": ev.threshold,
            "baseline": ev.baseline,
            "text": ev.render(names),
            "measure": _jsonable(ev.measure),
            "baseline_measure": _jsonable(ev.baseline_measure),
        }
        for i, ev in enumerate(chain)
    ]
    edges = [{"from": j, "to": i} for i, ev in enumerate(chain) for j in ev.caused_by]
    return {
        "contract": contract.id,
        "good": str(contract.good),
        "parent": contract.provenance.parent_contract,
        "roots": [i for i, ev in enumerate(chain) if not ev.caused_by],
        "nodes": nodes,
        "edges": edges,
    }


def _jsonable(value: Any) -> Any:
    """Tuples (measure keys) become lists, so the graph survives a JSON round trip unchanged."""
    if isinstance(value, tuple | list):
        return [_jsonable(v) for v in value]
    return value

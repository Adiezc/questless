# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""The story desk: a storyteller adds pressure to a world without deciding what comes of it.

A world's ``[story]`` table publishes what a storyteller may do: a budget of points, and a list of
pressures such as a hard winter. Using one (the ``press`` action) starts an ordinary shock, so it
only changes how much a place produces, how much the roads carry, or how much of something people
try to keep because of what they heard. Coin, goods, prices, characters and
quests are out of the storyteller's reach, and nobody can change or withdraw a pressure once it
has begun. What follows is up to the world and its players.

The price of a pressure is worked out, not chosen: one point is one place at a standstill for one
day. Half a farm harvest lost for 20 days costs 10 points. The road counts once for every place
whose goods travel on it, and stopping the place the haulers work from stops the road too.
A rumour costs a point for each day's use of the good that people try to put by, but never more than
stopping everyone who makes it for as long as the rumour runs.

Every use is an entry in the action log, with the storyteller's reason, so a run with a storyteller
replays exactly like any other. A *story plan* is a file of such uses, kept apart from the world so
the same world can be played with another story or with none.
"""

from __future__ import annotations

import tomllib
from collections.abc import Mapping
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

from questless.config import (
    ConfigError,
    NeedsConfig,
    ProfessionConfig,
    ShockEffect,
    TraitRanges,
    _at_least,
    _check_hoarding,
    _enum,
    _good,
    _int_range,
    _keys,
    _name,
    _nonneg_int,
    _number,
    _one_of,
    _pos_int,
    usual_stock,
)
from questless.sim.entities import Profession, Role, Site
from questless.sim.ledger import Asset
from questless.sim.market import anyone_wants_more
from questless.sim.shocks import Shock

if TYPE_CHECKING:
    from questless.sim.world import World
    from questless.steering import Roll

LONGEST_REASON = 200  # characters
# Days. A rumour is priced by the hoard it asks for, but while it runs people also put money aside
# for that hoard and buy less of everything else, which the price leaves out.
LONGEST_RUMOUR = 20


@dataclass(frozen=True)
class Pressure:
    """Something a storyteller may do to this world, at full strength."""

    name: str  # "Hard winter": what quests and reports call it
    effect: ShockEffect
    # What is left of output or road capacity (above 1 is a boon). For hoarding, how many times
    # their usual stock people try to keep.
    factor: float
    days: tuple[int, int]  # shortest and longest it may last
    site: Site | None = None
    good: Asset | None = None  # what people hoard, for HOARDING


@dataclass(frozen=True)
class StoryConfig:
    budget: float  # points in hand on day 0
    refill: float  # points gained a day
    most_saved: float  # points never pile up past this
    at_once: int  # pressures that may run at the same time
    pressures: Mapping[str, Pressure]


@dataclass(frozen=True, slots=True)
class Pressed:
    """One use of a pressure, as recorded."""

    tick: int
    pressure: str
    days: int
    strength: float
    points: float
    why: str
    shock: int  # index in world.modifiers.shocks
    # Who decided on it, in a world that says who steers it (questless.steering).
    how: str | None = None
    by: str | None = None
    proposal: str | None = None
    roll: Roll | None = None


@dataclass(frozen=True)
class PlannedPress:
    day: int
    pressure: str
    days: int
    strength: float
    why: str
    check: Mapping[str, Any] | None = None  # a campaign's d20 check, as ``press`` takes it


@dataclass(frozen=True)
class StoryPlan:
    name: str
    presses: tuple[PlannedPress, ...]  # in day order
    by: str | None = None  # whose plan it is, for a world with [steering]


# --- reading ------------------------------------------------------------------------------------


def parse_story(
    table: Any,
    professions: Mapping[Profession, ProfessionConfig],
    sites: tuple[Site, ...],
    needs: NeedsConfig,
    goods: Mapping[Asset, Any],
    traits: TraitRanges,
) -> StoryConfig:
    _keys(
        table,
        "story",
        required={"budget", "pressures"},
        optional={"refill", "most_saved", "at_once"},
    )
    budget = _at_least(table["budget"], 0.0, "story.budget")
    raw = table["pressures"]
    if not isinstance(raw, Mapping) or not raw:
        raise ConfigError("story.pressures: expected a table with at least one entry")
    return StoryConfig(
        budget=budget,
        refill=_at_least(table.get("refill", 0.0), 0.0, "story.refill"),
        most_saved=_at_least(table.get("most_saved", budget), budget, "story.most_saved"),
        at_once=_pos_int(table.get("at_once", 1), "story.at_once"),
        pressures={
            _name(pid, "story.pressures"): _pressure(
                p, f"story.pressures.{pid}", professions, sites, needs, goods, traits
            )
            for pid, p in raw.items()
        },
    )


def _pressure(
    table: Any,
    where: str,
    professions: Mapping[Profession, ProfessionConfig],
    sites: tuple[Site, ...],
    needs: NeedsConfig,
    goods: Mapping[Asset, Any],
    traits: TraitRanges,
) -> Pressure:
    _keys(table, where, required={"name", "effect", "factor", "days"}, optional={"site", "good"})
    effect = _enum(ShockEffect, table["effect"], f"{where}.effect")
    factor = _at_least(table["factor"], 0.0, f"{where}.factor")
    if factor == 1:
        raise ConfigError(f"{where}.factor: 1 would change nothing")
    site = None
    if effect is ShockEffect.SITE_OUTPUT:
        if "site" not in table:
            raise ConfigError(f"{where}: site_output pressures need a site")
        site = Site(_one_of(table["site"], sites, f"{where}.site"))
        # A pressure nobody can feel would spend points and be reported as if it had mattered.
        if not any(
            pc.site is site
            and pc.count
            and (pc.output or pc.recipes or (pc.role is Role.HAULER and _road_sites(professions)))
            for pc in professions.values()
        ):
            raise ConfigError(f"{where}.site: nobody makes or hauls anything at {site}")
    elif effect is ShockEffect.HOARDING:
        if "site" in table:
            site = Site(_one_of(table["site"], sites, f"{where}.site"))  # refused just below
    elif "site" in table:
        raise ConfigError(f"{where}.site: a transport_capacity pressure affects every road")
    elif not _road_sites(professions):
        raise ConfigError(f"{where}: nothing in this world travels by road")
    pressure = Pressure(
        name=_text(table["name"], f"{where}.name", 60),
        effect=effect,
        factor=factor,
        days=_int_range(table["days"], f"{where}.days", 1),
        site=site,
        good=_good(table["good"], f"{where}.good", goods) if "good" in table else None,
    )
    _check_hoarding(pressure, where, professions, needs, traits)
    if pressure.good is not None and pressure.days[1] > LONGEST_RUMOUR:
        raise ConfigError(f"{where}.days: a rumour may last at most {LONGEST_RUMOUR} days")
    return pressure


def _text(value: Any, where: str, longest: int) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ConfigError(f"{where}: expected some text")
    if len(value) > longest or not value.isprintable():  # it is printed in reports
        raise ConfigError(f"{where}: one line of at most {longest} characters")
    return value.strip()


def story_dict(story: StoryConfig) -> dict[str, Any]:
    """The TOML-shaped table for ``story``, for saves."""
    pressures = {}
    for pid, p in story.pressures.items():
        d = {"name": p.name, "effect": str(p.effect), "factor": p.factor, "days": list(p.days)}
        if p.site is not None:
            d["site"] = str(p.site)
        if p.good is not None:
            d["good"] = str(p.good)
        pressures[pid] = d
    return {
        "budget": story.budget,
        "refill": story.refill,
        "most_saved": story.most_saved,
        "at_once": story.at_once,
        "pressures": pressures,
    }


def load_plan(path: str | Path) -> StoryPlan:
    """Read a story plan. It is checked against a world's rules only as it is played."""
    path = Path(path)
    with path.open("rb") as fh:
        try:
            data = tomllib.load(fh)
        except tomllib.TOMLDecodeError as exc:
            raise ConfigError(f"{path}: invalid TOML: {exc}") from exc
    try:
        return _plan(data)
    except ConfigError as exc:
        raise ConfigError(f"{path}: {exc}") from None


def _plan(data: Mapping[str, Any]) -> StoryPlan:
    _keys(data, "story plan", required={"name", "press"}, optional={"by"})
    if not isinstance(data["press"], list):
        raise ConfigError("press: expected an array of tables ([[press]])")
    presses = []
    for i, p in enumerate(data["press"]):
        where = f"press[{i}]"
        _keys(p, where, required={"day", "pressure", "days", "why"}, optional={"strength", "check"})
        presses.append(
            PlannedPress(
                day=_nonneg_int(p["day"], f"{where}.day"),
                pressure=_name(p["pressure"], f"{where}.pressure"),
                days=_pos_int(p["days"], f"{where}.days"),
                strength=_strength(p.get("strength", 1.0), f"{where}.strength"),
                why=_text(p["why"], f"{where}.why", LONGEST_REASON),
                check=p.get("check"),
            )
        )
    return StoryPlan(
        _text(data["name"], "name", 60),
        tuple(sorted(presses, key=lambda p: p.day)),
        by=_text(data["by"], "by", 60) if "by" in data else None,
    )


# --- the desk -----------------------------------------------------------------------------------


def check_request(
    world: World, pressure: Any, days: Any, strength: Any, why: Any
) -> tuple[Pressure, int, float, str]:
    """Hold a request against the published list. Raises ``ConfigError`` if it isn't on it."""
    story = world.config.story
    if story is None:
        raise ConfigError("this world has no story desk (its scenario needs a [story] table)")
    if not isinstance(pressure, str) or pressure not in story.pressures:
        raise ConfigError(f"{pressure!r} is not one of: {', '.join(sorted(story.pressures))}")
    p = story.pressures[pressure]
    days = _pos_int(days, "days")
    shortest, longest = p.days
    if not shortest <= days <= longest:
        raise ConfigError(f"{p.name} may last {shortest} to {longest} days")
    strength = _strength(strength, "strength")
    why = _text(why, "why", LONGEST_REASON)
    if cost(world, p, days, strength) <= 0:
        raise ConfigError("that is too weak to change anything")
    return p, days, strength, why


def press(
    world: World,
    pressure: str,
    days: int,
    why: str,
    strength: float = 1.0,
    *,
    by: str | None = None,
    proposal: str | None = None,
    check: Mapping[str, Any] | None = None,
) -> Pressed:
    """Start a pressure today. Raises ``ConfigError`` before changing anything when the world's
    ``[story]`` or ``[steering]`` rules don't allow it. ``check`` can only lower the strength, so
    the full price has to be in hand before the dice are rolled."""
    from questless.steering import authorise

    p, days, strength, why = check_request(world, pressure, days, strength, why)
    grant = authorise(world, pressure, days, strength, why, by=by, proposal=proposal, check=check)
    story = world.config.story
    assert story is not None  # check_request made sure
    running = [q for q in world.pressures if world.tick < q.tick + q.days]
    if any(q.pressure == pressure for q in running):  # together they'd pass its full strength
        raise ConfigError(f"{p.name} is already running")
    if len(running) >= story.at_once:
        raise ConfigError(f"{len(running)} already running, the most this world allows at once")
    points = cost(world, p, days, strength)
    if points > (left := balance(world)) + 1e-9:
        if grant.how == "anyone":  # a player is asking; the points left give away hidden lengths
            raise ConfigError("this world can't afford that today")
        raise ConfigError(f"that costs {points:g} points and {left:g} are left")
    if p.good is not None:  # asked before any roll, which may leave nothing of a rumour
        now = world.modifiers.hoarding(p.good, world.tick)  # another rumour may be running
        full = round(1 - strength * (1 - p.factor), 6)
        if not anyone_wants_more(world, p.good, full, than=now):
            raise ConfigError("that is too weak to change what anyone wants today")
    strength = grant.strength
    points = max(cost(world, p, days, strength), 0.01)  # softened, but never free
    factor = round(1 - strength * (1 - p.factor), 6)
    index = len(world.modifiers.shocks)
    end = world.tick + days
    world.modifiers.add(
        Shock(p.name, p.effect, world.tick, end, factor, p.site, grant.source, p.good)
    )
    pressed = Pressed(world.tick, pressure, days, strength, points, why, index)
    if world.config.steering is not None:
        pressed = replace(
            pressed, how=grant.how, by=grant.by, proposal=grant.proposal, roll=grant.roll
        )
    world.pressures.append(pressed)
    return pressed


def cost(world: World, p: Pressure, days: int, strength: float = 1.0) -> float:
    """Points: the share of output lost (or gained), times days, times the places affected. For
    hoarding, the days' use of the good that people try to put by, or ``days`` if that is less."""
    professions = world.config.professions
    if p.good is not None:
        shortest, longest = world.config.traits.stock_days
        kept, used = usual_stock(professions, world.config.needs, p.good, (shortest + longest) / 2)
        extra = strength * (p.factor - 1) * kept
        return round(min(extra / used, days) if used else float(days), 2)
    here = [pc for pc in professions.values() if pc.count and pc.site is p.site]
    places = int(any(pc.output or pc.recipes for pc in here))
    if p.effect is ShockEffect.TRANSPORT_CAPACITY or any(pc.role is Role.HAULER for pc in here):
        places += len(_road_sites(professions))
    return round(strength * abs(1 - p.factor) * days * places, 2)


def balance(world: World) -> float:
    """Points in hand today, worked out from the published rules and the recorded uses."""
    story = world.config.story
    if story is None:
        return 0.0
    points, day = story.budget, 0
    for used in world.pressures:
        points = min(points + story.refill * (used.tick - day), story.most_saved) - used.points
        day = used.tick
    return round(min(points + story.refill * (world.tick - day), story.most_saved), 2)


def public_record(world: World) -> list[dict[str, Any]]:
    """What everyone in the world may know: each pressure so far, who chose it and why. As with
    any shock, how long a running one will last isn't announced, and neither is its price, which
    would give that away."""
    out = []
    for used in world.pressures:
        shock = world.modifiers.shocks[used.shock]
        over = shock.end <= world.tick
        out.append(
            {
                "name": shock.name,
                "pressure": used.pressure,
                "started": used.tick,
                "ended": shock.end if over else None,
                "points": used.points if over else None,
                "why": used.why,
                "how": used.how,
                "by": used.by,
                "proposal": used.proposal,
                "roll": asdict(used.roll) if used.roll else None,
                "quests": quests_naming(world, used),
            }
        )
    return out


def quests_naming(world: World, used: Pressed) -> list[str]:
    """Ids of the quests whose evidence names this pressure."""
    from questless.audit import cited_shock_indexes

    contracts = world.contracts.contracts
    return [i for i in sorted(contracts) if used.shock in cited_shock_indexes(world, contracts[i])]


def _strength(value: Any, where: str) -> float:
    strength = _number(value, where)
    if not 0 < strength <= 1:
        raise ConfigError(f"{where}: must be above 0 and at most 1")
    return strength


def _road_sites(professions: Mapping[Profession, ProfessionConfig]) -> set[Site]:
    """Places whose goods have to be hauled to market."""
    return {
        pc.site
        for pc in professions.values()
        if pc.count and pc.output and pc.site is not Site.MARKET
    }

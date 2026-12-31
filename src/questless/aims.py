# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""What a law can aim at: something the world measures every day, and a figure to reach.

    {"measure": "hungry", "at_most": 0.05}
    {"measure": "price", "good": "food", "at_most": 4}

Every measure is a daily figure anyone in the world could check. A law is judged on the average of
its days, so nobody can pick the one good day.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from statistics import fmean
from typing import TYPE_CHECKING, Any

from questless.config import ConfigError, _fraction, _keys, _number
from questless.sim.ledger import Asset

if TYPE_CHECKING:
    from questless.sim.world import TickStats, World


def _unpaid(stats: TickStats, _: str | None) -> float:
    due = stats.wages_paid + stats.wages_unpaid
    return stats.wages_unpaid / due if due else 0.0


def _shortage(stats: TickStats, good: str | None) -> float:
    report = stats.market[Asset(good or "")]
    return report.unfilled / report.demand if report.demand else 0.0


# Name -> how it reads in a sentence, and the day's figure. The two in ``OF_A_GOOD`` need a good,
# and a price is in coin; everything else is a share.
MEASURES: dict[str, tuple[str, Callable[[TickStats, str | None], float]]] = {
    "hungry": ("people who are {hungry}", lambda s, _: s.hungry_npcs / _people(s)),
    "idle": ("people with no work", lambda s, _: s.idle_npcs / _people(s)),
    "unpaid_wages": ("wages of {guards} left unpaid", _unpaid),
    "richest_tenth": ("coin held by the richest tenth", lambda s, _: s.coin_top10_share),
    "price": ("price of {good}", lambda s, good: s.prices[Asset(good or "")]),
    "shortage": ("demand for {good} left unmet", _shortage),
}
OF_A_GOOD = frozenset({"price", "shortage"})


def _people(stats: TickStats) -> int:
    return sum(c["count"] for c in stats.by_profession.values()) or 1


@dataclass(frozen=True)
class Aim:
    measure: str  # one of MEASURES
    at_most: bool  # or at least
    target: float
    good: str | None = None


def parse_aim(world: World, value: Any) -> Aim:
    _keys(value, "aim", required={"measure"}, optional={"good", "at_most", "at_least"})
    measure = value["measure"]
    if not isinstance(measure, str) or measure not in MEASURES:
        raise ConfigError(f"aim.measure: {measure!r} is not one of: {', '.join(MEASURES)}")
    good = value.get("good")
    if measure in OF_A_GOOD:
        if not isinstance(good, str) or good not in world.goods:
            raise ConfigError(f"aim.good: {good!r} is not one of: {', '.join(world.goods)}")
    elif good is not None:
        raise ConfigError(f"aim.good: means nothing for {measure!r}")
    if ("at_most" in value) == ("at_least" in value):
        raise ConfigError("aim: give either at_most or at_least")
    which = "at_most" if "at_most" in value else "at_least"
    read = _number if measure == "price" else _fraction
    target = float(read(value[which], f"aim.{which}"))
    if target < 0:
        raise ConfigError(f"aim.{which}: must not be below 0")
    return Aim(measure, which == "at_most", target, good)


def aim_dict(aim: Aim) -> dict[str, Any]:
    """The table ``parse_aim`` reads."""
    good = {"good": aim.good} if aim.good else {}
    return {"measure": aim.measure, **good, "at_most" if aim.at_most else "at_least": aim.target}


def average(world: World, aim: Aim, first: int, end: int) -> float | None:
    """The mean of the measure from day ``first`` to the day before ``end``; ``None`` for no days.
    Rounded as it is shown, so the verdict always matches the figure people read."""
    days = world.stats[max(first, 0) : max(end, 0)]
    if not days:
        return None
    read = MEASURES[aim.measure][1]
    return round(fmean(read(s, aim.good) for s in days), 2 if aim.measure == "price" else 4)


def reached(aim: Aim, value: float) -> bool:
    return value <= aim.target if aim.at_most else value >= aim.target


def named(world: World, aim: Aim) -> str:
    """The measure in this world's own words."""
    labels = world.config.labels
    return MEASURES[aim.measure][0].format(
        good=(aim.good or "").replace("_", " "), hungry=labels.hungry, guards=labels.guards
    )


def figure(aim: Aim, value: float) -> str:
    return f"{value:g} coin" if aim.measure == "price" else f"{value * 100:.12g}%"


def in_words(world: World, aim: Aim) -> str:
    which = "most" if aim.at_most else "least"
    return f"{named(world, aim)} at {which} {figure(aim, aim.target)}"

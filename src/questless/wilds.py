# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""The wilds of a realm: thousands of towns that are only made when somebody gets near
(docs/REALMS.md, "The wilds").

``lay_out`` decides from the realm's seed what each town is called, what kind it is and where its
roads lead. That is quick and always gives the same answer, so a save keeps only the settings.
The towns themselves are made by ``questless.realm``.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from dataclasses import dataclass
from itertools import accumulate
from math import isqrt
from random import Random

from questless.config import ScenarioConfig
from questless.sim.rng import once

MOST = 100_000  # towns in the wilds
STARTS = (
    "Alder", "Amber", "Ash", "Black", "Bright", "Broad", "Cold", "Crow", "Deep", "Dun", "East",
    "Elder", "Elm", "Fair", "Far", "Fox", "Gold", "Green", "Grey", "Hart", "Hazel", "High",
    "Hollow", "Iron", "Kings", "Lang", "Little", "Long", "Low", "Mill", "Moss", "North", "Oak",
    "Old", "Raven", "Red", "Rook", "Salt", "Silver", "South", "Stone", "Swan", "Thorn", "West",
    "White", "Wild", "Winter", "Wolf",
)  # fmt: skip
ENDS = (
    "barrow", "bridge", "brook", "burn", "bury", "cliff", "combe", "cross", "dale", "fell",
    "field", "ford", "gate", "grove", "ham", "haven", "hill", "hold", "holm", "hurst", "lea",
    "march", "mere", "moor", "mouth", "port", "reach", "ridge", "shaw", "stead", "strand",
    "ton", "vale", "wall", "water", "well", "wick", "wood", "worth", "yard",
)  # fmt: skip


@dataclass(frozen=True)
class KindConfig:
    """One kind of town that the wilds can hold."""

    world: ScenarioConfig
    share: int = 1  # how common it is beside the other kinds


@dataclass(frozen=True)
class WildsConfig:
    """``[wilds]``: towns beyond the ones the file lists, laid out from the realm's seed."""

    towns: int
    beside: str  # the listed town from which a road leads into the wilds
    kinds: Mapping[str, KindConfig]
    days: tuple[int, int] = (1, 3)  # the shortest and the longest road
    carries: int = 60
    loops: float = 0.4  # how often a town has a second way towards the middle
    starts: tuple[str, ...] = STARTS  # a town's name is a start and an end
    ends: tuple[str, ...] = ENDS


@dataclass(frozen=True, slots=True)
class Place:
    id: str
    name: str
    kind: str


Road = tuple[str, str, int]  # from, to, days


def lay_out(
    wilds: WildsConfig, seed: int, taken: Collection[str]
) -> tuple[list[Place], list[Road]]:
    """Every town of the wilds and every road, nearest the middle first. Towns stand on a grid, and
    each has a road towards the middle, so all can be reached. ``taken`` are ids already used.

    Each town takes the same number of rolls, so a realm with more towns has the same ones near the
    middle. Only ``random()`` is used, which gives the same numbers in every version of Python."""
    rng = once(seed, "wilds")
    kinds = list(wilds.kinds)
    upto = list(accumulate(wilds.kinds[k].share for k in kinds))
    used = set(taken)
    times: dict[str, int] = {}
    at: dict[tuple[int, int], str] = {}
    places: list[Place] = []
    roads: list[Road] = []
    for x, y in _cells(wilds.towns):
        start, end = _pick(rng, wilds.starts), _pick(rng, wilds.ends)
        drawn = rng.random() * upto[-1]
        kind = next(k for k, most in zip(kinds, upto, strict=True) if drawn < most)
        name, town_id = _new_name(f"{start}{end}", used, times)
        at[x, y] = town_id
        places.append(Place(town_id, name, kind))
        inward = [(x - _sign(x), y)] * (x != 0) + [(x, y - _sign(y))] * (y != 0)
        side, again, *lengths = (rng.random() for _ in range(4))
        if len(inward) == 2 and side < 0.5:
            inward.reverse()
        if again >= wilds.loops:
            inward = inward[:1]
        low, high = wilds.days
        days = [low + int(roll * (high - low + 1)) for roll in lengths]
        if not inward:  # the middle
            roads.append((wilds.beside, town_id, days[0]))
        roads += [(at[cell], town_id, d) for cell, d in zip(inward, days, strict=False)]
    return places, roads


def _cells(n: int) -> list[tuple[int, int]]:
    """The ``n`` cells of a grid nearest its middle, each after its neighbours further in."""
    far = (isqrt(max(n - 1, 0)) + 1) // 2
    span = range(-far, far + 1)
    cells = [(x, y) for x in span for y in span]
    cells.sort(key=lambda c: (max(abs(c[0]), abs(c[1])), min(abs(c[0]), abs(c[1])), c))
    return cells[:n]


def _sign(n: int) -> int:
    return (n > 0) - (n < 0)


def _pick(rng: Random, words: tuple[str, ...]) -> str:
    return words[int(rng.random() * len(words))]


def _new_name(name: str, used: set[str], times: dict[str, int]) -> tuple[str, str]:
    """The name and an id made of it, with a number if there is such a town already."""
    base = name.lower().replace(" ", "_").replace("-", "_").replace("'", "")
    while True:
        times[base] = n = times.get(base, 0) + 1
        town_id = base if n == 1 else f"{base}_{n}"
        if town_id not in used:
            used.add(town_id)
            return (name if n == 1 else f"{name} {n}"), town_id

# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""Economic shocks as time-bounded multipliers. Shocks never move goods or coin themselves; they
only change rates (site output, transport capacity) or how much stock people try to keep
(hoarding), so every effect flows through the ledger."""

from __future__ import annotations

from dataclasses import asdict, dataclass

from questless.config import ShockConfig, ShockEffect
from questless.sim.entities import Site
from questless.sim.ledger import Asset

# The source of a shock started from the story desk, by who decided on it (questless.steering).
STORYTELLER = "storyteller"
VOTE = "vote"
ANYONE = "anyone"
CHANCE = "chance"
# What a quest's evidence calls each.
PRESSURE_KINDS = {
    STORYTELLER: "pressure",
    VOTE: "pressure_vote",
    ANYONE: "pressure_anyone",
    CHANCE: "pressure_chance",
}
ROOT_KINDS = frozenset({"shock", *PRESSURE_KINDS.values()})


@dataclass(frozen=True, slots=True)
class Shock:
    name: str
    effect: ShockEffect
    start: int
    end: int  # exclusive
    factor: float
    site: Site | None = None
    source: str = "scenario"  # "scenario" | "user" | one of PRESSURE_KINDS
    good: Asset | None = None  # what people hoard, for HOARDING

    def active(self, tick: int) -> bool:
        return self.start <= tick < self.end

    @classmethod
    def from_config(cls, cfg: ShockConfig) -> Shock:
        return cls(
            cfg.name,
            cfg.effect,
            cfg.start,
            cfg.start + cfg.duration,
            cfg.factor,
            cfg.site,
            good=cfg.good,
        )


class Modifiers:
    def __init__(self, shocks: list[Shock] | None = None) -> None:
        self.shocks: list[Shock] = list(shocks or [])

    def add(self, shock: Shock) -> None:
        self.shocks.append(shock)

    def active(self, tick: int) -> list[Shock]:
        return [s for s in self.shocks if s.active(tick)]

    def factor_of(self, index: int, tick: int) -> float:
        """The factor of the ``index``-th shock on ``tick``, or 1.0 when it is not active."""
        shock = self.shocks[index]
        return shock.factor if shock.active(tick) else 1.0

    def site_output(self, site: Site, tick: int) -> float:
        factor = 1.0
        for s in self.active(tick):
            if s.effect is ShockEffect.SITE_OUTPUT and s.site is site:
                factor *= s.factor
        return factor

    def transport_capacity(self, tick: int) -> float:
        factor = 1.0
        for s in self.active(tick):
            if s.effect is ShockEffect.TRANSPORT_CAPACITY:
                factor *= s.factor
        return factor

    def hoarding(self, good: Asset, tick: int) -> float:
        """How many times their usual stock of ``good`` people try to keep. Two rumours about the
        same good don't add up: people act on the stronger one."""
        return max(
            (
                s.factor
                for s in self.shocks
                if s.effect is ShockEffect.HOARDING and s.good == good and s.active(tick)
            ),
            default=1.0,
        )

    def state(self) -> list[dict]:
        return [
            {
                k: str(v) if v is not None else None
                for k, v in asdict(s).items()
                if k != "good" or v is not None  # only hoarding has one
            }
            for s in self.shocks
        ]

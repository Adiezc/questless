# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""``[quests]``: jobs beyond bringing and hauling goods, for worlds that ask for them. A world
without the table has only those two, and stays exactly as it was. Guide: docs/QUESTS.md."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict, dataclass
from typing import Any


@dataclass(frozen=True)
class GuardTerms:
    """Walk with the wagons and keep robbers off them (``questless.contracts.guarding``)."""

    days: int = 7  # one job asks for as many units as are held up in this many days
    pay: float = 0.6  # share of what the goods kept safe are worth
    hands: int = 5  # most armed hands one player can lead
    hold: int = 5  # units one hand can keep safe in a day


@dataclass(frozen=True)
class QuestsConfig:
    guard: GuardTerms | None = None


def parse_quests(table: Any) -> QuestsConfig:
    from questless.config import ConfigError, _at_least, _keys, _pos_int

    _keys(table, "quests", required=set(), optional={"guard"})
    if not table:
        raise ConfigError("quests: say which kinds this world has, such as [quests.guard]")
    v = _filled(table["guard"], "quests.guard", GuardTerms())
    pay = _at_least(v["pay"], 0.0, "quests.guard.pay")
    if not 0 < pay <= 1:
        raise ConfigError("quests.guard.pay: must be above 0 and at most 1")
    counts = {k: _pos_int(v[k], f"quests.guard.{k}") for k in ("days", "hands", "hold")}
    for key, most in (("days", 30), ("hands", 50), ("hold", 1000)):
        if counts[key] > most:
            raise ConfigError(f"quests.guard.{key}: must be at most {most}")
    return QuestsConfig(guard=GuardTerms(pay=pay, **counts))


def _filled(table: Any, where: str, usual: Any) -> dict[str, Any]:
    from questless.config import _keys

    known = asdict(usual)
    _keys(table, where, required=set(), optional=set(known))
    return {**known, **table}


def quests_dict(quests: QuestsConfig) -> Mapping[str, Any]:
    return {kind: terms for kind, terms in asdict(quests).items() if terms is not None}

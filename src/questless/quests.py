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
class InvestigateTerms:
    """Find out who stole (``questless.contracts.cases``). Needs a world with ``[theft]``."""

    coin: int = 100  # paid for the right name, before what the leads take off
    fade: float = 0.15  # share of it that each lead followed takes off
    thefts: int = 2  # one is posted once people were robbed this often...
    days: int = 7  # ...in this many days
    suspects: int = 3  # fewest suspects there must be


@dataclass(frozen=True)
class TruceTerms:
    """Get robbers and the robbed to agree on a toll (``questless.contracts.truces``)."""

    days: int = 14  # how long a truce lasts, if nothing breaks it
    coin: int = 250  # most that a go-between is paid
    share: float = 0.5  # of what the truce saved the owners, up to that
    sure: float = 0.6  # share of what it makes by robbing that a crew would take without a fight
    rounds: int = 4  # proposals before the talks fail


@dataclass(frozen=True)
class QuestsConfig:
    guard: GuardTerms | None = None
    investigate: InvestigateTerms | None = None
    truce: TruceTerms | None = None


def parse_quests(table: Any) -> QuestsConfig:
    from questless.config import ConfigError, _keys

    kinds = {"guard": _guard, "investigate": _investigate, "truce": _truce}
    _keys(table, "quests", required=set(), optional=set(kinds))
    if not table:
        raise ConfigError("quests: say which kinds this world has, such as [quests.guard]")
    chosen: dict[str, Any] = {kind: kinds[kind](terms) for kind, terms in table.items()}
    return QuestsConfig(**chosen)


def _guard(table: Any) -> GuardTerms:
    from questless.config import ConfigError, _at_least

    v = _filled(table, "quests.guard", GuardTerms())
    pay = _at_least(v["pay"], 0.0, "quests.guard.pay")
    if not 0 < pay <= 1:
        raise ConfigError("quests.guard.pay: must be above 0 and at most 1")
    return GuardTerms(pay=pay, **_counts(v, "quests.guard", days=30, hands=50, hold=1000))


def _investigate(table: Any) -> InvestigateTerms:
    from questless.config import ConfigError, _at_least

    v = _filled(table, "quests.investigate", InvestigateTerms())
    fade = _at_least(v["fade"], 0.0, "quests.investigate.fade")
    if fade >= 0.2:  # there are five leads
        raise ConfigError("quests.investigate.fade: must be below 0.2, or five leads leave no pay")
    counts = _counts(v, "quests.investigate", coin=1_000_000, thefts=100, days=30, suspects=1000)
    if counts["suspects"] < 2:
        raise ConfigError("quests.investigate.suspects: must be at least 2")
    return InvestigateTerms(fade=fade, **counts)


def _truce(table: Any) -> TruceTerms:
    from questless.config import ConfigError, _fraction

    v = _filled(table, "quests.truce", TruceTerms())
    shares = {k: _fraction(v[k], f"quests.truce.{k}") for k in ("share", "sure")}
    for key, value in shares.items():
        if not value:
            raise ConfigError(f"quests.truce.{key}: must be above 0")
    counts = _counts(v, "quests.truce", days=100, coin=1_000_000, rounds=10)
    return TruceTerms(share=shares["share"], sure=shares["sure"], **counts)


def _counts(values: Mapping[str, Any], where: str, **most: int) -> dict[str, int]:
    from questless.config import ConfigError, _pos_int

    counts = {k: _pos_int(values[k], f"{where}.{k}") for k in most}
    for key, limit in most.items():
        if counts[key] > limit:
            raise ConfigError(f"{where}.{key}: must be at most {limit:,}")
    return counts


def _filled(table: Any, where: str, usual: Any) -> dict[str, Any]:
    from questless.config import _keys

    known = asdict(usual)
    _keys(table, where, required=set(), optional=set(known))
    return {**known, **table}


def quests_dict(quests: QuestsConfig) -> Mapping[str, Any]:
    return {kind: terms for kind, terms in asdict(quests).items() if terms is not None}

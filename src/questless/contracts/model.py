# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""Contract data model."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import TYPE_CHECKING

from questless.contracts.provenance import Evidence, Provenance
from questless.sim.ledger import Asset

if TYPE_CHECKING:
    from questless.contracts.cases import Case
    from questless.contracts.truces import Talks


class ContractKind(StrEnum):
    PROCUREMENT = "procurement"  # an NPC needs goods delivered
    GUILD_SUPPLY = "guild_supply"  # a guild pools members' needs into one contract
    TOWN_SUPPLY = "town_supply"  # the town pools its guards' needs into one contract
    TRANSPORT = "transport"  # goods stuck at production sites must be hauled to market
    GUARD = "guard"  # keep robbers off goods on their way to market (contracts/guarding.py)
    INVESTIGATE = "investigate"  # find out who stole (contracts/cases.py)
    TRUCE = "truce"  # get robbers and the robbed to agree on a toll (contracts/truces.py)

    @property
    def sort(self) -> str:
        """Which kind of help it is: quests that ask for goods to be brought are all one sort."""
        return "supply" if self in SUPPLIES else str(self)


SUPPLIES = frozenset(
    {ContractKind.PROCUREMENT, ContractKind.GUILD_SUPPLY, ContractKind.TOWN_SUPPLY}
)
MOVES_GOODS = SUPPLIES | {ContractKind.TRANSPORT}


class Status(StrEnum):
    OPEN = "open"
    ACCEPTED = "accepted"
    FULFILLED = "fulfilled"
    EXPIRED = "expired"
    CANCELLED = "cancelled"


LIVE = (Status.OPEN, Status.ACCEPTED)


@dataclass(slots=True)
class Contract:
    id: str  # "C-0007", sequential
    kind: ContractKind
    requester: str  # account the contract is for: npc id, "guild:<id>" or "town"
    funder: str  # account whose coin is in escrow
    good: Asset
    qty: int
    # Who receives the goods: {npc_id: qty}. For transport, whose goods get hauled,
    # for a guard job or a truce, whose goods are at risk, and for an investigation, who was robbed.
    beneficiaries: dict[str, int]
    reward: int  # coin held in escrow while live
    rep_reward: int
    created_tick: int
    deadline_tick: int
    dedup_key: tuple[str, str, str]  # (requester, kind, good)
    provenance: Provenance
    reason: str  # one line rendered from provenance
    status: Status = Status.OPEN
    accepted_by: str | None = None
    closed_tick: int | None = None
    parent_id: str | None = None
    outcome: dict = field(default_factory=dict)  # filled in after resolution (M6/M7)
    progress: dict = field(default_factory=dict)  # of a job that takes days, such as guarding

    @property
    def live(self) -> bool:
        return self.status in LIVE


@dataclass(slots=True)
class Offer:
    """A job beyond bringing or hauling goods, worked out and priced, for the board to post."""

    kind: ContractKind
    requester: str
    funder: str
    good: Asset
    qty: int
    beneficiaries: dict[str, int]
    reward: int  # 0 when nobody can pay
    rep_reward: int
    chain: list[Evidence]
    reason: str
    progress: dict = field(default_factory=dict)  # as the job begins
    case: Case | None = None  # what lies behind an investigation
    talks: Talks | None = None  # and behind a truce

    @property
    def key(self) -> tuple[str, str, str]:
        return (self.requester, str(self.kind), str(self.good))

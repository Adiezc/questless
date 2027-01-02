# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""Entity data models. Holdings (coin, goods) live in the Ledger, keyed by ``account``."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from enum import StrEnum
from typing import ClassVar

from questless.sim.ids import Id
from questless.sim.ledger import Asset

HISTORY_DAYS = 30

# Fixed system accounts.
TOWN = "town"
ESCROW = "escrow"
PLAYER = "player"  # the only one in a solo world; "player:<id>" in a shared one
NEWCOMERS = "newcomers"  # a shared world's starting coin for people who haven't joined yet
OUTSIDE = "outside"  # the world beyond the map: source of caravan imports, sink for their coin
MARKET = "market"  # clearing account; always empty between trades
IN_TRANSIT = "in_transit"  # caravan goods paid for but not yet arrived


class Profession(Id):
    """A trade the scenario declares in ``[professions]``. What it does comes from its config
    (output, recipes, ``role``), never from its name. The constants are shorthand for the fantasy
    scenarios, used by tests and scripts."""

    FARMER: ClassVar[Profession]
    MINER: ClassVar[Profession]
    BLACKSMITH: ClassVar[Profession]
    MERCHANT: ClassVar[Profession]
    GUARD: ClassVar[Profession]


Profession.FARMER = Profession("farmer")
Profession.MINER = Profession("miner")
Profession.BLACKSMITH = Profession("blacksmith")
Profession.MERCHANT = Profession("merchant")
Profession.GUARD = Profession("guard")


class Role(StrEnum):
    """What a profession does for the settlement, beyond any goods it makes."""

    WORKER = "worker"  # lives by what it produces
    HAULER = "hauler"  # moves goods from the sites to the market, for a fee
    GUARD = "guard"  # paid a daily wage by the town


class Site(Id):
    """Where a profession works. ``MARKET`` is in every world: goods are traded there. The rest
    are named by the scenario; the other constants are shorthand for the fantasy scenarios."""

    MARKET: ClassVar[Site]
    MINE: ClassVar[Site]
    FARMS: ClassVar[Site]


Site.MARKET = Site("market")
Site.MINE = Site("mine")
Site.FARMS = Site("farms")


class NPCState(StrEnum):
    WORKING = "working"
    IDLE_NO_INPUT = "idle_no_input"
    IDLE_NO_DEMAND = "idle_no_demand"  # holding too much unsold output to keep producing
    HUNGRY = "hungry"
    WAITING_ON_CONTRACT = "waiting_on_contract"


def guild_account(guild_id: str) -> str:
    return f"guild:{guild_id}"


def institution_account(institution_id: str) -> str:
    return f"institution:{institution_id}"


def trader_account(house: str) -> str:
    return f"trader:{house}"


@dataclass(frozen=True, slots=True)
class Traits:
    skill: float  # production multiplier
    thrift: float  # 0..1, share of wallet held back as cash reserve
    stock_days: int  # days of inputs/food an NPC tries to keep on hand
    patience: int  # days a need may stay unmet before the NPC escalates it


@dataclass(slots=True)
class DailyRecord:
    tick: int
    produced: dict[Asset, int] = field(default_factory=dict)
    consumed: dict[Asset, int] = field(default_factory=dict)
    bought: dict[Asset, int] = field(default_factory=dict)
    sold: dict[Asset, int] = field(default_factory=dict)
    unmet: dict[Asset, int] = field(default_factory=dict)  # needed today but not on hand
    unfilled: dict[Asset, int] = field(default_factory=dict)  # bid at market, no supply
    unaffordable: dict[Asset, int] = field(default_factory=dict)  # wanted, could not pay
    idle: bool = False  # could not work at all for lack of inputs
    slack: bool = False  # held back some production because output is piling up unsold


@dataclass(slots=True)
class NPC:
    id: str  # also the ledger account id, e.g. "npc_042"
    name: str
    profession: Profession
    site: Site
    traits: Traits
    guild_id: str | None = None
    tool_condition: float = 1.0  # tools for workers, weapons for guards
    hunger: int = 0
    state: NPCState = NPCState.WORKING
    # Fractional production carried to the next day, so integer goods stay unbiased.
    carry: dict[str, float] = field(default_factory=dict)
    # Consecutive days each good has been needed but not obtained.
    unmet_streak: dict[Asset, int] = field(default_factory=dict)
    history: deque[DailyRecord] = field(default_factory=lambda: deque(maxlen=HISTORY_DAYS))

    @property
    def account(self) -> str:
        """Goods and coin the NPC holds at the market (and personal items such as food, tools)."""
        return self.id

    @property
    def site_account(self) -> str:
        """Where production lands. Off-market output waits here until transported."""
        return self.id if self.site is Site.MARKET else f"{self.id}@{self.site}"


@dataclass(frozen=True, slots=True)
class GuildPolicy:
    emergency_threshold: float  # share of members sharing a need that triggers a guild contract
    max_contract_share: float  # max share of treasury one contract may escrow
    reward_premium: float  # multiplier over market value for guild-funded contracts
    relief_days: int  # food a broke member is topped up to, in days (0 disables relief)
    max_daily_relief_share: float  # cap on total relief per day, as a share of treasury
    reserve: int  # coin relief may never touch; kept for emergencies and contracts
    max_treasury: int | None = None  # coin above this pays the town upkeep levy (None: exempt)
    # Working-capital loans for broke crafters (VALIDATION.md D3). A member's debt may reach
    # ``loan_limit`` coin (0, the default, disables loans); it repays ``loan_repay_share`` of each
    # day's gain.
    loan_limit: int = 0
    loan_repay_share: float = 0.5


@dataclass(slots=True)
class Guild:
    id: str
    name: str
    policy: GuildPolicy
    dues_rate: float
    members: list[str] = field(default_factory=list)  # NPC ids, sorted
    reputation: dict[str, int] = field(default_factory=dict)  # player id -> -100..100
    rival: str | None = None
    # Only for a guild a player founded (sim/founded.py). The world's own guilds take their
    # trades from the scenario and never close.
    founder: str | None = None
    professions: tuple[Profession, ...] = ()
    is_open: bool = True
    put_in: int = 0  # coin the founder paid to start it
    dues_paid: int = 0  # by all members, ever
    joined: int = 0
    left: int = 0
    heirs: list[str] = field(default_factory=list)  # members when it closed

    @property
    def account(self) -> str:
        return guild_account(self.id)

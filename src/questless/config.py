# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""Scenario configuration: TOML file -> validated, typed, immutable config.

Every tuning value lives in ``scenarios/*.toml``. Unknown keys are rejected so a typo in a scenario
fails loudly instead of silently falling back to a default.
"""

from __future__ import annotations

import math
import re
import tomllib
import unicodedata
from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass, field, fields
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

from questless.sim.entities import GuildPolicy, Profession, Role, Site
from questless.sim.ledger import GOODS, Asset

if TYPE_CHECKING:
    from questless.charter import Charter, CharteringConfig
    from questless.promise import PromiseConfig
    from questless.quests import QuestsConfig
    from questless.sim.port import PortConfig
    from questless.sim.theft import TheftConfig
    from questless.steering import SteeringConfig
    from questless.story import StoryConfig


class ConfigError(ValueError):
    pass


IntRange = tuple[int, int]
FloatRange = tuple[float, float]


@dataclass(frozen=True)
class GoodConfig:
    base_price: int
    price_floor: float  # multiple of base_price
    price_ceiling: float


@dataclass(frozen=True)
class ProfessionConfig:
    count: int
    site: Site
    wallet: IntRange
    inventory: Mapping[Asset, int]
    tool_condition: FloatRange
    equipment: Asset | None  # good that wears out and must be replaced (tools / weapons)
    wear: float  # equipment condition lost per working day
    no_tool_factor: float  # productivity multiplier while equipment is broken
    output: Mapping[Asset, float]  # gatherers: base units per day
    crafts_per_day: int  # crafters: base crafts per day
    recipes: Mapping[Asset, Mapping[Asset, int]]  # crafted good -> inputs for one unit
    role: Role = Role.WORKER


@dataclass(frozen=True)
class NeedsConfig:
    food_per_day: int  # units of ``staple`` eaten (or breathed, or drunk) per NPC per day
    equipment_threshold: float  # replace equipment when condition drops below this
    hungry_after: int  # days without food before productivity drops
    hungry_productivity: float
    max_unsold_days: int  # producers pause once this many days of output sit unsold
    # Spread max_unsold_days by up to this many days either way, fixed per NPC and seed, so
    # producers of a good don't all pause on the same day. 0 (the default) keeps them in step.
    unsold_jitter_days: int = 0
    staple: Asset = Asset.FOOD  # the good everyone needs daily; going without is "hunger"


class ShockEffect(StrEnum):
    SITE_OUTPUT = "site_output"
    TRANSPORT_CAPACITY = "transport_capacity"
    HOARDING = "hoarding"  # people try to keep ``factor`` times their usual stock of a good


MOST_HOARDED = 10.0  # the largest ``factor`` a hoarding shock may have


@dataclass(frozen=True)
class ShockConfig:
    name: str
    effect: ShockEffect
    start: int
    duration: int
    factor: float
    site: Site | None = None
    good: Asset | None = None  # what people hoard, for HOARDING


@dataclass(frozen=True)
class TraitRanges:
    skill: FloatRange
    thrift: FloatRange
    stock_days: IntRange
    patience: IntRange


@dataclass(frozen=True)
class GuildConfig:
    name: str
    professions: tuple[Profession, ...]
    treasury: int
    dues_rate: float
    policy: GuildPolicy


@dataclass(frozen=True)
class MarketConfig:
    price_adjustment: float  # max daily relative price change (alpha)
    target_cover_days: float  # stock-to-demand ratio at which prices hold steady
    stock_weight: float  # weight of the stock (cover) term vs the flow term in price changes
    effort: FloatRange  # gatherer effort multiplier range, driven by price / base price
    export_share: float  # share of the outside's coin it spends on the town's surplus each day


@dataclass(frozen=True)
class TransportConfig:
    capacity_per_merchant: int  # units per day moved from production sites to the market
    fee_rate: float  # share of the goods' market value the producer pays the carriers


@dataclass(frozen=True)
class LegitimacyConfig:
    """M48: the town's authority, and levy evasion when it is low. Off unless ``enabled``."""

    enabled: bool = False
    start: float = 1.0
    fall_rate: float = 0.2  # share of the gap to the target closed per day when falling
    recover_rate: float = 0.02  # ... and when recovering
    hunger_window: int = 7  # days of hunger averaged into the pressure
    min_compliance: float = 0.5  # chance an NPC pays the levy at legitimacy 0


@dataclass(frozen=True)
class MobilityConfig:
    """Job switching (src/questless/sim/mobility.py). Off unless ``enabled``."""

    enabled: bool = False
    professions: tuple[str, ...] = ()  # who may switch, and to what; default: every worker trade
    window: int = 30  # days of realised income compared
    idle_days: int = 20  # only an NPC that has produced nothing for this long may switch
    margin: float = 1.5  # the alternative must pay this many times realised income...
    min_gain: float = 5.0  # ...and at least this much more coin a day
    max_per_day: int = 1
    cooldown: int = 60  # days before the same NPC may switch again


@dataclass(frozen=True)
class ClaimsConfig:
    """M60: land and mine claims, so wealth can earn rent. Off unless ``enabled``. Every gatherer
    works one claim; at genesis they own it. A worker who doesn't own their claim pays the owner
    ``rent_share`` of the day's output value, never going below ``rent_floor`` coin. An owner whose
    coin falls below ``sell_below`` sells a claim (and rents it back) to the richest NPC who would
    keep ``buy_reserve`` coin, at ``price_days`` days of its recent rent."""

    enabled: bool = False
    rent_share: float = 0.2
    rent_floor: int = 10
    sell_below: int = 15
    buy_reserve: int = 200
    price_days: int = 30


@dataclass(frozen=True)
class ContractsConfig:
    max_open: int  # global cap on OPEN + ACCEPTED contracts
    max_new_per_tick: int
    deadline_days: int
    cooldown_days: int  # no new contract for the same key after one closes unfulfilled
    resolve_days: int  # an OPEN contract is cancelled once its need is gone this many days
    npc_premium: float  # reward multiplier over market value for contracts NPCs fund
    urgency_step: float  # extra premium per day the need persists beyond patience
    max_urgency: float
    town_max_share: float  # most of the town treasury one contract may escrow
    caravan_days: int  # days an import from outside takes; deadlines must allow for it
    transport_backlog_days: float  # site backlog, in days of output, that signals a bottleneck
    min_reward: int  # contracts worth less than this are not posted (board clutter)
    town_emergency_threshold: float  # share of guards short of a good that triggers town supply

    @property
    def days_to_finish(self) -> int:
        """How long a new job stays up: long enough to send for the goods."""
        return max(self.deadline_days, self.caravan_days + 2)


@dataclass(frozen=True)
class TownConfig:
    treasury: int
    guard_wage: int
    market_tax: float
    upkeep_rate: float  # daily levy on NPC coin above upkeep_exempt; recycles idle coin
    upkeep_exempt: int
    # Higher brackets as (threshold, rate), ascending: coin above each threshold pays that rate
    # instead of the one below it. Empty means one flat rate above upkeep_exempt (M58.3).
    levy_brackets: tuple[tuple[int, float], ...] = ()
    # Or brackets that follow the wealth distribution, as (percentile, rate): each day the
    # threshold is the NPC wallet at that percentile, so a bracket keeps taxing the same share of
    # NPCs however rich the town gets. A scenario uses one kind or the other, never both.
    levy_percentiles: tuple[tuple[float, float], ...] = ()
    # Reserve target (#72): while the town holds less than ``reserve_days`` of guard wages, every
    # levy rate rises by ``reserve_rate``. 0 days turns it off.
    reserve_days: int = 0
    reserve_rate: float = 0.0

    def brackets_for(self, wallets: list[int]) -> tuple[tuple[int, float], ...]:
        """Today's brackets as (threshold, rate). Percentile brackets resolve to the wallet at that
        rank (nearest rank, after sorting), each kept above the one before it."""
        if not self.levy_percentiles:
            return self.levy_brackets
        ordered = sorted(wallets)
        out: list[tuple[int, float]] = []
        below = self.upkeep_exempt
        for pct, rate in self.levy_percentiles:
            at = ordered[max(math.ceil(pct * len(ordered)) - 1, 0)] if ordered else 0
            below = max(at, below + 1)
            out.append((below, rate))
        return tuple(out)

    def levy(
        self,
        coin: int,
        surcharge: float = 0.0,
        brackets: tuple[tuple[int, float], ...] | None = None,
    ) -> int:
        """The day's upkeep on ``coin``, each bracket taxing only the coin that falls in it.
        ``surcharge`` is added to every bracket's rate (the reserve top-up); ``brackets`` are
        today's from ``brackets_for`` (default: the fixed ones)."""
        fixed = self.levy_brackets if brackets is None else brackets
        bands = [(self.upkeep_exempt, self.upkeep_rate), *fixed]
        owed = 0.0
        for i, (threshold, rate) in enumerate(bands):
            top = bands[i + 1][0] if i + 1 < len(bands) else coin
            owed += max(min(coin, top) - threshold, 0) * (rate + surcharge)
        return int(owed)


@dataclass(frozen=True)
class LabelsConfig:
    """What this world calls the things the engine itself names in quest text. Words only: they
    never change what happens."""

    town: str = "town"  # "The town will pay..."
    watch: str = "Town Watch"  # who asks for supplies on the guards' behalf
    guards: str = "guards"  # "12 of 28 guards cannot get weapons"
    road: str = "the road"  # what a transport shock hits
    hungry: str = "hungry"  # "40% of miners went hungry": what going without the staple is


@dataclass(frozen=True)
class Credit:
    """Who made a file this world was built from. It never changes what happens."""

    name: str
    by: str
    licence: str
    url: str | None = None


@dataclass(frozen=True)
class PlayersConfig:
    """``[players]``: several people share this world (docs/SHARED_WORLDS.md)."""

    places: int  # most people who can ever join
    buy_share_each: float  # most of a good's sellable stock one player may buy in a day
    max_jobs: int = 3  # most jobs one player can earn the right to hold at once
    second_chance_days: int = 30  # the wait after losing the right to hold any
    turn_days: int = 20  # after taking a job, others get new ones first for this long; 0 is off
    idle_post_days: int = 7  # days away before a post goes back to the deputy
    may_give: bool = False  # whether players may give each other coin and goods


@dataclass(frozen=True)
class ScenarioConfig:
    name: str
    description: str
    seed: int
    days: int
    guilds_enabled: bool
    goods: Mapping[Asset, GoodConfig]
    professions: Mapping[Profession, ProfessionConfig]
    traits: TraitRanges
    needs: NeedsConfig
    market: MarketConfig
    transport: TransportConfig
    contracts: ContractsConfig
    guilds: Mapping[str, GuildConfig]
    town: TownConfig
    player_wallet: int
    caravan_markup: float  # imports cost base price x this
    outside: Mapping[Asset, int]
    shocks: tuple[ShockConfig, ...] = ()
    legitimacy: LegitimacyConfig = LegitimacyConfig()
    claims: ClaimsConfig = ClaimsConfig()
    mobility: MobilityConfig = MobilityConfig()
    # [founding.bounds]: knobs a colony may change from its parent, as (knob, low, high) (M54)
    founding_bounds: tuple[tuple[str, float, float], ...] = ()
    # Most of a good's sellable stock players may buy in one day, all together (#93). 1: no cap.
    max_buy_share: float = 1.0
    labels: LabelsConfig = LabelsConfig()
    # The market first, then the other places people work, in file order.
    sites: tuple[Site, ...] = (Site.MARKET, Site.MINE, Site.FARMS)
    # Institutions the town founds on day 0, by id, and the world's law on them. ``None`` means
    # the defaults (questless.charter.CharteringConfig).
    institutions: Mapping[str, Charter] = field(default_factory=dict)
    chartering: CharteringConfig | None = None
    credits: tuple[Credit, ...] = ()
    # What a storyteller may do to this world (questless.story). ``None``: no story desk.
    story: StoryConfig | None = None
    # Who decides which of those happen (questless.steering). ``None``: whoever runs the world.
    steering: SteeringConfig | None = None
    # ``None``: a solo world, with one player.
    players: PlayersConfig | None = None
    # What players are owed if whoever runs it stops (questless.promise). ``None``: nothing.
    promise: PromiseConfig | None = None
    # Trading houses with a wagon yard here, and the coin each starts with. Set by the realm a town
    # belongs to (questless.realm), never by a scenario file: goods that cross need the other town.
    # ``None``: not in a realm.
    traders: Mapping[str, int] | None = None
    # Whether players start here. A shared realm turns it off in every town but one, so that nobody
    # gets starting coin twice.
    newcomers: bool = True
    quests: QuestsConfig | None = None  # jobs beyond bringing and hauling goods
    theft: TheftConfig | None = None  # hungry people may steal food (questless.sim.theft)
    port: PortConfig | None = None  # trade with worlds other people run (questless.sim.port)

    @property
    def law(self) -> CharteringConfig:
        from questless.charter import CharteringConfig

        return self.chartering or CharteringConfig()

    @property
    def raw_goods(self) -> tuple[Asset, ...]:
        """Goods gathered at a site rather than crafted from others."""
        made = {g for p in self.professions.values() for g in p.output}
        return tuple(g for g in self.goods if g in made)

    @property
    def population(self) -> int:
        return sum(p.count for p in self.professions.values())


# --- loading -------------------------------------------------------------------------------------


def load_scenario(path: str | Path) -> ScenarioConfig:
    """Load a scenario file. ``[scenario] extends = "other.toml"`` deep-merges this file over
    another (tables merge key by key; arrays such as ``shocks`` replace), and ``uses`` adds
    reusable pieces to it (see ``questless.pieces``)."""
    return parse_scenario(load_raw(path), source=str(path))


def read_toml(path: Path) -> dict[str, Any]:
    try:
        with path.open("rb") as fh:
            return tomllib.load(fh)
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as exc:
        raise ConfigError(f"{path}: invalid TOML: {exc}") from exc
    except FileNotFoundError:
        raise ConfigError(f"{path}: file not found") from None
    except IsADirectoryError:
        raise ConfigError(f"{path}: this is a folder, not a file") from None


def refuse_realm(data: Mapping[str, Any], path: Path) -> None:
    if "realm" in data:
        raise ConfigError(
            f"{path}: this is a realm of several towns, not one world. Use `questless run` or "
            "`serve`, or questless.Realm (docs/REALMS.md)"
        )


def load_raw(path: str | Path, _seen: tuple[Path, ...] = ()) -> dict[str, Any]:
    """The world's data with every file it is built from merged in, as ``parse_scenario`` takes
    it. ``credits`` lists who made those files."""
    path = Path(path).resolve()
    if path in _seen:
        raise ConfigError(f"{path}: circular 'extends'")
    data = read_toml(path)
    refuse_realm(data, path)
    if "scenario" not in data:
        raise ConfigError(
            f"{path}: this isn't a whole world, because it has no [scenario]. If it is a piece, "
            "list it under uses in a world, or try it with `questless check`"
        )
    return merge_raw(data, path, (*_seen, path))


def merge_raw(data: dict[str, Any], path: Path, _seen: tuple[Path, ...] = ()) -> dict[str, Any]:
    """``load_raw`` for a file already read; ``path`` is where its relative paths start from."""
    from questless.pieces import _list, add_pieces, take_credit  # it uses our helpers

    scenario = data.get("scenario", {})
    if not isinstance(scenario, dict):
        raise ConfigError(f"{path}: scenario: expected a table")
    parent, uses = scenario.pop("extends", None), scenario.pop("uses", [])
    if parent is not None and not isinstance(parent, str):
        raise ConfigError(f"{path}: scenario.extends: expected the path of a file, got {parent!r}")
    if "credits" in data:
        raise ConfigError(f"{path}: credits: the engine writes these; use [credit] in a file")
    own = take_credit(data, str(path))
    base = {} if parent is None else load_raw(path.parent / parent, _seen)
    credits = base.pop("credits", [])
    base, added, theirs = add_pieces(base, uses, path.parent, str(path), data)
    out = _deep_merge(base, data)
    for key, entries in added.items():
        # Shocks and other lists add up: this file's replace its parent's, as without pieces, and
        # the pieces' own come after.
        out[key] = [*_list(out, key, str(path)), *entries]
    if credits := [*credits, *theirs, *own]:
        out["credits"] = [c for i, c in enumerate(credits) if c not in credits[:i]]
    return out


def _deep_merge(base: dict[str, Any], override: Mapping[str, Any]) -> dict[str, Any]:
    out = dict(base)
    for key, value in override.items():
        if isinstance(value, Mapping) and isinstance(out.get(key), Mapping):
            out[key] = _deep_merge(dict(out[key]), value)
        else:
            out[key] = value
    return out


def parse_scenario(data: Mapping[str, Any], source: str = "<scenario>") -> ScenarioConfig:
    try:
        return _parse(data)
    except ConfigError as exc:
        raise ConfigError(f"{source}: {exc}") from None


def _parse(data: Mapping[str, Any]) -> ScenarioConfig:
    from questless.charter import parse_chartering, parse_charters  # it uses our validators
    from questless.promise import check_promise, parse_promise  # and so do these
    from questless.quests import parse_quests
    from questless.sim.port import parse_port
    from questless.sim.theft import parse_theft
    from questless.steering import check_rules, parse_steering
    from questless.story import parse_story

    _keys(
        data,
        "scenario",
        required={
            "scenario",
            "goods",
            "professions",
            "traits",
            "needs",
            "market",
            "transport",
            "contracts",
            "guilds",
            "town",
            "player",
        },
        optional={
            "outside",
            "shocks",
            "founding",
            "legitimacy",
            "claims",
            "mobility",
            "labels",
            "sites",
            "institutions",
            "chartering",
            "credits",
            "story",
            "steering",
            "players",
            "promise",
            "quests",
            "theft",
            "port",
        },
    )

    sc = data["scenario"]
    _keys(sc, "scenario", required={"name", "seed", "days"}, optional={"description", "guilds"})

    goods = {}
    for name in _declared(data["goods"], "goods", GOODS):
        if name == Asset.COIN:
            raise ConfigError("goods.coin: coin is the currency, not a good")
        g = data["goods"][name]
        _keys(g, f"goods.{name}", required={"base_price", "price_floor", "price_ceiling"})
        floor, ceiling = float(g["price_floor"]), float(g["price_ceiling"])
        if not 0 < floor <= 1 <= ceiling:
            raise ConfigError(f"goods.{name}: need 0 < price_floor <= 1 <= price_ceiling")
        goods[Asset(name)] = GoodConfig(_pos_int(g["base_price"], f"goods.{name}"), floor, ceiling)

    sites = _sites(data)

    professions = {}
    for name in _declared(data["professions"], "professions", _FANTASY_PROFESSIONS):
        p = data["professions"][name]
        where = f"professions.{name}"
        _keys(
            p,
            where,
            required={"count", "site", "wallet", "tool_condition"},
            optional={
                "inventory",
                "equipment",
                "wear",
                "no_tool_factor",
                "output",
                "crafts_per_day",
                "recipes",
                "role",
            },
        )
        equipment = p.get("equipment")
        output = p.get("output", {})
        recipes = p.get("recipes", {})
        if not isinstance(output, Mapping) or not isinstance(recipes, Mapping):
            raise ConfigError(f"{where}: output and recipes must be tables")
        professions[Profession(name)] = ProfessionConfig(
            count=_nonneg_int(p["count"], f"{where}.count"),
            site=Site(_one_of(p["site"], sites, f"{where}.site")),
            wallet=_int_range(p["wallet"], f"{where}.wallet"),
            inventory=_holdings(p.get("inventory", {}), f"{where}.inventory", goods),
            tool_condition=_float_range(p["tool_condition"], f"{where}.tool_condition", 0, 1),
            equipment=None if equipment is None else _good(equipment, f"{where}.equipment", goods),
            wear=_fraction(p.get("wear", 0.0), f"{where}.wear"),
            no_tool_factor=_fraction(p.get("no_tool_factor", 1.0), f"{where}.no_tool_factor"),
            output={
                _good(g, f"{where}.output", goods): _at_least(q, 0.0, f"{where}.output.{g}")
                for g, q in output.items()
            },
            crafts_per_day=_nonneg_int(p.get("crafts_per_day", 0), f"{where}.crafts_per_day"),
            recipes={
                _good(g, f"{where}.recipes", goods): _holdings(
                    inputs, f"{where}.recipes.{g}", goods
                )
                for g, inputs in recipes.items()
            },
            role=_enum(Role, p.get("role", _ROLES.get(name, Role.WORKER)), f"{where}.role"),
        )
        if professions[Profession(name)].crafts_per_day and not recipes:
            raise ConfigError(f"{where}: crafts_per_day set but no recipes")
    away = any(pc.output and pc.site is not Site.MARKET for pc in professions.values())
    if away and not any(pc.role is Role.HAULER for pc in professions.values()):
        raise ConfigError(
            "professions: goods are gathered away from the market, so a profession needs "
            'role = "hauler"'
        )

    t = data["traits"]
    _keys(t, "traits", required={"skill", "thrift", "stock_days", "patience"})
    traits = TraitRanges(
        skill=_float_range(t["skill"], "traits.skill", 0.01, 10),
        thrift=_float_range(t["thrift"], "traits.thrift", 0, 1),
        stock_days=_int_range(t["stock_days"], "traits.stock_days", 1),
        patience=_int_range(t["patience"], "traits.patience", 1),
    )

    n = data["needs"]
    _keys(
        n,
        "needs",
        required={
            "food_per_day",
            "equipment_threshold",
            "hungry_after",
            "hungry_productivity",
            "max_unsold_days",
        },
        optional={"unsold_jitter_days", "staple"},
    )
    needs = NeedsConfig(
        food_per_day=_nonneg_int(n["food_per_day"], "needs.food_per_day"),
        equipment_threshold=_fraction(n["equipment_threshold"], "needs.equipment_threshold"),
        hungry_after=_nonneg_int(n["hungry_after"], "needs.hungry_after"),
        hungry_productivity=_fraction(n["hungry_productivity"], "needs.hungry_productivity"),
        max_unsold_days=_pos_int(n["max_unsold_days"], "needs.max_unsold_days"),
        unsold_jitter_days=_nonneg_int(n.get("unsold_jitter_days", 0), "needs.unsold_jitter_days"),
        staple=_good(n.get("staple", str(Asset.FOOD)), "needs.staple", goods),
    )
    if needs.unsold_jitter_days >= needs.max_unsold_days:
        raise ConfigError("needs.unsold_jitter_days: must be below needs.max_unsold_days")

    m = data["market"]
    _keys(
        m,
        "market",
        required={
            "price_adjustment",
            "target_cover_days",
            "stock_weight",
            "effort",
            "export_share",
        },
    )
    market = MarketConfig(
        price_adjustment=_fraction(m["price_adjustment"], "market.price_adjustment"),
        target_cover_days=_at_least(m["target_cover_days"], 0.1, "market.target_cover_days"),
        stock_weight=_fraction(m["stock_weight"], "market.stock_weight"),
        effort=_float_range(m["effort"], "market.effort", 0.0, 5.0),
        export_share=_fraction(m["export_share"], "market.export_share"),
    )
    tr = data["transport"]
    _keys(tr, "transport", required={"capacity_per_merchant", "fee_rate"})
    transport = TransportConfig(
        capacity_per_merchant=_nonneg_int(tr["capacity_per_merchant"], "transport"),
        fee_rate=_fraction(tr["fee_rate"], "transport.fee_rate"),
    )

    c = data["contracts"]
    fields = {
        "max_open": _pos_int,
        "max_new_per_tick": _pos_int,
        "deadline_days": _pos_int,
        "cooldown_days": _nonneg_int,
        "resolve_days": _pos_int,
        "caravan_days": _nonneg_int,
        "min_reward": _pos_int,
    }
    floats = {
        "npc_premium": 1.0,
        "urgency_step": 0.0,
        "max_urgency": 1.0,
        "town_max_share": 0.0,
        "transport_backlog_days": 0.0,
        "town_emergency_threshold": 0.0,
    }
    _keys(c, "contracts", required=set(fields) | set(floats))
    values: dict[str, Any] = {k: f(c[k], f"contracts.{k}") for k, f in fields.items()}
    values.update({k: _at_least(c[k], lo, f"contracts.{k}") for k, lo in floats.items()})
    contracts = ContractsConfig(**values)
    if contracts.town_max_share > 1:
        raise ConfigError("contracts.town_max_share: must be between 0 and 1")

    shocks = []
    if not isinstance(data.get("shocks", []), list | tuple):
        raise ConfigError("shocks: expected a list, written as [[shocks]]")
    for i, sh in enumerate(data.get("shocks", [])):
        where = f"shocks[{i}]"
        _keys(
            sh,
            where,
            required={"name", "effect", "start", "duration", "factor"},
            optional={"site", "good"},
        )
        shock = ShockConfig(
            name=str(sh["name"]),
            effect=_enum(ShockEffect, sh["effect"], f"{where}.effect"),
            start=_nonneg_int(sh["start"], f"{where}.start"),
            duration=_pos_int(sh["duration"], f"{where}.duration"),
            factor=_at_least(sh["factor"], 0.0, f"{where}.factor"),
            site=None if "site" not in sh else Site(_one_of(sh["site"], sites, f"{where}.site")),
            good=None if "good" not in sh else _good(sh["good"], f"{where}.good", goods),
        )
        _check_hoarding(shock, where, professions, needs, traits)
        if shock.effect is ShockEffect.SITE_OUTPUT and shock.site is None:
            raise ConfigError(f"{where}: site_output shocks need a site")
        shocks.append(shock)

    guilds = {}
    claimed: dict[Profession, str] = {}
    for gid, g in data["guilds"].items():
        where = f"guilds.{gid}"
        _keys(g, where, required={"name", "professions", "treasury", "dues_rate", "policy"})
        profs = tuple(
            Profession(_one_of(p, professions, f"{where}.professions")) for p in g["professions"]
        )
        for prof in profs:
            if prof in claimed:
                raise ConfigError(f"{where}: {prof} already belongs to guild {claimed[prof]!r}")
            claimed[prof] = gid
        pol = g["policy"]
        _keys(
            pol,
            f"{where}.policy",
            required={
                "emergency_threshold",
                "max_contract_share",
                "reward_premium",
                "relief_days",
                "max_daily_relief_share",
                "reserve",
            },
            optional={"max_treasury", "loan_limit", "loan_repay_share"},
        )
        guilds[gid] = GuildConfig(
            name=str(g["name"]),
            professions=profs,
            treasury=_nonneg_int(g["treasury"], f"{where}.treasury"),
            dues_rate=_fraction(g["dues_rate"], f"{where}.dues_rate"),
            policy=GuildPolicy(
                emergency_threshold=_fraction(pol["emergency_threshold"], f"{where}.policy"),
                max_contract_share=_fraction(pol["max_contract_share"], f"{where}.policy"),
                reward_premium=_at_least(pol["reward_premium"], 1.0, f"{where}.policy"),
                relief_days=_nonneg_int(pol["relief_days"], f"{where}.policy.relief_days"),
                max_daily_relief_share=_fraction(
                    pol["max_daily_relief_share"], f"{where}.policy.max_daily_relief_share"
                ),
                reserve=_nonneg_int(pol["reserve"], f"{where}.policy.reserve"),
                max_treasury=(
                    _nonneg_int(pol["max_treasury"], f"{where}.policy.max_treasury")
                    if "max_treasury" in pol
                    else None
                ),
                loan_limit=_nonneg_int(pol.get("loan_limit", 0), f"{where}.policy.loan_limit"),
                loan_repay_share=_fraction(
                    pol.get("loan_repay_share", 0.5), f"{where}.policy.loan_repay_share"
                ),
            ),
        )

    town = data["town"]
    _keys(
        town,
        "town",
        required={"treasury", "guard_wage", "market_tax", "upkeep_rate", "upkeep_exempt"},
        optional={"levy_brackets", "reserve_days", "reserve_rate"},
    )
    player = data["player"]
    _keys(player, "player", required={"wallet", "caravan_markup"}, optional={"max_buy_share"})

    chartering = parse_chartering(data["chartering"]) if "chartering" in data else None
    story = (
        parse_story(data["story"], professions, sites, needs, goods, traits)
        if "story" in data
        else None
    )

    cfg = ScenarioConfig(
        name=str(sc["name"]),
        description=str(sc.get("description", "")),
        seed=_int(sc["seed"], "scenario.seed"),
        days=_pos_int(sc["days"], "scenario.days"),
        guilds_enabled=bool(sc.get("guilds", True)),
        goods=goods,
        professions=professions,
        traits=traits,
        needs=needs,
        market=market,
        transport=transport,
        contracts=contracts,
        guilds=guilds,
        town=parse_town(town),
        player_wallet=_nonneg_int(player["wallet"], "player.wallet"),
        caravan_markup=_at_least(player["caravan_markup"], 1.0, "player.caravan_markup"),
        max_buy_share=_buy_share(player.get("max_buy_share", 1.0)),
        outside=_holdings(data.get("outside", {}), "outside", goods),
        shocks=tuple(shocks),
        founding_bounds=_founding_bounds(data.get("founding", {}), set(guilds)),
        legitimacy=_legitimacy(data.get("legitimacy", {})),
        claims=_claims(data.get("claims", {})),
        mobility=_mobility(data.get("mobility", {}), professions),
        labels=_labels(data.get("labels", {})),
        sites=sites,
        institutions=parse_charters(
            data.get("institutions", {}),
            chartering or parse_chartering({}),
            _nonneg_int(town["treasury"], "town.treasury"),
        ),
        chartering=chartering,
        credits=_credits(data.get("credits", [])),
        story=story,
        steering=parse_steering(data["steering"], story) if "steering" in data else None,
        players=_players(data["players"]) if "players" in data else None,
        promise=parse_promise(data["promise"]) if "promise" in data else None,
        quests=parse_quests(data["quests"]) if "quests" in data else None,
        theft=parse_theft(data["theft"]) if "theft" in data else None,
        port=parse_port(data["port"]) if "port" in data else None,
    )
    if cfg.quests and cfg.quests.investigate and cfg.theft is None:
        raise ConfigError("quests.investigate: needs a [theft] table, or nobody ever steals")
    for kind in ("investigate", "truce"):
        terms = getattr(cfg.quests, kind, None)
        if terms is not None and terms.coin < cfg.contracts.min_reward:
            raise ConfigError(
                f"quests.{kind}.coin: must be at least contracts.min_reward "
                f"({cfg.contracts.min_reward}), or none is ever posted"
            )
    if cfg.players and cfg.max_buy_share >= 1:
        raise ConfigError(
            "player.max_buy_share: a world with [players] needs one below 1. It is the most of a "
            "day's stock that all of them may buy together"
        )
    if cfg.mobility.enabled and cfg.claims.enabled:
        raise ConfigError(
            "mobility and claims can't both be enabled yet (claims are tied to genesis gatherers)"
        )
    check_rules(cfg)
    check_promise(cfg)
    if cfg.population <= 0:
        raise ConfigError("population is zero")
    if cfg.population > 1000:
        raise ConfigError(f"population {cfg.population} exceeds prototype limit of 1000")
    return cfg


# --- validators ----------------------------------------------------------------------------------


def _keys(
    table: Any, where: str, *, required: set[str], optional: frozenset[str] | set[str] = frozenset()
) -> None:
    if not isinstance(table, Mapping):
        raise ConfigError(f"{where}: expected a table")
    missing = required - table.keys()
    unknown = table.keys() - required - optional
    if missing:
        raise ConfigError(f"{where}: missing {sorted(missing)}")
    if unknown:
        raise ConfigError(f"{where}: unknown keys {sorted(unknown)}")


def _enum(enum: type[StrEnum], value: Any, where: str) -> Any:
    try:
        return enum(value)
    except ValueError:
        options = ", ".join(e.value for e in enum)
        raise ConfigError(f"{where}: {value!r} is not one of: {options}") from None


# Before scenarios could define their own professions, these two names carried a role. Files and
# saves from then don't say so, so the names still imply it unless ``role`` is set.
_ROLES = {"merchant": Role.HAULER, "guard": Role.GUARD}
_FANTASY_PROFESSIONS = ("farmer", "miner", "blacksmith", "merchant", "guard")
_NAME = re.compile(r"[a-z][a-z0-9_]*")


def _name(value: Any, where: str) -> str:
    """An id a scenario makes up. Ledger accounts and evidence keys are built from these, so
    separators such as ``:`` and ``@`` are out."""
    if not isinstance(value, str) or not _NAME.fullmatch(value):
        raise ConfigError(
            f"{where}: {value!r} must be lowercase letters, digits and underscores, "
            "starting with a letter"
        )
    return value


def _declared(table: Any, where: str, first: Iterable[str]) -> list[str]:
    """The ids a table declares, in the order the engine will use everywhere: the fantasy
    scenarios' names in their original order (so their worlds stay exactly as they were, however
    the file is laid out), then the rest as written."""
    if not isinstance(table, Mapping) or not table:
        raise ConfigError(f"{where}: expected a table with at least one entry")
    names = [_name(k, where) for k in table]
    known = [str(k) for k in first if k in table]
    return known + [k for k in names if k not in known]


def _sites(data: Mapping[str, Any]) -> tuple[Site, ...]:
    """``[sites]`` lists the places away from the market. Each is an empty table for now, so it can
    gain settings (a position, a travel time) without changing the format."""
    if "sites" not in data:  # files and saves from before scenarios named their own
        return ScenarioConfig.sites
    table = data["sites"]
    if not isinstance(table, Mapping):
        raise ConfigError("sites: expected a table")
    for name, settings in table.items():
        _name(name, "sites")
        _keys(settings, f"sites.{name}", required=set())
    if Site.MARKET in table:
        raise ConfigError("sites.market: every world has a market already; leave it out")
    return (Site.MARKET, *(Site(name) for name in table))


def _one_of(value: Any, options: Iterable[str], where: str) -> str:
    if not isinstance(value, str) or value not in options:
        raise ConfigError(f"{where}: {value!r} is not one of: {', '.join(options)}")
    return value


def _good(value: Any, where: str, goods: Mapping[Asset, Any]) -> Asset:
    if value == Asset.COIN:
        raise ConfigError(f"{where}: coin is not a good")
    return Asset(_one_of(value, goods, where))


def _int(value: Any, where: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool):
        raise ConfigError(f"{where}: expected an integer, got {value!r}")
    return value


# Institutional knobs a colony may inherit with changes (M54). Safeguards, conservation rules and
# physical constants are deliberately absent. "*" stands for every guild id.
MUTABLE_KNOBS = frozenset(
    {
        "town.upkeep_rate",
        "town.upkeep_exempt",
        "town.guard_wage",
        "town.market_tax",
        "guilds.*.dues_rate",
        "guilds.*.policy.relief_days",
        "guilds.*.policy.max_daily_relief_share",
        "guilds.*.policy.reward_premium",
        "guilds.*.policy.loan_limit",
        "guilds.*.policy.loan_repay_share",
    }
)


def _founding_bounds(founding: Any, guild_ids: set[str]) -> tuple[tuple[str, float, float], ...]:
    _keys(founding, "founding", required=set(), optional={"bounds"})
    bounds = founding.get("bounds", {})
    if not isinstance(bounds, Mapping):
        raise ConfigError("founding.bounds: expected a table")
    out = []
    for knob, rng in sorted(bounds.items()):
        where = f"founding.bounds.{knob!r}"
        parts = knob.split(".")
        generic = ".".join(
            "*" if i == 1 and parts[0] == "guilds" else p for i, p in enumerate(parts)
        )
        if generic not in MUTABLE_KNOBS:
            raise ConfigError(f"{where}: not a knob a colony may change {sorted(MUTABLE_KNOBS)}")
        if parts[0] == "guilds" and parts[1] != "*" and parts[1] not in guild_ids:
            raise ConfigError(f"{where}: unknown guild {parts[1]!r}")
        if not isinstance(rng, list) or len(rng) != 2:
            raise ConfigError(f"{where}: expected [low, high]")
        low, high = _number(rng[0], where), _number(rng[1], where)
        if low > high:
            raise ConfigError(f"{where}: low must not exceed high")
        out.append((knob, low, high))
    return tuple(out)


def _mobility(table: Any, professions: Mapping[Profession, ProfessionConfig]) -> MobilityConfig:
    fields = {
        "enabled",
        "professions",
        "window",
        "idle_days",
        "margin",
        "min_gain",
        "max_per_day",
        "cooldown",
    }
    _keys(table, "mobility", required=set(), optional=fields)
    default = MobilityConfig()
    enabled = table.get("enabled", default.enabled)
    if not isinstance(enabled, bool):
        raise ConfigError(f"mobility.enabled: expected true or false, got {enabled!r}")
    producing = [str(p) for p, pc in professions.items() if pc.role is Role.WORKER]
    profs = table.get("professions", producing)
    known = {str(p) for p in professions}
    if not isinstance(profs, list) or any(str(p) not in known for p in profs):
        raise ConfigError(f"mobility.professions: expected a list of {sorted(known)}")
    if set(profs) - set(producing):
        barred = sorted(known - set(producing))
        raise ConfigError(
            f"mobility.professions: only producing trades can switch (not {' or '.join(barred)})"
        )
    return MobilityConfig(
        enabled=enabled,
        professions=tuple(str(p) for p in profs),
        window=_pos_int(table.get("window", default.window), "mobility.window"),
        idle_days=_pos_int(table.get("idle_days", default.idle_days), "mobility.idle_days"),
        margin=_at_least(table.get("margin", default.margin), 1.0, "mobility.margin"),
        min_gain=_at_least(table.get("min_gain", default.min_gain), 0.0, "mobility.min_gain"),
        max_per_day=_pos_int(table.get("max_per_day", default.max_per_day), "mobility.max_per_day"),
        cooldown=_nonneg_int(table.get("cooldown", default.cooldown), "mobility.cooldown"),
    )


def _labels(table: Any) -> LabelsConfig:
    fields = set(asdict(LabelsConfig()))
    _keys(table, "labels", required=set(), optional=fields)
    for key, text in table.items():
        if not isinstance(text, str) or not text.strip():
            raise ConfigError(f"labels.{key}: expected some text, got {text!r}")
    return LabelsConfig(**table)


def one_line(text: str) -> str:
    """``text`` without line breaks, control characters and the marks that reverse the writing
    direction, so it can't pass itself off as other output. Every script and emoji is kept."""
    hidden = {"Cc", "Zl", "Zp"}
    reversing = "\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069"
    return "".join(c for c in text if unicodedata.category(c) not in hidden and c not in reversing)


def _credits(entries: Any) -> tuple[Credit, ...]:
    if not isinstance(entries, list | tuple):
        raise ConfigError("credits: expected a list")
    out = []
    for entry in entries:
        _keys(entry, "credit", required={"name", "by", "licence"}, optional={"url"})
        for key, value in entry.items():
            if not isinstance(value, str) or not value.strip() or one_line(value) != value:
                raise ConfigError(f"credit.{key}: expected one line of text, got {value!r}")
        if not entry.get("url", "https://").startswith("https://"):
            raise ConfigError(f"credit.url: must start with https://, got {entry['url']!r}")
        out.append(Credit(**entry))
    return tuple(out)


def _claims(table: Any) -> ClaimsConfig:
    fields = {"enabled", "rent_share", "rent_floor", "sell_below", "buy_reserve", "price_days"}
    _keys(table, "claims", required=set(), optional=fields)
    default = ClaimsConfig()
    enabled = table.get("enabled", default.enabled)
    if not isinstance(enabled, bool):
        raise ConfigError(f"claims.enabled: expected true or false, got {enabled!r}")

    def count(key: str) -> int:
        return _nonneg_int(table.get(key, getattr(default, key)), f"claims.{key}")

    return ClaimsConfig(
        enabled=enabled,
        rent_share=_fraction(table.get("rent_share", default.rent_share), "claims.rent_share"),
        rent_floor=count("rent_floor"),
        sell_below=count("sell_below"),
        buy_reserve=count("buy_reserve"),
        price_days=_pos_int(table.get("price_days", default.price_days), "claims.price_days"),
    )


def _legitimacy(table: Any) -> LegitimacyConfig:
    fields = {"enabled", "start", "fall_rate", "recover_rate", "hunger_window", "min_compliance"}
    _keys(table, "legitimacy", required=set(), optional=fields)
    default = LegitimacyConfig()
    enabled = table.get("enabled", default.enabled)
    if not isinstance(enabled, bool):
        raise ConfigError(f"legitimacy.enabled: expected true or false, got {enabled!r}")
    return LegitimacyConfig(
        enabled=enabled,
        start=_fraction(table.get("start", default.start), "legitimacy.start"),
        fall_rate=_fraction(table.get("fall_rate", default.fall_rate), "legitimacy.fall_rate"),
        recover_rate=_fraction(
            table.get("recover_rate", default.recover_rate), "legitimacy.recover_rate"
        ),
        hunger_window=_pos_int(
            table.get("hunger_window", default.hunger_window), "legitimacy.hunger_window"
        ),
        min_compliance=_fraction(
            table.get("min_compliance", default.min_compliance), "legitimacy.min_compliance"
        ),
    )


def parse_town(town: Mapping[str, Any]) -> TownConfig:
    return TownConfig(
        treasury=_nonneg_int(town["treasury"], "town.treasury"),
        guard_wage=_nonneg_int(town["guard_wage"], "town.guard_wage"),
        market_tax=_fraction(town["market_tax"], "town.market_tax"),
        upkeep_rate=_fraction(town["upkeep_rate"], "town.upkeep_rate"),
        upkeep_exempt=_nonneg_int(town["upkeep_exempt"], "town.upkeep_exempt"),
        levy_brackets=_levy_brackets(town),
        levy_percentiles=_levy_percentiles(town),
        reserve_days=_nonneg_int(town.get("reserve_days", 0), "town.reserve_days"),
        reserve_rate=_reserve_rate(town),
    )


def _bracket_kind(town: Mapping[str, Any]) -> str | None:
    """``"threshold"`` or ``"percentile"``: which kind of brackets the town uses, if any."""
    raw = town.get("levy_brackets", [])
    if not isinstance(raw, list):
        raise ConfigError("town.levy_brackets: expected an array of tables")
    kinds = {k for b in raw if isinstance(b, dict) for k in ("threshold", "percentile") if k in b}
    if len(kinds) > 1:
        raise ConfigError("town.levy_brackets: use thresholds or percentiles, not both")
    return kinds.pop() if kinds else None


def _levy_percentiles(town: Mapping[str, Any]) -> tuple[tuple[float, float], ...]:
    if _bracket_kind(town) != "percentile":
        return ()
    out: list[tuple[float, float]] = []
    below = 0.0
    for i, b in enumerate(town["levy_brackets"]):
        where = f"town.levy_brackets[{i}]"
        _keys(b, where, required={"percentile", "rate"})
        pct = _fraction(b["percentile"], f"{where}.percentile")
        if not below < pct < 1:
            raise ConfigError(f"{where}.percentile: must be between {below} and 1, exclusive")
        out.append((pct, _fraction(b["rate"], f"{where}.rate")))
        below = pct
    return tuple(out)


def _levy_brackets(town: Mapping[str, Any]) -> tuple[tuple[int, float], ...]:
    if _bracket_kind(town) == "percentile":
        return ()
    raw = town.get("levy_brackets", [])
    out: list[tuple[int, float]] = []
    below = _nonneg_int(town["upkeep_exempt"], "town.upkeep_exempt")
    for i, b in enumerate(raw):
        where = f"town.levy_brackets[{i}]"
        _keys(b, where, required={"threshold", "rate"})
        threshold = _nonneg_int(b["threshold"], f"{where}.threshold")
        if threshold <= below:
            raise ConfigError(f"{where}.threshold: must be above the bracket before it ({below})")
        out.append((threshold, _fraction(b["rate"], f"{where}.rate")))
        below = threshold
    return tuple(out)


_NOT_COUNTS = {"buy_share_each", "may_give", "turn_days"}  # of ``[players]``: checked separately


def _players(table: Any) -> PlayersConfig:
    known = {f.name for f in fields(PlayersConfig)}
    required = {"places", "buy_share_each"}
    _keys(table, "players", required=required, optional=known - required)
    share = _fraction(table["buy_share_each"], "players.buy_share_each")
    if share == 0:
        raise ConfigError("players.buy_share_each: must be above 0")
    whole = {k: _pos_int(table[k], f"players.{k}") for k in table.keys() & known - _NOT_COUNTS}
    if "turn_days" in table:
        whole["turn_days"] = _nonneg_int(table["turn_days"], "players.turn_days")
    may_give = table.get("may_give", False)
    if not isinstance(may_give, bool):
        raise ConfigError(f"players.may_give: expected true or false, got {may_give!r}")
    return PlayersConfig(buy_share_each=share, may_give=may_give, **whole)


def _buy_share(value: Any) -> float:
    share = _fraction(value, "player.max_buy_share")
    if share <= 0:
        raise ConfigError("player.max_buy_share: must be above 0 (1 means no cap)")
    return share


def _reserve_rate(town: Mapping[str, Any]) -> float:
    """The top-up must keep every bracket's rate at or below 1."""
    extra = _fraction(town.get("reserve_rate", 0.0), "town.reserve_rate")
    top = max([town["upkeep_rate"], *(b["rate"] for b in town.get("levy_brackets", []))])
    if top + extra > 1:
        raise ConfigError(f"town.reserve_rate: {top} + {extra} would levy more than all the coin")
    return extra


def _nonneg_int(value: Any, where: str) -> int:
    v = _int(value, where)
    if v < 0:
        raise ConfigError(f"{where}: must be >= 0")
    return v


def _pos_int(value: Any, where: str) -> int:
    v = _int(value, where)
    if v <= 0:
        raise ConfigError(f"{where}: must be > 0")
    return v


def _number(value: Any, where: str) -> float:
    if not isinstance(value, int | float) or isinstance(value, bool):  # bool before finiteness
        raise ConfigError(f"{where}: expected a number, got {value!r}")
    try:
        number = float(value)  # an int too large for a float overflows here
    except OverflowError:
        raise ConfigError(f"{where}: must be a finite number") from None
    if not math.isfinite(number):  # TOML accepts nan, inf and -inf as floats
        raise ConfigError(f"{where}: must be a finite number")
    return number


def _fraction(value: Any, where: str) -> float:
    v = _number(value, where)
    if not 0 <= v <= 1:
        raise ConfigError(f"{where}: must be between 0 and 1")
    return v


def _at_least(value: Any, minimum: float, where: str) -> float:
    v = _number(value, where)
    if v < minimum:
        raise ConfigError(f"{where}: must be >= {minimum}")
    return v


def _pair(value: Any, where: str) -> tuple[Any, Any]:
    if not isinstance(value, list | tuple) or len(value) != 2:
        raise ConfigError(f"{where}: expected [low, high]")
    return value[0], value[1]


def _int_range(value: Any, where: str, minimum: int = 0) -> IntRange:
    lo, hi = (_int(v, where) for v in _pair(value, where))
    if not minimum <= lo <= hi:
        raise ConfigError(f"{where}: need {minimum} <= low <= high, got [{lo}, {hi}]")
    return lo, hi


def _float_range(value: Any, where: str, minimum: float, maximum: float) -> FloatRange:
    lo, hi = (_number(v, where) for v in _pair(value, where))
    if not minimum <= lo <= hi <= maximum:
        raise ConfigError(f"{where}: need {minimum} <= low <= high <= {maximum}")
    return lo, hi


class _Hoardable(Protocol):
    @property
    def effect(self) -> ShockEffect: ...
    @property
    def factor(self) -> float: ...
    @property
    def site(self) -> Site | None: ...
    @property
    def good(self) -> Asset | None: ...


def _check_hoarding(
    shock: _Hoardable,
    where: str,
    professions: Mapping[Profession, ProfessionConfig],
    needs: NeedsConfig,
    traits: TraitRanges,
) -> None:
    """A hoarding shock names a good somebody here keeps a stock of, and is strong enough that
    somebody could want one more unit; no other shock names a good."""
    if shock.effect is not ShockEffect.HOARDING:
        if shock.good is not None:
            raise ConfigError(f"{where}.good: only hoarding is about a good")
        return
    if shock.good is None:
        raise ConfigError(f"{where}: hoarding needs a good")
    if shock.site is not None:
        raise ConfigError(f"{where}.site: hoarding happens in every home, not at one place")
    if not 1 < shock.factor <= MOST_HOARDED:
        raise ConfigError(
            f"{where}.factor: hoarding needs more than 1 and at most {MOST_HOARDED:g} times the "
            "usual stock"
        )
    if usual_stock(professions, needs, shock.good, 1)[0] <= 0:
        raise ConfigError(f"{where}.good: nobody here keeps any {shock.good}")
    most = max(
        _daily_use(pc, needs, shock.good) * traits.stock_days[1] + (shock.good == pc.equipment)
        for pc in professions.values()
        if pc.count
    )
    if hoarded(most, shock.factor) == most:
        raise ConfigError(
            f"{where}.factor: too weak to change anything. Nobody here keeps more than {most} "
            f"{shock.good}, and {shock.factor:g} times that isn't one more"
        )


def hoarded(target: int, factor: float) -> int:
    """Rounded down, so nobody hoards more than ``factor`` says (1e-9 absorbs float error)."""
    return int(target * factor + 1e-9)


def _daily_use(pc: ProfessionConfig, needs: NeedsConfig, good: Asset) -> int:
    """Food and craft inputs one worker needs for a day."""
    daily = needs.food_per_day if good == needs.staple else 0
    if pc.crafts_per_day:
        per_craft = max((ins.get(good, 0) for ins in pc.recipes.values()), default=0)
        daily += per_craft * pc.crafts_per_day
    return daily


def usual_stock(
    professions: Mapping[Profession, ProfessionConfig],
    needs: NeedsConfig,
    good: Asset,
    stock_days: float,
) -> tuple[float, float]:
    """Units of ``good`` everyone together tries to keep, and uses in a working day, when they
    keep ``stock_days`` of food and inputs. The rule is ``market.stock_target``'s."""
    kept = used = 0.0
    for pc in professions.values():
        daily = _daily_use(pc, needs, good)
        spare = int(good == pc.equipment)
        kept += pc.count * (daily * stock_days + spare)
        used += pc.count * (daily + spare * pc.wear)
    return kept, used


def _holdings(table: Any, where: str, goods: Mapping[Asset, Any]) -> dict[Asset, int]:
    if not isinstance(table, Mapping):
        raise ConfigError(f"{where}: expected a table")
    out: dict[Asset, int] = {}
    for name, qty in table.items():
        if name == Asset.COIN:
            raise ConfigError(f"{where}: coin is set via wallet/treasury, not inventory")
        out[_good(name, where, goods)] = _nonneg_int(qty, f"{where}.{name}")
    return out


# --- export --------------------------------------------------------------------------------------


def to_dict(cfg: ScenarioConfig) -> dict[str, Any]:
    """The TOML-shaped dict for ``cfg``: ``parse_scenario(to_dict(cfg)) == cfg``. Used by saves,
    so a save file carries the exact scenario it was played on."""
    from questless.charter import charter_dict
    from questless.promise import promise_dict
    from questless.quests import quests_dict
    from questless.steering import steering_dict
    from questless.story import story_dict

    if cfg.traders is not None:
        raise ConfigError(f"{cfg.name} is a town in a realm, so save or export the whole realm")

    def holdings(m: Mapping[Asset, Any]) -> dict[str, Any]:
        return {str(k): v for k, v in m.items()}

    professions = {}
    for prof, pc in cfg.professions.items():
        d: dict[str, Any] = {
            "count": pc.count,
            "site": str(pc.site),
            "wallet": list(pc.wallet),
            "tool_condition": list(pc.tool_condition),
            "inventory": holdings(pc.inventory),
            "wear": pc.wear,
            "no_tool_factor": pc.no_tool_factor,
            "output": holdings(pc.output),
            "crafts_per_day": pc.crafts_per_day,
            "recipes": {str(g): holdings(ins) for g, ins in pc.recipes.items()},
            "role": str(pc.role),
        }
        if pc.equipment is not None:
            d["equipment"] = str(pc.equipment)
        professions[str(prof)] = d
    shocks = []
    for sh in cfg.shocks:
        d = {
            "name": sh.name,
            "effect": str(sh.effect),
            "start": sh.start,
            "duration": sh.duration,
            "factor": sh.factor,
        }
        if sh.site is not None:
            d["site"] = str(sh.site)
        if sh.good is not None:
            d["good"] = str(sh.good)
        shocks.append(d)
    return {
        "scenario": {
            "name": cfg.name,
            "description": cfg.description,
            "seed": cfg.seed,
            "days": cfg.days,
            "guilds": cfg.guilds_enabled,
        },
        "goods": {
            str(g): {
                "base_price": gc.base_price,
                "price_floor": gc.price_floor,
                "price_ceiling": gc.price_ceiling,
            }
            for g, gc in cfg.goods.items()
        },
        "sites": {str(s): {} for s in cfg.sites if s is not Site.MARKET},
        "professions": professions,
        "traits": {k: list(v) for k, v in asdict(cfg.traits).items()},
        "needs": {**asdict(cfg.needs), "staple": str(cfg.needs.staple)},
        "market": {**asdict(cfg.market), "effort": list(cfg.market.effort)},
        "transport": asdict(cfg.transport),
        "contracts": asdict(cfg.contracts),
        "legitimacy": asdict(cfg.legitimacy),
        "claims": asdict(cfg.claims),
        "mobility": {**asdict(cfg.mobility), "professions": list(cfg.mobility.professions)},
        "guilds": {
            gid: {
                "name": gc.name,
                "professions": [str(p) for p in gc.professions],
                "treasury": gc.treasury,
                "dues_rate": gc.dues_rate,
                # An absent ceiling is left out, as in the TOML, so the save loads again.
                "policy": {k: v for k, v in asdict(gc.policy).items() if v is not None},
            }
            for gid, gc in cfg.guilds.items()
        },
        "town": town_dict(cfg.town),
        "player": {
            "wallet": cfg.player_wallet,
            "caravan_markup": cfg.caravan_markup,
            **({"max_buy_share": cfg.max_buy_share} if cfg.max_buy_share < 1 else {}),
        },
        "outside": holdings(cfg.outside),
        **({"labels": asdict(cfg.labels)} if cfg.labels != LabelsConfig() else {}),
        "shocks": shocks,
        **(
            {"institutions": {cid: charter_dict(c) for cid, c in cfg.institutions.items()}}
            if cfg.institutions
            else {}
        ),
        **({"chartering": asdict(cfg.chartering)} if cfg.chartering else {}),
        **({"story": story_dict(cfg.story)} if cfg.story else {}),
        **({"steering": steering_dict(cfg.steering)} if cfg.steering else {}),
        **({"players": asdict(cfg.players)} if cfg.players else {}),
        **({"promise": promise_dict(cfg.promise)} if cfg.promise else {}),
        **({"quests": quests_dict(cfg.quests)} if cfg.quests else {}),
        **({"theft": asdict(cfg.theft)} if cfg.theft else {}),
        **({"port": asdict(cfg.port)} if cfg.port else {}),
        **(
            {"credits": [{k: v for k, v in asdict(c).items() if v} for c in cfg.credits]}
            if cfg.credits
            else {}
        ),
        **(
            {"founding": {"bounds": {k: [lo, hi] for k, lo, hi in cfg.founding_bounds}}}
            if cfg.founding_bounds
            else {}
        ),
    }


def town_dict(town: TownConfig) -> dict[str, Any]:
    d = asdict(town)
    brackets, percentiles = d.pop("levy_brackets"), d.pop("levy_percentiles")
    if brackets:
        d["levy_brackets"] = [{"threshold": t, "rate": r} for t, r in brackets]
    if percentiles:
        d["levy_brackets"] = [{"percentile": p, "rate": r} for p, r in percentiles]
    return d

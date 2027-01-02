# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""A world of several towns that trade with each other (docs/REALMS.md).

    from questless import Realm

    realm = Realm.from_file("scenarios/realms/three_valleys.toml")
    realm.step(60)
    realm.prices()                          # what each good costs in each town
    realm.town("stonepit").contracts()      # a town is a Simulation, with all its methods
    realm.save("our-realm.json")

Each town is an ordinary world with its own people, market, dice and ledger. Between two towns that
share a road, a trading house buys where a good is cheap, carries it for as many days as the road
takes and sells it where it's dear. Nothing crosses without having left the other side, so coin and
goods are conserved over the whole realm, and the same file and actions always give the same realm.
"""

from __future__ import annotations

import copy
import dataclasses
import hashlib
import json
import os
import re
from collections import Counter, defaultdict, deque
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

from questless import __version__, persistence, promise, signing, snapshot, steering
from questless import wilds as wild_lands
from questless.api import Seat, Simulation, UnknownIdError
from questless.bundled import find_realm
from questless.config import (
    ConfigError,
    PlayersConfig,
    ScenarioConfig,
    _at_least,
    _deep_merge,
    _fraction,
    _int,
    _keys,
    _name,
    _nonneg_int,
    _one_of,
    _players,
    _pos_int,
    load_raw,
    parse_scenario,
    read_toml,
    to_dict,
)
from questless.contracts.causes import (
    BASELINE_DAYS,
    DROP,
    IMPORTED,
    IMPORTS_FELL,
    RECENT_DAYS,
    scarcity,
)
from questless.contracts.model import Contract
from questless.contracts.provenance import Evidence
from questless.events import PRIVATE, promise_news
from questless.persistence import ReplayMismatch
from questless.player import IN_A_NAME, ActionError, check_name, give_up
from questless.promise import PromiseConfig, Standing
from questless.sim import players, quiet
from questless.sim.alloc import split
from questless.sim.entities import PLAYER, TOWN, trader_account
from questless.sim.ledger import Asset, ConservationError
from questless.sim.market import asks, in_yards
from questless.sim.world import World, build_world
from questless.wilds import KindConfig, WildsConfig

FORMAT = "questless-realm/1"
MOST = 1_000_000  # units on a road, or days: far more than any realm needs
USE_DAYS = 7  # days averaged to tell how much of a good a town gets through


SETTLED = 30  # days in full before anybody sees a town of the wilds, so that it has quests again
STILL_SENT = 7  # days before a road's trouble in which a good must have used it


@dataclass(frozen=True)
class RouteConfig:
    """A road between two towns, and the trading house that works it."""

    between: tuple[str, str]
    days: int  # how long a wagon takes
    carries: int  # most units that can set off each way in a day

    @property
    def id(self) -> str:
        return "-".join(self.between)

    def other(self, town: str) -> str:
        a, b = self.between
        return b if town == a else a


@dataclass(frozen=True)
class RouteShock:
    """Something that slows or closes a road for a while. Wagons already on it still arrive."""

    name: str
    route: str
    start: int
    duration: int
    factor: float  # share of what the road carries that still can set off

    def active(self, day: int) -> bool:
        return self.start <= day < self.start + self.duration


@dataclass(frozen=True)
class TradeConfig:
    """How trading houses behave. The same for every road."""

    coin: int = 400  # what a house starts with in each of its two towns, and keeps there
    margin: float = 0.1  # least gain, as a share of what the good costs, worth a journey
    buy_share: float = 0.5  # most of what people have to spare that one house buys in a day
    stock_days: int = 5  # a house stops sending a good when a town has this many days' use coming


@dataclass(frozen=True)
class FundConfig:
    """``[common_fund]``: towns pool part of their taxes, so that coin a town spends on its
    neighbours' goods finds its way back. Every ``every`` days, each town moves ``share`` of the
    way to having the same treasury for each person as the others."""

    every: int = 7
    share: float = 0.25


@dataclass(frozen=True)
class TravelConfig:
    """``[travel]``: what the player can take from town to town."""

    carries: int = 20  # units of goods in all. Coin weighs nothing


@dataclass(frozen=True)
class QuietConfig:
    """``[quiet]``: towns that nobody has been near for ``after`` days run by habit, which costs
    far less time (``questless.sim.quiet``)."""

    after: int = 120
    near: int = 1  # a player keeps towns this many roads away in full
    asleep: int | None = None  # days without a player near before one stops. ``None``: never


@dataclass(frozen=True)
class RealmConfig:
    name: str
    description: str
    seed: int
    days: int
    start: str  # where the player starts
    towns: Mapping[str, ScenarioConfig]
    routes: tuple[RouteConfig, ...]
    trade: TradeConfig = TradeConfig()
    shocks: tuple[RouteShock, ...] = ()
    fund: FundConfig | None = None  # ``None``: each town keeps what it collects
    travel: TravelConfig = field(default_factory=TravelConfig)
    players: PlayersConfig | None = None  # ``None``: one player
    quiet: QuietConfig | None = None  # ``None``: every town always runs in full
    promise: PromiseConfig | None = None  # what players are owed if whoever runs it stops
    wilds: WildsConfig | None = None  # ``None``: only the towns listed
    # Towns of the wilds. ``with_seed`` adds them to ``towns`` and their roads to ``routes``.
    wild: frozenset[str] = frozenset()


@dataclass(frozen=True, slots=True)
class Shipment:
    route: str
    origin: str
    to: str
    left: int
    arrives: int
    load: Mapping[str, int]  # goods and coin


@dataclass(frozen=True, slots=True)
class Cause:
    """One fact behind a quest. ``town`` is where it was measured, or ``None`` for a road."""

    town: str | None
    text: str
    evidence: Evidence | None = None  # of a town, which can be measured again
    road: str | None = None
    shock: str | None = None  # what slowed or closed the road


def load_realm(path: str | Path) -> RealmConfig:
    """Read a realm file. ``[realm] extends`` merges it over another, as for worlds.
    Each town's ``world`` is a path from the file's own folder, and its
    ``change`` is merged over that world as ``extends`` does."""
    path = Path(path).resolve()
    data = _read_realm(path, ())
    try:
        towns = data.get("towns")
        if isinstance(towns, Mapping):
            data["towns"] = {tid: _read_town(f"towns.{tid}", t) for tid, t in towns.items()}
        for kind, table in _kinds(data).items():
            where = f"wilds.kinds.{kind}"
            _keys(table, where, required={"world"}, optional={"change", "share"})
            world = _read_town(where, {k: v for k, v in table.items() if k != "share"})
            _kinds(data)[kind] = world | {k: table[k] for k in ("share",) if k in table}
        return parse_realm(data)
    except ConfigError as exc:
        raise ConfigError(f"{path}: {exc}") from None


def _kinds(data: Mapping[str, Any]) -> dict[str, Any]:
    """The ``[wilds.kinds]`` of a realm file, or none if it has the wrong form."""
    wilds = data.get("wilds")
    kinds = wilds.get("kinds") if isinstance(wilds, Mapping) else None
    return kinds if isinstance(kinds, dict) else {}


def _read_realm(path: Path, seen: tuple[Path, ...]) -> dict[str, Any]:
    if path in seen:
        raise ConfigError(f"{path}: circular 'extends'")
    data = read_toml(path)
    towns = data.get("towns")
    for town in [*(towns.values() if isinstance(towns, dict) else ()), *_kinds(data).values()]:
        if isinstance(town, dict) and isinstance(town.get("world"), str):
            town["world"] = str(path.parent / town["world"])  # from the file that says it
    top = data.get("realm")
    parent = top.pop("extends", None) if isinstance(top, dict) else None
    if parent is None:
        return data
    if not isinstance(parent, str):
        raise ConfigError(f"{path}: realm.extends: expected the path of a file, got {parent!r}")
    return _deep_merge(_read_realm((path.parent / parent).resolve(), (*seen, path)), data)


def _read_town(where: str, table: Any) -> dict[str, Any]:
    _keys(table, where, required={"world"}, optional={"name", "change"})
    if not isinstance(table["world"], str):
        raise ConfigError(f"{where}.world: expected the path of a world file")
    change = table.get("change", {})
    if not isinstance(change, Mapping):
        raise ConfigError(f"{where}.change: expected a table")
    if "credits" in change:
        raise ConfigError(f"{where}.change.credits: the engine writes these")
    world = _deep_merge(load_raw(table["world"]), change)
    return {"world": world, **{k: table[k] for k in ("name",) if k in table}}


def parse_realm(data: Mapping[str, Any]) -> RealmConfig:
    """A realm from its data, with each town's whole world in it."""
    _keys(
        data,
        "realm file",
        required={"realm", "towns", "routes"},
        optional={
            "trade",
            "travel",
            "shocks",
            "common_fund",
            "players",
            "quiet",
            "promise",
            "wilds",
        },
    )
    top = data["realm"]
    _keys(top, "realm", required={"name", "seed", "days"}, optional={"description", "start"})
    for key in ("name", "description"):
        if not isinstance(top.get(key, ""), str):
            raise ConfigError(f"realm.{key}: expected some text")
    if not isinstance(data["towns"], Mapping) or len(data["towns"]) < 2:
        raise ConfigError("towns: a realm needs at least two")
    seed = _int(top["seed"], "realm.seed")
    towns = {_name(tid, "towns"): _town(f"towns.{tid}", t) for tid, t in data["towns"].items()}
    start = _one_of(top.get("start", next(iter(towns))), towns, "realm.start")
    routes = _routes(data["routes"], towns)
    if "wilds" in data and "quiet" not in data:
        raise ConfigError("wilds: this needs a [quiet] table, or every town seen stays in full")
    config = with_seed(
        RealmConfig(
            name=top["name"],
            description=top.get("description", ""),
            seed=seed,
            days=_pos_int(top["days"], "realm.days"),
            start=start,
            towns=towns,
            routes=routes,
            trade=_trade(data.get("trade", {})),
            shocks=_shocks(data.get("shocks", []), routes, towns),
            fund=_fund(data["common_fund"]) if "common_fund" in data else None,
            travel=_travel(data.get("travel", {})),
            quiet=_quiet(data["quiet"]) if "quiet" in data else None,
            players=_shared(data["players"], towns) if "players" in data else None,
            promise=promise.parse_promise(data["promise"]) if "promise" in data else None,
            wilds=_wilds(data["wilds"], towns) if "wilds" in data else None,
        ),
        seed,
    )
    promise.check_promise(config)
    return config


def _town(where: str, table: Any) -> ScenarioConfig:
    _keys(table, where, required={"world"}, optional={"name"})
    cfg = parse_scenario(table["world"], source=where)
    if cfg.players is not None:
        raise ConfigError(
            f"{where}: [players] belongs in the realm file, not in a town's world (docs/REALMS.md)"
        )
    if cfg.promise is not None:
        raise ConfigError(
            f"{where}: [promise] belongs in the realm file, which makes one for every town "
            "(docs/OUTLIVING.md)"
        )
    if cfg.port is not None:
        raise ConfigError(
            f"{where}: a town in a realm can't have a [port] yet (docs/LINKED_WORLDS.md)"
        )
    if "name" not in table:
        return cfg
    if not isinstance(table["name"], str) or not table["name"].strip():
        raise ConfigError(f"{where}.name: expected some text")
    return dataclasses.replace(cfg, name=table["name"])


def _wilds(table: Any, towns: Mapping[str, Any]) -> WildsConfig:
    _keys(
        table,
        "wilds",
        required={"towns", "beside", "kinds"},
        optional={"days", "carries", "loops", "starts", "ends"},
    )
    count = _pos_int(table["towns"], "wilds.towns")
    if count > wild_lands.MOST:
        raise ConfigError(f"wilds.towns: must be at most {wild_lands.MOST:,}")
    if not isinstance(table["kinds"], Mapping) or not table["kinds"]:
        raise ConfigError("wilds.kinds: expected at least one, written as [wilds.kinds.farms]")
    kinds = {}
    for kind, k in sorted(table["kinds"].items()):
        where = f"wilds.kinds.{_name(kind, 'wilds.kinds')}"
        _keys(k, where, required={"world"}, optional={"share"})
        cfg = _town(where, {"world": k["world"]})
        if why := quiet.never(cfg):
            raise ConfigError(f"{where}: {why}, so a town of the wilds can't have them yet")
        kinds[kind] = KindConfig(
            cfg, _up_to(MOST, _pos_int(k.get("share", 1), f"{where}.share"), f"{where}.share")
        )
    default = WildsConfig(count, _one_of(table["beside"], towns, "wilds.beside"), kinds)
    days = table.get("days", default.days)
    if not isinstance(days, list | tuple) or len(days) != 2:
        raise ConfigError("wilds.days: expected the shortest and the longest, such as [1, 3]")
    low, high = (_up_to(MOST, _pos_int(d, "wilds.days"), "wilds.days") for d in days)
    if low > high:
        raise ConfigError("wilds.days: the shortest comes first")
    return dataclasses.replace(
        default,
        days=(low, high),
        carries=_up_to(MOST, table.get("carries", default.carries), "wilds.carries"),
        loops=_fraction(table.get("loops", default.loops), "wilds.loops"),
        starts=_words(table.get("starts", default.starts), "wilds.starts", _START),
        ends=_words(table.get("ends", default.ends), "wilds.ends", _END),
    )


# Parts of a name, from which a town's id is made.
_START = re.compile(r"[A-Za-z][A-Za-z0-9 '-]{0,39}")
_END = re.compile(r"[A-Za-z0-9 '-]{0,40}")


def _words(value: Any, where: str, form: re.Pattern[str]) -> tuple[str, ...]:
    if not isinstance(value, list | tuple) or not value:
        raise ConfigError(f"{where}: expected a list of words")
    for word in value:
        if not isinstance(word, str) or not form.fullmatch(word):
            raise ConfigError(
                f"{where}: {word!r} must be at most 40 letters A to Z, digits, spaces, hyphens or "
                "apostrophes" + (", starting with a letter" if form is _START else "")
            )
    return tuple(value)


def _list(value: Any, where: str) -> list[Any]:
    if not isinstance(value, list | tuple):
        raise ConfigError(f"{where}: expected a list, written as [[{where}]]")
    return list(value)


def _ends(value: Any, towns: Mapping[str, Any], where: str) -> tuple[str, str]:
    if not isinstance(value, list | tuple) or len(value) != 2 or value[0] == value[1]:
        raise ConfigError(f"{where}: expected two different towns")
    a, b = (_one_of(t, towns, where) for t in value)
    return a, b


def _routes(value: Any, towns: Mapping[str, Any]) -> tuple[RouteConfig, ...]:
    out: list[RouteConfig] = []
    joined: set[frozenset[str]] = set()
    for i, r in enumerate(_list(value, "routes")):
        where = f"routes[{i}]"
        _keys(r, where, required={"between", "days", "carries"})
        ends = _ends(r["between"], towns, f"{where}.between")
        if frozenset(ends) in joined:
            raise ConfigError(f"{where}: {ends[0]} and {ends[1]} already have a road")
        joined.add(frozenset(ends))
        out.append(
            RouteConfig(
                between=ends,
                days=_up_to(MOST, _pos_int(r["days"], f"{where}.days"), f"{where}.days"),
                carries=_up_to(MOST, r["carries"], f"{where}.carries"),
            )
        )
    return tuple(out)


def _up_to(most: int, value: Any, where: str) -> int:
    if (number := _nonneg_int(value, where)) > most:
        raise ConfigError(f"{where}: must be at most {most:,}")
    return number


def _trade(table: Any) -> TradeConfig:
    default = TradeConfig()
    _keys(table, "trade", required=set(), optional={f.name for f in dataclasses.fields(default)})
    return TradeConfig(
        coin=_nonneg_int(table.get("coin", default.coin), "trade.coin"),
        margin=_at_least(table.get("margin", default.margin), 0.0, "trade.margin"),
        buy_share=_fraction(table.get("buy_share", default.buy_share), "trade.buy_share"),
        stock_days=_up_to(
            MOST,
            _pos_int(table.get("stock_days", default.stock_days), "trade.stock_days"),
            "trade.stock_days",
        ),
    )


def _shared(table: Any, towns: Mapping[str, ScenarioConfig]) -> PlayersConfig:
    for town_id, cfg in towns.items():
        if cfg.max_buy_share >= 1:
            raise ConfigError(
                f"towns.{town_id}: with [players], player.max_buy_share must be below 1. "
                "It is the most of a day's stock that all of them may buy together"
            )
    return _players(table)


def _travel(table: Any) -> TravelConfig:
    _keys(table, "travel", required=set(), optional={"carries"})
    return TravelConfig(_up_to(MOST, table.get("carries", TravelConfig.carries), "travel.carries"))


def _quiet(table: Any) -> QuietConfig:
    default = QuietConfig()
    _keys(table, "quiet", required=set(), optional={"after", "near", "asleep"})
    after = _pos_int(table.get("after", default.after), "quiet.after")
    asleep = _pos_int(table["asleep"], "quiet.asleep") if "asleep" in table else None
    if asleep is not None and asleep <= after:
        raise ConfigError("quiet.asleep: must be more than quiet.after, since towns go quiet first")
    return QuietConfig(after, _nonneg_int(table.get("near", default.near), "quiet.near"), asleep)


def _fund(table: Any) -> FundConfig:
    default = FundConfig()
    _keys(table, "common_fund", required=set(), optional={"every", "share"})
    return FundConfig(
        every=_pos_int(table.get("every", default.every), "common_fund.every"),
        share=_fraction(table.get("share", default.share), "common_fund.share"),
    )


def _shocks(
    value: Any, routes: tuple[RouteConfig, ...], towns: Mapping[str, Any]
) -> tuple[RouteShock, ...]:
    out = []
    for i, sh in enumerate(_list(value, "shocks")):
        where = f"shocks[{i}]"
        _keys(sh, where, required={"name", "between", "start", "duration", "factor"})
        ends = set(_ends(sh["between"], towns, f"{where}.between"))
        route = next((r.id for r in routes if set(r.between) == ends), None)
        if route is None:
            raise ConfigError(f"{where}.between: no road joins these towns")
        if not isinstance(sh["name"], str) or not sh["name"].strip():
            raise ConfigError(f"{where}.name: expected some text")
        out.append(
            RouteShock(
                name=sh["name"],
                route=route,
                start=_nonneg_int(sh["start"], f"{where}.start"),
                duration=_pos_int(sh["duration"], f"{where}.duration"),
                factor=_fraction(sh["factor"], f"{where}.factor"),
            )
        )
    return tuple(out)


def with_seed(config: RealmConfig, seed: int) -> RealmConfig:
    """The realm with another seed. Each town's comes from it and the town's id, so a town rolls
    the same dice whatever other towns there are. Lays out the ``[wilds]`` too, which differ with
    the seed."""

    def of(town_id: str) -> int:
        return int.from_bytes(hashlib.sha256(f"{seed}:{town_id}".encode()).digest()[:4], "big")

    listed, routes = _listed(config)
    towns = {t: dataclasses.replace(c, seed=of(t)) for t, c in listed.items()}
    if (wilds := config.wilds) is None:
        return dataclasses.replace(config, seed=seed, towns=towns, routes=routes, wild=frozenset())
    places, roads = wild_lands.lay_out(wilds, seed, towns)
    for p in places:
        world = wilds.kinds[p.kind].world
        towns[p.id] = dataclasses.replace(world, seed=of(p.id), name=p.name)
    routes += tuple(RouteConfig((a, b), days, wilds.carries) for a, b, days in roads)
    wild = frozenset(p.id for p in places)
    return dataclasses.replace(config, seed=seed, towns=towns, routes=routes, wild=wild)


def _listed(config: RealmConfig) -> tuple[dict[str, ScenarioConfig], tuple[RouteConfig, ...]]:
    """The towns and roads that the file lists, without the wilds."""
    towns = {t: c for t, c in config.towns.items() if t not in config.wild}
    return towns, tuple(r for r in config.routes if config.wild.isdisjoint(r.between))


def realm_dict(config: RealmConfig) -> dict[str, Any]:
    """``parse_realm(realm_dict(config)) == config``. A save carries this."""
    towns, routes = _listed(config)  # the seed gives the rest
    ends = {r.id: list(r.between) for r in routes}
    return {
        "realm": {
            "name": config.name,
            "description": config.description,
            "seed": config.seed,
            "days": config.days,
            "start": config.start,
        },
        "towns": {t: {"world": to_dict(c)} for t, c in towns.items()},
        "routes": [
            {"between": list(r.between), "days": r.days, "carries": r.carries} for r in routes
        ],
        "trade": dataclasses.asdict(config.trade),
        "shocks": [
            {
                "name": s.name,
                "between": ends[s.route],
                "start": s.start,
                "duration": s.duration,
                "factor": s.factor,
            }
            for s in config.shocks
        ],
        "travel": dataclasses.asdict(config.travel),
        **({"quiet": _quiet_dict(config.quiet)} if config.quiet else {}),
        **({"players": dataclasses.asdict(config.players)} if config.players else {}),
        **({"common_fund": dataclasses.asdict(config.fund)} if config.fund else {}),
        **({"promise": promise.promise_dict(config.promise)} if config.promise else {}),
        **({"wilds": _wilds_dict(config.wilds)} if config.wilds else {}),
    }


def _quiet_dict(rules: QuietConfig) -> dict[str, Any]:
    return {k: v for k, v in dataclasses.asdict(rules).items() if v is not None}


def _wilds_dict(wilds: WildsConfig) -> dict[str, Any]:
    kinds = {k: {"world": to_dict(c.world), "share": c.share} for k, c in wilds.kinds.items()}
    plain = {f.name: getattr(wilds, f.name) for f in dataclasses.fields(wilds)}
    lists = {k: list(v) for k, v in plain.items() if isinstance(v, tuple)}
    return plain | lists | {"kinds": kinds}


class _NoWhatIf:
    def _no_what_if(self, *args: Any, **kwargs: Any) -> Any:
        """These replay one town with something left out. Its neighbours would have traded
        differently, so the answer would be wrong."""
        raise ActionError("what-if replays don't work for a town in a realm yet")

    but_for = tested_causes = story_effect = law_effect = _no_what_if
    without_help = post_record = _no_what_if


class TownSeat(_NoWhatIf, Seat):
    """One town as one of several players sees it (``PlayerInRealm.town``)."""

    def __init__(self, town: Town, player_id: str) -> None:
        self._sim, self._player_id = town, player_id

    def __getattr__(self, name: str) -> Any:
        """The world is asked for each time: a town that slept has a new one when it wakes."""
        if name != "world":
            raise AttributeError(name)
        return self._sim.world

    def _signer(self, player_id: str) -> signing.Signs:
        return self._sim._signer(player_id)


class Town(_NoWhatIf, Simulation):
    """One town of a realm. It has a simulation's methods, except that only the realm moves time
    and saves. A player acts in the town where they are. In a realm that several share, whoever
    runs it can act in any town."""

    def __init__(self, realm: Realm, town_id: str, world: World) -> None:
        super().__init__(world)
        self.realm, self.id = realm, town_id
        self._packed: bytes | None = None  # the world and its events, while the town sleeps

    @classmethod
    def asleep(cls, realm: Realm, town_id: str, packed: bytes) -> Town:
        """A sleeping town from what was kept of it."""
        town = cls.__new__(cls)
        town.realm, town.id, town._packed = realm, town_id, packed
        town.put_away()
        return town

    def pack(self) -> None:
        """Keep the town as a small block of bytes. Whoever reads it gets it unpacked."""
        self.world.ledger.journal.clear()  # recent entries, which no rule reads
        self._packed = snapshot.pack((self.world, self._log))
        self.put_away()

    def put_away(self) -> None:
        """Let go of what was unpacked to be read."""
        assert self._packed is not None
        self._twin = self._tester = None
        self.__dict__.pop("world", None)
        self.__dict__.pop("_log", None)

    def unpack(self) -> None:
        assert self._packed is not None
        (self.world, self._log), self._packed = snapshot.unpack(self._packed), None

    def __getattr__(self, name: str) -> Any:  # only for what isn't there, so a packed town's
        packed = self.__dict__.get("_packed")
        if name not in ("world", "_log") or packed is None:
            raise AttributeError(name)
        self.world, self._log = snapshot.unpack(packed)
        self.realm._opened.add(self.id)
        return self.__dict__[name]

    def _act(
        self,
        player: str | None,
        action: str,
        args: dict[str, Any],
        signed: dict[str, str] | None = None,
    ) -> Any:
        if self.realm.moving:  # votes and dice acting by themselves; a replay does them again
            return super()._act(player, action, args)
        if action == "join":
            raise ActionError("players join the whole realm: realm.join(player_id)")
        if player is None:
            check_name(self.realm.people, action, args)
        who = player
        shared = self.realm.shared
        if shared and who is None and action in IN_A_NAME and isinstance(args.get("by"), str):
            who = args["by"]  # the host says what somebody did, so they must be here to do it
        if (person := self.realm.people.get(who)) is not None and person.here != self.id:
            at = f"on the road to {person.trip.to}" if person.trip else f"in {person.here}"
            raise ActionError(f"you are {at}, so you can't do this in {self.id}")
        if self.id in self.realm.asleep:
            raise ActionError(f"{self.id} is asleep: nobody has been near it for a long time")
        entry = {"tick": self.day, "town": self.id, "action": action, "args": args}
        if player is not None:
            entry["player"] = player
        kept = json.loads(json.dumps(entry))  # the log must not change if the caller's table does
        self.realm._check_signed(player, action, args, signed)
        result = super()._act(player, action, args)
        self.realm._note(kept, signed)
        return result

    def _signer(self, player_id: str) -> signing.Signs:
        return self.realm.people[player_id]  # the same in every town

    def _apply(
        self,
        player: str | None,
        action: str,
        args: dict[str, Any],
        signed: dict[str, str] | None = None,
    ) -> Any:
        result = super()._apply(player, action, args, signed)
        self.realm._heard(self)
        return result

    def join(self, player_id: str, *, with_role: bool = False) -> Seat:
        raise ActionError("players join the whole realm: realm.join(player_id)")

    def seat(self, player_id: str) -> Seat:
        if player_id not in self.world.players:
            raise UnknownIdError(f"{player_id!r} hasn't been to {self.id}")
        return TownSeat(self, player_id)

    def step(self, days: int = 1) -> list[str]:
        raise ActionError("the towns of a realm move together: realm.step(days)")

    def save(self, path: str | Path, *, quick: bool = False) -> Path:
        raise ActionError("a town is saved with its realm: realm.save(path)")

    def save_snapshot(self, path: str | Path) -> None:
        raise ActionError("a town is saved with its realm: realm.save(path)")

    def bug_report(self, note: str, observation: dict[str, Any] | None = None) -> dict[str, Any]:
        raise ActionError("a town can't be reported without its realm: realm.save(path)")


@dataclass
class Asleep:
    """What the realm needs to know of a town that sleeps, so that it can stay packed."""

    since: int
    state_hash: str
    crossed: Counter[str]  # units that have left the town less those that came
    summary: dict[str, Any]
    people: dict[str | None, tuple[dict[str, int], int]]  # what each player has there, and the
    # jobs of theirs that ran out. ``None`` is the player of a realm that nobody shares


@dataclass
class Person:
    """Where a player is. In a realm with one player, there is one, under the key ``None``."""

    here: str | None  # ``None`` on the road
    trip: Shipment | None = None
    standing: dict[str, Any] = field(default_factory=dict)  # their right to jobs, on the road
    told: int = 0  # jobs that ran out while they were away and that they have paid for
    public: str | None = None  # the key they sign with, in every town (questless.signing)
    chain: str = ""


class PlayerInRealm:
    """A realm as one of several players sees it (``Realm.join``)."""

    def __init__(self, realm: Realm, player_id: str) -> None:
        self._realm, self.id = realm, player_id

    @property
    def here(self) -> str | None:
        return self._realm.people[self.id].here

    def town(self, town_id: str | None = None) -> Seat:
        """Their seat in the town where they are, or in one where they have been."""
        town_id = self.here if town_id is None else town_id
        if town_id is None:
            raise ActionError("you are on the road")
        town = self._realm.towns.get(town_id)
        if town is None or self.id not in town.world.players:
            # The same answer whether or not it has been made, or it would tell where others went.
            raise UnknownIdError(f"{self.id!r} hasn't been to {town_id}")
        return town.seat(self.id)

    def travel(
        self, to: str, goods: Mapping[str, int] | None = None, coin: int | None = None
    ) -> int:
        return self._realm.travel(to, goods, coin, player=self.id)

    def sign_with(self, public: str, fresh: str) -> None:
        """Show the realm the public half of a key. From then on nothing counts as theirs, in any
        town or on the way, unless it's signed with the secret half (docs/SHARED_WORLDS.md)."""
        self._realm._sign_with(self.id, {"public": public, "fresh": fresh})

    def act_signed(self, signed: dict[str, str]) -> Any:
        """Do what this player signed, where they are. ``travel`` and ``sign_with`` are signed like
        any other action."""
        try:
            said = signing.read(signed)
        except signing.SigningError as exc:
            raise ActionError(str(exc)) from exc
        action, args = said["action"], said["args"]
        if action == "sign_with":
            return self._realm._sign_with(self.id, args, signed)
        if action == "travel":
            if "to" not in args or set(args) - {"to", "goods", "coin"}:
                raise ActionError("travel takes: to, and if you like goods and coin")
            return self._realm.travel(**args, player=self.id, signed=signed)
        return self.town().act_signed(signed)

    def player(self) -> dict[str, Any]:
        return self._realm.player(self.id)

    def events(self, since: int = 0) -> list[dict[str, Any]]:
        """What this player may know has happened, in every town they had been to by then."""
        return self._realm.events(since, player=self.id)


@dataclass(frozen=True, slots=True)
class News:
    """One event of a realm (``Realm.events``)."""

    event: Mapping[str, Any]
    town: str | None  # ``None``: about the whole realm
    been: int  # how many players had been to that town. They are kept in the order they came


@dataclass
class Realm:
    config: RealmConfig
    towns: dict[str, Town] = field(init=False)  # those made so far (``[wilds]``)
    on_the_road: list[Shipment] = field(default_factory=list, init=False)
    shipments: list[Shipment] = field(default_factory=list, init=False)  # every one ever sent
    actions: list[dict[str, Any]] = field(default_factory=list, init=False)  # the player's
    people: dict[str | None, Person] = field(default_factory=dict, init=False)
    near: dict[str, int] = field(default_factory=dict, init=False)  # last day anybody was near
    moving: bool = field(default=False, init=False)  # true while a day is being simulated
    day: int = field(default=0, init=False)
    asleep: dict[str, Asleep] = field(default_factory=dict, init=False)  # towns whose day stopped
    slept: list[tuple[str, int, int]] = field(default_factory=list, init=False)  # town, from, to
    standing: Standing = field(default_factory=Standing, init=False)  # how its promise stands
    news: list[News] | None = field(default=None, init=False)  # once somebody follows it
    _told: dict[str, int] = field(default_factory=dict, init=False)  # events heard, by town
    _seen: dict[str, tuple[int, list[News]]] = field(default_factory=dict, init=False)
    _drafts: dict[str, Simulation] = field(default_factory=dict, init=False)  # ``work_ahead``
    _making: str | None = field(default=None, init=False)  # the town whose past is under way
    _opened: set[str] = field(default_factory=set, init=False)  # sleeping, but unpacked to read
    _roads: dict[str, list[RouteConfig]] = field(default_factory=dict, init=False)  # by town

    def __post_init__(self) -> None:
        self.config = with_seed(self.config, self.config.seed)  # it may have been replaced
        self._roads = {t: [] for t in self.config.towns}
        for route in self.config.routes:
            for town_id in route.between:
                self._roads[town_id].append(route)
        if self.config.players is None:
            self.people[None] = Person(self.config.start)
        self.towns = {t: self._new_town(t) for t in sorted(_listed(self.config)[0])}

    def _new_town(self, town_id: str) -> Town:
        """A town as it is on day 0."""
        return Town(self, town_id, build_world(self._local(town_id)))

    def _local(self, town_id: str) -> ScenarioConfig:
        """A town's own rules, with what the realm adds."""
        start, rules = self.config.start, self.config.players
        wallet = self.config.towns[start].player_wallet
        return dataclasses.replace(
            self.config.towns[town_id],
            traders={r.id: self.config.trade.coin for r in self._routes_of(town_id)},
            player_wallet=wallet if rules is not None or town_id == start else 0,
            players=rules,
            newcomers=town_id == start,
        )

    @classmethod
    def from_file(cls, realm: str | Path | RealmConfig, *, seed: int | None = None) -> Realm:
        """``realm`` is a path to a TOML file, a built-in realm's name such as
        ``"three_valleys"``, or a parsed config."""
        cfg = realm if isinstance(realm, RealmConfig) else load_realm(find_realm(realm))
        return cls(cfg if seed is None else with_seed(cfg, seed))

    # --- time -----------------------------------------------------------------------------------

    def step(self, days: int = 1) -> dict[str, list[str]]:
        """Advance every town ``days``. Returns the ids of quests posted meanwhile, by town. For a
        town of the wilds made meanwhile, they are the quests that were open when it was made."""
        if days < 0:
            raise ValueError("Days must be non-negative")
        posted: dict[str, list[str]] = {t: [] for t in self.towns}
        for _ in range(days):
            for town_id in self._opened:
                self.towns[town_id].put_away()
            self._opened.clear()
            self.moving = True
            heard = len(self.news or [])
            try:
                for town_id, town in self._awake().items():
                    posted[town_id] += Simulation.step(town)
                    self._heard(town)
                self.day += 1
                for town_id in self._hush():
                    posted[town_id] = [c.id for c in self.towns[town_id].world.contracts.live()]
                self._arrive()
                self._trade()
                self._share_taxes()
                if self.news is not None:
                    # One town can already tell of the new morning when the next ends the old day.
                    self.news[heard:] = sorted(self.news[heard:], key=lambda n: n.event["day"])
            finally:
                self.moving = False
            self.check()
        return posted

    # --- events ---------------------------------------------------------------------------------

    def events(self, since: int = 0, *, player: str | None = None) -> list[dict[str, Any]]:
        """What happened in every town, oldest first, after event number ``since``. It is
        ``Simulation.events`` with a ``town`` in each, which is ``None`` for news of the whole
        realm. ``player`` gives what that player may know: public events of towns they had been to
        by then, the whole past of the town where everybody starts, and what they did themselves.
        The first call on a realm already under way replays it once."""
        seen, first = self._news_for(player), max(since, 0)
        return [
            copy.deepcopy({**n.event, "seq": i, "town": n.town})
            for i, n in enumerate(seen[first:], first + 1)
        ]

    def event_count(self, player: str | None = None) -> int:
        """The number of the latest event, 0 if there are none."""
        return len(self._news_for(player))

    def _news_for(self, player: str | None) -> list[News]:
        self.follow()
        assert self.news is not None
        if player is None:
            return self.news
        self.seat(player)
        # What somebody may see of an old event never changes, so only the new ones need a look.
        upto, seen = self._seen.get(player, (0, []))
        if upto == len(self.news):
            return seen
        order = {t: self._visitors(t) for t in self.towns}
        # Their place among those who came to each town: an event is theirs to read from then on.
        came = {t: names.index(player) for t, names in order.items() if player in names}

        def may_see(n: News) -> bool:
            if n.town is None or n.event.get("player") == player:
                return True
            if n.event["type"] in PRIVATE:
                return False
            return n.town == self.config.start or came.get(n.town, n.been) < n.been

        seen += [n for n in self.news[upto:] if may_see(n)]
        self._seen[player] = len(self.news), seen
        return seen

    def follow(self) -> None:
        """Keep the realm's events from now on, and collect those of the past."""
        if self.news is not None:
            return
        if self.day or self.actions:
            past = Realm.from_save(self.to_save(), follow=True)
            self.news, self._told, self._seen = past.news, past._told, {}
            for town_id, town in self.towns.items():  # and each town's own, which are the same
                if town_id in self.asleep:
                    town._packed = past.towns[town_id]._packed
                    town.put_away()
                else:
                    town._log = past.towns[town_id]._log
            self._opened.clear()
            return
        self.news = []
        for town in self.towns.values():
            self._heard(town)

    def _heard(self, town: Town) -> None:
        """Note a town's new events, but not each day that ended in the past of one just made."""
        if self.news is None:
            return
        events = town._events()
        been = len(town.world.players)
        self.news += [
            News(e, town.id, been)
            for e in events[self._told.get(town.id, 0) :]
            if not (town.id == self._making and e["type"] == "day.ended")
        ]
        self._told[town.id] = len(events)

    # --- the founding promise -------------------------------------------------------------------

    # What ``questless.promise`` and ``questless.ark`` ask of a world.
    @property
    def tick(self) -> int:
        return self.day

    @property
    def original(self) -> RealmConfig:
        """The rules it began with. A vote changes those of a town, never the realm's."""
        return self.config

    @property
    def players(self) -> list[str]:
        return [p for p in self.people if p is not None]

    def act(self, action: str, **args: Any) -> Any:
        """What whoever runs the realm does for all of it, to keep its ``[promise]``: ``check_in``,
        ``announce_end``, ``call_off_end``, ``hand_over`` and ``copy_taken``, with the same
        arguments as in one world. So is ``unlock``, for a player who lost the key they sign with.
        Anything else is done in a town: ``realm.town(town_id).act(...)``."""
        if action == "unlock":
            if set(args) != {"who", "why"}:
                raise ActionError("unlock takes: who and why")
            give_up(self.people, args["who"], args["why"])
            self._note({"tick": self.day, "action": action, "args": args})
            return args["who"]
        if action not in promise.ACTIONS:
            raise ActionError(f"{action!r} is done in a town: realm.town(town_id)")
        entry = {"tick": self.day, "action": action, "args": args}
        kept = json.loads(json.dumps(entry))  # the log must not change if the caller's table does
        ending, keepers = self.standing.ending, len(self.standing.keepers)
        try:
            result = getattr(promise, action)(self, **args)
        except ConfigError as exc:
            raise ActionError(str(exc)) from exc
        self.actions.append(kept)
        if self.news is not None:
            now, new = self.standing.ending, self.standing.keepers[keepers:]
            for day, type_, text, data in promise_news(now, ending, new, self.day):
                about = {"day": day, "type": type_, "subject": None, "text": text, "data": data}
                self.news.append(News(about, None, 0))
        if action == "hand_over":
            assert self.config.promise is not None  # or that would have been refused
            keeper = self.standing.keepers[-1]
            for p in self.people.values():
                if p.public is not None:  # what's signed for a copy is no good in the original
                    p.chain = signing.after_handover(p.chain, result, keeper.since, keeper.origin)
            passes = {"to": self.config.promise.power_passes_to, "keeper": result}
            for town in self._awake().values():  # one with votes never sleeps
                if town.world.config.steering is not None:
                    town._apply(None, "pass_power", passes)
        return result

    def promise(self, today: date | None = None) -> dict[str, Any]:
        """What players were promised, in words and as settings, and how it stands. ``today`` is
        the real day, for telling whether an end has come."""
        return dict(promise.public(self, today or promise.today()))

    def may_copy(self, player_id: str, today: date | None = None) -> bool:
        """Whether the promise lets a player take a whole copy (``questless.ark``) today."""
        self.seat(player_id)
        return promise.may_copy(self, player_id, today or promise.today())

    # --- players --------------------------------------------------------------------------------

    @property
    def shared(self) -> bool:
        return self.config.players is not None

    @property
    def here(self) -> str | None:
        """The player's town, or ``None`` on the road. In a shared realm: ``seat(id).here``."""
        return self._person(None).here

    @property
    def journey(self) -> Shipment | None:
        return self._person(None).trip

    def join(self, player_id: str, *, with_role: bool = False) -> PlayerInRealm:
        """Add a player to a realm with ``[players]``. They begin in the realm's ``start`` town with
        its starting coin, once. ``with_role`` allows an id that any town's ``[steering]`` gives a
        part to, or that the ``[promise]`` names as a successor. A realm with a promise needs a
        first sign of life before anybody joins, because without one it counts as abandoned."""
        if not self.shared:
            raise ActionError("this realm has one player (it has no [players] table)")
        if not isinstance(player_id, str):
            raise ActionError(f"player_id: expected a name, got {player_id!r}")
        if not isinstance(with_role, bool):
            raise ActionError("with_role: expected true or false")
        for town_id, town in self._awake().items():  # one with votes never sleeps
            if player_id in steering.named(town.world.config.steering) and not with_role:
                raise ActionError(
                    f"{player_id!r} has a part in steering {town_id}. To give it to this player, "
                    "set with_role"
                )
        if self.config.promise:
            if player_id in self.config.promise.successors and not with_role:
                raise ActionError(
                    f"{player_id!r} may carry this realm on and take a copy of it. To give that to "
                    "this player, set with_role"
                )
            if self.standing.last_sign is None:
                raise ActionError(
                    "this realm made a promise, so give a sign of life before anybody joins: "
                    'realm.act("check_in", today="2032-01-01"), with today\'s real date'
                )
        start = self.config.start
        args = {"player_id": player_id, **({"with_role": True} if with_role else {})}
        self.towns[start]._apply(None, "join", args)
        if self.towns[start].world.quiet is not None:
            self._wake(start)
        self.actions.append({"tick": self.day, "town": start, "action": "join", "args": args})
        self.people[player_id] = Person(start)
        return PlayerInRealm(self, player_id)

    def seat(self, player_id: str) -> PlayerInRealm:
        """The seat of somebody who has joined."""
        if not isinstance(player_id, str) or player_id not in self.people:
            raise UnknownIdError(f"unknown player {player_id!r}")
        return PlayerInRealm(self, player_id)

    def _person(self, player: str | None) -> Person:
        if player is not None and (not isinstance(player, str) or player not in self.people):
            raise ActionError(f"no player {player!r}")
        if player not in self.people:
            raise ActionError("several people share this realm, so say who: realm.seat(player_id)")
        return self.people[player]

    def travel(
        self,
        to: str,
        goods: Mapping[str, int] | None = None,
        coin: int | None = None,
        *,
        player: str | None = None,
        signed: dict[str, str] | None = None,
    ) -> int:
        """The player sets off by road for the town ``to``, with ``goods`` and with ``coin`` (all
        they have unless you say). The rest stays theirs in the town they leave, and so do the jobs
        they took on there, with their deadlines. Returns the day they arrive.
        Raises ``UnknownIdError`` for a town the realm doesn't have."""
        person = self._person(player)
        if person.here is None:
            raise ActionError("you are already on the road")
        origin = person.here
        if not isinstance(to, str):
            raise ActionError(f"to: expected a town's id, got {to!r}")
        if goods is not None and not isinstance(goods, Mapping):
            raise ActionError(f"goods: expected units by good, got {goods!r}")
        here = self.town(origin)
        if to not in self.config.towns:
            raise UnknownIdError(f"unknown town {to!r}")
        route = next((r for r in self._routes_of(origin) if to in r.between), None)
        if route is None or to == origin:
            raise ActionError(f"no road leads from {origin} to {to}")
        if not self.road_factor(route.id):
            raise ActionError(f"the road from {origin} to {to} is closed")
        load = dict(goods or {})
        for good, qty in load.items():
            if (
                not isinstance(good, str)
                or good not in here.world.goods
                or good not in self.config.towns[to].goods
            ):
                raise ActionError(f"{good!r} isn't a good that both towns know")
            if type(qty) is not int or qty < 1:
                raise ActionError(f"goods: expected a whole number above 0 of {good}, got {qty!r}")
        if sum(load.values()) > (most := self.config.travel.carries):
            raise ActionError(f"you can carry at most {most} units of goods")
        purse = here.world.ledger.balance(_account(player), Asset.COIN)
        if coin is not None and (type(coin) is not int or not 0 <= coin <= purse):
            raise ActionError(f"can't take {coin!r} coin: you have {purse}")
        load = dict(sorted(load.items()))
        args = {"to": to, "goods": dict(load), "coin": coin}
        self._check_signed(player, "travel", args, signed)
        if taken := purse if coin is None else coin:
            load[str(Asset.COIN)] = taken
        who = {} if player is None else {"who": player}
        here._apply(None, "set_off", {"to": to, "load": load, **who})
        arrives = self.day + route.days
        person.here = None
        person.trip = Shipment(route.id, origin, to, self.day, arrives, load)
        entry = {"tick": self.day, "town": origin, "action": "travel", "args": args}
        if player is not None:
            person.standing = players.standing(here.world.players[player])
            entry["player"] = player
        self._note(entry, signed)
        return arrives

    # --- signing (questless.signing) ------------------------------------------------------------

    def _sign_with(
        self, player: str | None, args: dict[str, Any], signed: dict[str, str] | None = None
    ) -> None:
        if player is None:
            raise ActionError("this world has one player, so nobody else can act as them")
        if set(args) != {"public", "fresh"}:
            raise ActionError("sign_with takes: public and fresh")
        person = self._person(player)
        self._check_signed(player, "sign_with", args, signed)
        try:
            signing.begin(person, self.config.name, player, **args, log=self.actions)
        except signing.SigningError as exc:
            raise ActionError(str(exc)) from exc
        entry = {"tick": self.day, "action": "sign_with", "args": dict(args), "player": player}
        self._note(entry, signed)

    def _check_signed(
        self, player: str | None, action: str, args: dict[str, Any], signed: Any
    ) -> None:
        """A town knows nothing of signatures: a player has one key for all of them."""
        if player is None:
            if signed is not None:
                raise ActionError("only a player signs what they do")
            return
        try:
            if signed is not None and action == "travel":  # written out as the log has it
                said = signing.read(signed)["args"]
                goods = {} if said.get("goods") is None else said["goods"]
                if signing.same({"to": None, "coin": None, **said, "goods": goods}, args):
                    args = said
            signing.require(
                self._person(player), player, self.day, action, args, signed, action in IN_A_NAME
            )
        except signing.SigningError as exc:
            raise ActionError(str(exc)) from exc

    def _note(self, entry: dict[str, Any], signed: dict[str, str] | None = None) -> None:
        """Write down what was done, and tell everybody if it was about signing."""
        if signed is not None:
            entry["signed"] = dict(signed)
            self.people[entry["player"]].chain = signing.next_link(signed["text"])
        self.actions.append(entry)
        if self.news is not None and (heard := signing.news(entry)):
            type_, who, text, data = heard
            about = {"day": self.day, "type": type_, "subject": who, "text": text, "data": data}
            self.news.append(News({**about, "player": who}, None, 0))

    def _arrive(self) -> None:
        """Whoever is due comes into town, and each town hears what became of the jobs that people
        there hold in other towns."""
        for player, person in self.people.items():
            trip = person.trip
            if trip is not None and trip.arrives <= self.day:
                args: dict[str, Any] = {"origin": trip.origin, "load": dict(trip.load)}
                if player is not None:
                    args |= {"who": player, "standing": person.standing}
                self.towns[trip.to]._apply(None, "arrive", args)
                person.here, person.trip, person.standing = trip.to, None, {}
            if player is not None and person.here is not None:
                self._job_news(player, person, person.here)

    def _job_news(self, player: str, person: Person, here: str) -> None:
        me, worlds = players.account(player), {t: w.world for t, w in self._awake().items()}
        held = sum(
            players.jobs_held(world, me)
            for town_id, world in worlds.items()
            if town_id != here and player in world.players
        )
        ran_out = sum(w.players[player].ran_out for w in worlds.values() if player in w.players)
        # Nobody holds a job in a town that sleeps, but some may have run out before.
        ran_out += sum(a.people[player][1] for a in self.asleep.values() if player in a.people)
        news = ran_out - person.told
        if news or held != worlds[here].players[player].elsewhere:
            args = {"who": player, "ran_out": news, "elsewhere": held}
            self.towns[here]._apply(None, "job_news", args)
            person.told = ran_out

    def _wake(self, town_id: str) -> None:
        self.towns[town_id]._apply(None, "wake", {})
        self.near[town_id] = self.day

    def _make(self, town_id: str) -> None:
        """Make a town of the wilds that somebody is near for the first time, with the past it had
        on its own: no wagon came, because nobody had been to the towns around it. It follows from
        the town's seed and the day alone, whatever else happened in the realm."""
        past = self._drafts.pop(town_id, None) or self._day_0(town_id)
        self._live(past, self.day, self.day)
        self.towns[town_id] = town = Town(self, town_id, past.world)
        town._log = past._log
        self._making = town_id
        self._heard(town)
        self._making = None

    def _day_0(self, town_id: str) -> Simulation:
        sim = Simulation(build_world(self._local(town_id)))
        if self.news is not None:
            sim._events()  # keep them from the start
        return sim

    def _live(self, past: Simulation, upto: int, seen: int | None = None) -> None:
        """Live the past of a town on its own up to a day. ``seen`` is the day somebody gets near,
        or ``None`` if that is still more than ``SETTLED`` days after ``upto``."""
        rules = self.config.quiet
        assert rules is not None  # or the realm wouldn't have been read
        world = past.world
        while past.day < upto:
            soon = seen is not None and seen - past.day <= SETTLED
            if world.quiet is not None:
                if soon:
                    past._apply(None, "wake", {})
            elif past.day >= rules.after and not soon and quiet.why_not(world) is None:
                past._apply(None, "fall_quiet", {})
            past.step()

    def work_ahead(self, days: int = 5) -> bool:
        """Live ``days`` more of the past of a town of the wilds that a player could soon get near,
        so that setting off takes less time. It changes nothing that anybody can see, and may be
        called or not. Returns whether there was something to do."""
        if days < 1:
            raise ValueError("days must be at least 1")
        rules, upto = self.config.quiet, self.day - SETTLED
        if rules is None or not self.config.wilds or upto <= 0:
            return False
        seen = self._around(rules.near)
        next_ = {r.other(t) for t in seen for r in self._routes_of(t)} - self.towns.keys()
        for town_id in self._drafts.keys() - next_:  # the players went another way
            del self._drafts[town_id]
        for town_id in sorted(next_):
            # Taken out while it is lived: one that stopped in the middle of a day is never used.
            past = self._drafts.pop(town_id, None) or self._day_0(town_id)
            worked = past.day < upto
            if worked:
                self._live(past, min(past.day + days, upto))
                past.world.ledger.journal.clear()  # recent entries, which no rule reads
            self._drafts[town_id] = past
            if worked:
                return True
        return False

    def _around(self, near: int) -> set[str]:
        """The towns within ``near`` roads of a player, or of where one is going."""
        found = {
            t for p in self.people.values() for t in (p.here, p.trip.to if p.trip else None) if t
        }
        edge = found
        for _ in range(near):
            edge = {r.other(t) for t in edge for r in self._routes_of(t)} - found
            if not edge:
                break
            found = found | edge
        return found

    def _awake(self) -> dict[str, Town]:
        return {t: town for t, town in self.towns.items() if t not in self.asleep}

    def _visitors(self, town_id: str) -> list[str]:
        """The players who have been to a town of a shared realm, in the order they came."""
        if town_id in self.asleep:
            return [p for p in self.asleep[town_id].people if p is not None]
        return list(self.towns[town_id].world.players)

    def _sleep(self, town_id: str) -> None:
        """Stop a quiet town's days until somebody is near again."""
        town = self.towns[town_id]
        world = town.world
        here: list[str | None] = [*world.players] if self.shared else [None]
        people = {
            p: (_belongings(town, _account(p)), 0 if p is None else world.players[p].ran_out)
            for p in here
        }
        self.asleep[town_id] = Asleep(
            self.day, world.state_hash(), _crossed(town), town.summary(), people
        )
        town.pack()

    def _rouse(self, town_id: str) -> None:
        """Live the days that a sleeping town missed, by habit. Wagons that were on their way to it
        come in on the day they were due. None has left for it since, and none left it."""
        town = self.towns[town_id]
        self.slept.append((town_id, self.asleep.pop(town_id).since, self.day))
        town.unpack()
        self._opened.discard(town_id)
        due = [s for s in self.on_the_road if s.to == town_id and s.arrives < self.day]
        self.on_the_road = [s for s in self.on_the_road if s.to != town_id or s.arrives >= self.day]
        self._making = town_id
        while town.day < self.day:
            for route in self._routes_of(town_id):
                load: Counter[str] = Counter()
                for s in due:
                    if s.route == route.id and s.arrives == town.day:
                        load.update(s.load)
                self._unload(town_id, route.id, load)
            Simulation.step(town)
        self._heard(town)
        self._making = None

    def _hush(self) -> list[str]:
        """Wake towns that somebody is near or on the way to, and let the others fall quiet once
        nobody has been near for a while, and then asleep. Returns the towns made for it."""
        rules = self.config.quiet
        if rules is None:
            return []
        busy = self._around(rules.near)
        # A town in full keeps its neighbours from sleeping, or its trade would stop.
        full = busy | {t for t, town in self._awake().items() if town.world.quiet is None}
        beside = {r.other(t) for t in full for r in self._routes_of(t)} | busy
        for town_id in sorted(beside & self.asleep.keys()):
            self._rouse(town_id)
        new = sorted(busy - self.towns.keys())
        for town_id in new:
            self._make(town_id)
        for town_id, town in self._awake().items():
            if town_id in busy:
                self.near[town_id] = self.day
                if town.world.quiet is not None:
                    self._wake(town_id)
                continue
            idle = self.day - self.near.get(town_id, 0)
            if town.world.quiet is None:
                if idle >= rules.after and quiet.why_not(town.world) is None:
                    town._apply(None, "fall_quiet", {})
            elif (
                rules.asleep is not None
                and idle >= rules.asleep
                and town_id not in beside
                and town_id != self.config.start  # people join there
                and not town.world.pending_caravans  # what a player ordered must still arrive
            ):
                self._sleep(town_id)
        return new

    def _trade(self) -> None:
        """The morning's trade: wagons unload everywhere, then set off. Which house goes first
        changes daily, so none always has the pick of the market."""
        loads: dict[tuple[str, str], Counter[str]] = defaultdict(Counter)
        still: list[Shipment] = []
        for s in self.on_the_road:
            if s.arrives > self.day or s.to in self.asleep:  # it waits there until the town wakes
                still.append(s)
            else:
                loads[s.to, s.route].update(s.load)
        self.on_the_road = still
        n = len(self.config.routes)
        turns = [self.config.routes[(self.day + i) % n] for i in range(n)]
        awake = self._awake()
        for route in turns:
            for town_id in route.between:
                if town_id in awake:
                    self._unload(town_id, route.id, loads[town_id, route.id])
        for route in turns:
            # No house sets off for a town that sleeps, or that nobody has been near.
            if route.between[0] in awake and route.between[1] in awake:
                for town_id in route.between:
                    self._send(route, town_id)

    def _unload(self, town_id: str, house: str, load: Mapping[str, int]) -> None:
        if load or self._stock(town_id, house):
            args = {"house": house, "load": dict(sorted(load.items()))}
            self.towns[town_id]._apply(None, "wagon_in", args)

    def _share_taxes(self) -> None:
        """The common fund, on its day. Payments settle at once, on paper."""
        fund = self.config.fund
        if fund is None or self.day % fund.every:
            return
        worlds = {t: town.world for t, town in self._awake().items()}
        has = {t: w.ledger.balance(TOWN, Asset.COIN) for t, w in worlds.items()}
        each = sum(has.values()) / sum(len(w.npcs) for w in worlds.values())
        gap = {t: int((has[t] - each * len(w.npcs)) * fund.share) for t, w in worlds.items()}
        pot = sum(coin for coin in gap.values() if coin > 0)
        due = split(pot, [(t, -coin) for t, coin in gap.items() if coin < 0])
        if not due:
            return  # so near to equal that nobody is owed a whole coin
        moves = {**{t: -coin for t, coin in gap.items() if coin > 0}, **due}
        for town_id, coin in sorted(moves.items()):
            if coin:
                self.towns[town_id]._apply(None, "fund", {"coin": coin})

    def _send(self, route: RouteConfig, origin: str) -> None:
        to = route.other(origin)
        room = int(route.carries * self.road_factor(route.id))
        if not room:
            return  # nothing can set off, coin included
        here = self.towns[origin].world
        purse = here.ledger.balance(trader_account(route.id), Asset.COIN)
        buy: dict[str, int] = {}
        for good in self._worth_taking(origin, to):
            price = here.unit_price(good)
            spare = sum(units for _, units in asks(here, good))
            qty = min(
                room,
                purse // price,
                int(spare * self.config.trade.buy_share),
                self._wanted(to, good),
            )
            if qty > 0:
                buy[str(good)] = qty
                room -= qty
                purse -= qty * price
        over = max(purse - self.config.trade.coin, 0)
        coin = min(over, max(self.config.trade.coin - self._coin_at(to, route.id), 0))
        if not (buy or over):
            return
        load = self.towns[origin]._apply(
            None, "wagon_out", {"house": route.id, "buy": buy, "coin": coin, "pay": over - coin}
        )
        if load:
            wagon = Shipment(route.id, origin, to, self.day, self.day + route.days, load)
            self.on_the_road.append(wagon)
            self.shipments.append(wagon)

    def _worth_taking(self, origin: str, to: str) -> list[Asset]:
        """Goods that sell for enough more over there, best gain per unit first."""
        here, there = self.towns[origin].world, self.towns[to].world
        keep = 1 - there.config.town.market_tax
        gains = []
        for good in here.goods:
            if good not in there.config.goods:
                continue
            cost = here.unit_price(good)
            gain = there.unit_price(good) * keep - cost
            if gain > 0 and gain >= self.config.trade.margin * cost:
                gains.append((-gain, str(good)))
        return [Asset(name) for _, name in sorted(gains)]

    def _wanted(self, to: str, good: Asset) -> int:
        """Units to send before the town has ``stock_days`` of what it uses waiting or coming. What
        people went without counts as use, or a starving town would seem to need nothing."""
        there = self.towns[to].world
        recent = there.stats[-USE_DAYS:]
        used = sum(s.consumed[good] for s in recent) / len(recent)
        waiting = 0
        if any(good == pc.equipment for pc in there.config.professions.values()):
            waiting = there.stats[-1].unmet[good]  # each needs one, however long they've waited
        else:
            used += sum(s.unmet[good] for s in recent) / len(recent)
        held = in_yards(there, good)
        coming = sum(s.load.get(str(good), 0) for s in self.on_the_road if s.to == to)
        return int(used * self.config.trade.stock_days) + waiting - held - coming

    def _coin_at(self, town_id: str, house: str) -> int:
        """A house's coin in a town, and on its way there."""
        coming = sum(
            s.load.get(str(Asset.COIN), 0)
            for s in self.on_the_road
            if s.to == town_id and s.route == house
        )
        ledger = self.towns[town_id].world.ledger
        return ledger.balance(trader_account(house), Asset.COIN) + coming

    def _stock(self, town_id: str, house: str) -> dict[Asset, int]:
        held = self.towns[town_id].world.ledger.holdings(trader_account(house))
        return {a: q for a, q in held.items() if a is not Asset.COIN}

    def road_factor(self, route: str, day: int | None = None) -> float:
        """The share of what a road carries that can set off today, or on another ``day``."""
        day = self.day if day is None else day
        factor = 1.0
        for s in self.config.shocks:
            if s.route == route and s.active(day):
                factor *= s.factor
        return factor

    def _routes_of(self, town_id: str) -> list[RouteConfig]:
        return self._roads[town_id]

    # --- inspection -----------------------------------------------------------------------------

    def town(self, town_id: str) -> Town:
        try:
            return self.towns[town_id]
        except KeyError:
            if town_id in self.config.towns:
                raise UnknownIdError(f"nobody has been near {town_id} yet") from None
            raise UnknownIdError(f"unknown town {town_id!r}") from None

    def known(self, player: str | None = None) -> set[str]:
        """The towns for a map: those the file lists, those that somebody has been near, and where
        their roads lead. ``player`` gives the ones that player knows of: where they have been
        rather than anybody, because journeys are private. The rest of the ``[wilds]`` is left
        out."""
        if player is None:
            seen = set(self.towns)
        else:
            self.seat(player)
            seen = {t for t in self.towns if player in self._visitors(t)}
        seen |= self.config.towns.keys() - self.config.wild
        return seen | {r.other(t) for t in seen for r in self._routes_of(t)}

    @property
    def unseen(self) -> int:
        """How many towns nobody has been near, so that they haven't been made."""
        return len(self.config.towns) - len(self.towns)

    def prices(self) -> dict[str, dict[str, float]]:
        """What each good costs, by town. Of a town that sleeps, what it cost then."""
        return {
            t: dict(self.asleep[t].summary["prices"]) if t in self.asleep else town.prices()
            for t, town in self.towns.items()
        }

    def _summary(self, town_id: str) -> dict[str, Any]:
        if (asleep := self.asleep.get(town_id)) is not None:
            return {**copy.deepcopy(asleep.summary), "asleep_since": asleep.since}
        return self.towns[town_id].summary()

    def contracts(self, status: str | None = None) -> list[tuple[str, Contract]]:
        """Every town's quests, as (town, quest). Ids start again in each town."""
        return [(t, c) for t, town in self.towns.items() for c in town.contracts(status)]

    def explain(self, town_id: str, contract_id: str) -> list[str]:
        """Why a quest exists, root causes first, following shortages into the towns that used to
        send the goods. ``town(id).explain`` stops at the town's own records."""
        return [
            c.text if c.town in (None, town_id) else f"{self._name(c.town)}, {c.text}"
            for c in self.causes(town_id, contract_id)
        ]

    def causes(self, town_id: str, contract_id: str) -> list[Cause]:
        """``explain`` as data. What was found elsewhere comes before the fact it led to. No town
        is asked the same thing twice, and nothing is said twice."""
        contract = self.town(town_id).contract(contract_id)
        found = self._follow(town_id, contract.provenance.chain, frozenset({town_id}), set())
        return list(dict.fromkeys(found))

    def _follow(
        self,
        town_id: str,
        chain: Iterable[Evidence],
        path: frozenset[str],
        asked: set[tuple],
    ) -> list[Cause]:
        names = self.towns[town_id].world.display_names()
        out: list[Cause] = []
        for ev in chain:
            if ev.kind == IMPORTS_FELL and ev.baseline_measure is not None:
                good = Asset(ev.subject.removeprefix("market:"))
                out += self._upstream(town_id, good, ev.baseline_measure[1], ev.tick, path, asked)
            out.append(Cause(town_id, ev.render(names), ev))
        return out

    def _upstream(
        self,
        to: str,
        good: Asset,
        normal_end: int,
        day: int,
        path: frozenset[str],
        asked: set[tuple],
    ) -> list[Cause]:
        """Why less of ``good`` reached ``to``: each neighbour that used to send it and sends less,
        with whatever held up the road and whatever made it scarce there."""
        out: list[Cause] = []
        # What arrives today set off ``route.days`` ago.
        usual = {
            r.id: self.sent(r.other(to), to, good, normal_end - r.days, BASELINE_DAYS)
            for r in self._routes_of(to)
        }
        for route in self._routes_of(to):
            origin, normal = route.other(to), usual[route.id]
            until, before = day - route.days, normal_end - route.days
            now = self.sent(origin, to, good, until, RECENT_DAYS)
            if not normal or normal < IMPORTED * sum(usual.values()) or now >= DROP * normal:
                continue
            for s in self.config.shocks:
                if s.route == route.id and self._held_up(s, route, origin, good, until):
                    where = f"the road between {self._name(origin)} and {self._name(to)}"
                    what = "closed" if not s.factor else f"could carry {s.factor:.0%} of its usual"
                    text = f"Day {s.start}: {s.name}: {where} {what}."
                    out.append(Cause(None, text, road=route.id, shock=s.name))
            question = (origin, good, before, until)
            if origin not in path and question not in asked:
                asked.add(question)
                # Wagons load in the morning, so what they carried was settled the day before.
                slept = self._slept_since(origin, until)
                last = until - 1 if slept is None else min(until, slept) - 1
                if before <= last:
                    there = scarcity(self.towns[origin].world, good, before, last)
                    out += self._follow(origin, there, path | {origin}, asked)
                if slept is not None:
                    text = f"Day {slept}: {self._name(origin)} came to rest, with nobody near it."
                    out.append(Cause(None, text, road=route.id))
            text = (
                f"Day {until}: {self._name(origin)} sent {self._name(to)} {now:g} "
                f"{str(good).replace('_', ' ')} a day (normal {normal:g})."
            )
            out.append(Cause(None, text, road=route.id))
        return out

    def _slept_since(self, town_id: str, until: int) -> int | None:
        """The day a town fell asleep, if it slept on one of the last few days to ``until``."""
        spans = [s for s in self.slept if s[0] == town_id]
        if town_id in self.asleep:
            spans.append((town_id, self.asleep[town_id].since, self.day + 1))
        first = until - RECENT_DAYS + 1
        return next(
            (since for _, since, to in reversed(spans) if since <= until and to > first), None
        )

    def _held_up(
        self, shock: RouteShock, route: RouteConfig, origin: str, good: Asset, until: int
    ) -> bool:
        """Whether the shock left no room on the road on one of the last few days, for a good that
        was still being sent when the trouble began. A slowed road that still had room to spare
        kept nothing from being sent, and neither did a road that the good had stopped using."""
        lately = range(until - RECENT_DAYS + 1, until + 1)
        if not any(self._no_room(shock, route, origin, day) for day in lately):
            return False
        began = shock.start
        for s in sorted(self.config.shocks, key=lambda s: -s.start):
            if (
                s.route == route.id
                and s.start < began
                and self._no_room(s, route, origin, began - 1)
            ):
                began = s.start  # one closure straight after another
        to = route.other(origin)
        before = self.sent(origin, to, good, began - 1, STILL_SENT)
        return self.sent(origin, to, good, until, RECENT_DAYS) < DROP * before

    def _no_room(self, shock: RouteShock, route: RouteConfig, origin: str, day: int) -> bool:
        """Whether the shock was on and wagons from ``origin`` took all the road could carry."""
        if shock.factor >= 1 or not shock.active(day):
            return False
        loaded = sum(
            sum(q for good, q in s.load.items() if good != str(Asset.COIN))
            for s in self.shipments
            if s.route == route.id and s.origin == origin and s.left == day
        )
        return loaded >= int(route.carries * self.road_factor(route.id, day))

    def sent(self, origin: str, to: str, good: str, until: int, days: int) -> float:
        """Units a day that set off from one town to another in the ``days`` days to ``until``."""
        first = max(until - days + 1, 0)
        if until < first:
            return 0.0
        units = sum(
            s.load.get(str(good), 0)
            for s in self.shipments
            if s.origin == origin and s.to == to and first <= s.left <= until
        )
        return round(units / (until - first + 1), 2)

    def _name(self, town_id: str | None) -> str:
        return self.config.towns[town_id].name if town_id else ""

    def carried(self) -> dict[tuple[str, str], Counter[str]]:
        """Units sent so far from one town to another, coin included."""
        out: dict[tuple[str, str], Counter[str]] = defaultdict(Counter)
        for s in self.shipments:
            out[s.origin, s.to].update(s.load)
        return dict(out)

    def player(self, player: str | None = None) -> dict[str, Any]:
        """Where the player is, what they have with them, and what they left in other towns.
        ``player`` says which, in a realm that several share."""
        person = self._person(player)
        trip = person.trip
        owns = {
            t: dict(self.asleep[t].people[player][0])
            if t in self.asleep
            else _belongings(town, _account(player))
            for t, town in self.towns.items()
            if player is None or player in self._visitors(t)
        }
        return {
            "town": person.here,
            "with_you": dict(trip.load) if trip else owns.pop(person.here or "", {}),
            "elsewhere": {t: held for t, held in owns.items() if held},
            **({"to": trip.to, "arrives": trip.arrives} if trip else {}),
            **({"signing": self._signing(person)} if player is not None else {}),
        }

    def _signing(self, person: Person) -> dict[str, str] | None:
        return {"public": person.public, "chain": person.chain} if person.public else None

    def summary(self) -> dict[str, Any]:
        return {
            "day": self.day,
            **(
                {"players": {p: self.player(p) for p in self.people if p is not None}}
                if self.shared
                else {"player": self.player()}
            ),
            "towns": {
                t: {"name": self.config.towns[t].name, **self._summary(t)} for t in self.towns
            },
            **({"unseen": self.unseen} if self.config.wilds else {}),
            "carried": [
                {"from": a, "to": b, "load": dict(sorted(load.items()))}
                for (a, b), load in sorted(self.carried().items())
            ],
            "on_the_road": [
                {**dataclasses.asdict(s), "load": dict(s.load)} for s in self.on_the_road
            ],
            "state_hash": self.state_hash(),
        }

    def state_hash(self) -> str:
        state = {
            "day": self.day,
            "towns": {
                t: self.asleep[t].state_hash if t in self.asleep else town.world.state_hash()
                for t, town in self.towns.items()
            },
            **({"asleep": {t: a.since for t, a in self.asleep.items()}} if self.asleep else {}),
            "road": [_on_road(s) for s in self.on_the_road],
            "actions": len(self.actions),
            **self._whereabouts(),
            **({"promise": promise.standing_dict(self.standing)} if self.config.promise else {}),
        }
        return hashlib.sha256(json.dumps(state, sort_keys=True).encode()).hexdigest()

    def _whereabouts(self) -> dict[str, Any]:
        """For the state hash. With one player, only if they have moved, so older saves match."""
        if self.shared:
            return {
                "people": [
                    [name, p.here, _on_road(p.trip) if p.trip else None, p.standing, p.told]
                    for name, p in self.people.items()
                ],
                **(
                    {"sign": [[n, p.public, p.chain] for n, p in signing_]}
                    if (signing_ := [x for x in self.people.items() if x[1].public])
                    else {}
                ),
            }
        return {
            **({"here": self.here} if self.here != self.config.start else {}),
            **({"journey": _on_road(self.journey)} if self.journey else {}),
        }

    def check(self) -> None:
        """Whatever left a town has arrived in another or is on the road. Each town's ledger checks
        itself every day too, so together no coin or goods appear or vanish in the realm."""
        balance: Counter[str] = Counter()
        for asleep in self.asleep.values():
            balance.update(asleep.crossed)
        for town in self._awake().values():
            town.world.ledger.check_conservation()
            balance.update(_crossed(town))
        for s in [*self.on_the_road, *(p.trip for p in self.people.values() if p.trip)]:
            balance.subtract(s.load)
        if wrong := {a: q for a, q in sorted(balance.items()) if q}:
            raise ConservationError(f"left one town without reaching another: {wrong}")

    # --- saving ---------------------------------------------------------------------------------

    def to_save(self) -> dict[str, Any]:
        return {
            "format": FORMAT,
            "questless_version": __version__,
            "realm": realm_dict(self.config),
            "tick": self.day,
            "actions": self.actions,
            "state_hash": self.state_hash(),
        }

    def save(self, path: str | Path, *, quick: bool = False) -> Path:
        """One file with the realm's rules and what the player did. A crash part-way leaves the
        last good one. ``quick`` also leaves a copy of the realm beside it, ending in
        ``.snapshot``, for ``load(path, quick=True)``."""
        path = Path(os.path.realpath(path))
        path.parent.mkdir(parents=True, exist_ok=True)
        part = path.with_name(path.name + ".part")
        part.write_text(json.dumps(self.to_save(), indent=2) + "\n")
        os.replace(part, path)
        if quick:
            self.save_snapshot(path)
        return path

    def save_snapshot(self, path: str | Path) -> None:
        """Leave a copy of the realm as it is now beside the save at ``path``, for
        ``load(path, quick=True)``."""
        self.follow()
        journals = {t: town.world.ledger.journal for t, town in self._awake().items()}
        state = {
            "awake": {t: (town.world, town._log) for t, town in self._awake().items()},
            "asleep": {t: (a, self.towns[t]._packed) for t, a in self.asleep.items()},
            "towns": list(self.towns),
            **{name: getattr(self, name) for name in _KEPT},
        }
        try:
            for town in self._awake().values():  # most of the size, and no rule reads them
                town.world.ledger.journal = deque(maxlen=town.world.ledger.journal.maxlen)
            snapshot.write_state(Path(path), state, realm_dict(self.config), self)
        finally:
            for town_id, journal in journals.items():
                self.towns[town_id].world.ledger.journal = journal

    @classmethod
    def _from_snapshot(cls, path: Path, data: dict[str, Any]) -> Realm | None:
        """The realm on the day of the copy beside its save, or ``None`` if none fits."""

        def build(state: Any, actions: list[dict[str, Any]]) -> tuple[Realm, Realm]:
            realm = cls(parse_realm(data["realm"]))
            for name in _KEPT:
                setattr(realm, name, state[name])
            realm.actions = actions
            realm.asleep = {t: kept for t, (kept, _) in state["asleep"].items()}
            realm.towns = {}
            for town_id in state["towns"]:
                if town_id in state["awake"]:
                    world, log = state["awake"][town_id]
                    realm.towns[town_id] = town = Town(realm, town_id, world)
                    town._log = log
                    if log is not None and not log.in_step(world):
                        raise ValueError("the events are of another day")
                else:
                    realm.towns[town_id] = Town.asleep(realm, town_id, state["asleep"][town_id][1])
            realm.check()
            return realm, realm

        return snapshot.read_state(path, data, data.get("realm"), build)

    @classmethod
    def load(cls, path: str | Path, *, quick: bool = False) -> Realm:
        """The realm in a save, with whatever its running file has added since. ``quick`` starts
        from the copy that ``save_snapshot`` left beside it, if it fits: fast for an old realm, but
        whoever could write that file is trusted."""
        data = persistence.read_save(Path(path))
        realm = cls._from_snapshot(Path(path), data) if quick and _is_save(data) else None
        if realm is not None:
            try:
                realm._go_on(data["actions"][len(realm.actions) :], data["tick"])
            except Exception:  # noqa: BLE001 (the full replay says what is wrong, if anything is)
                return cls.from_save(data, follow=quick)
            if realm.state_hash() == data["state_hash"]:
                return realm
        return cls.from_save(data, follow=quick)

    @classmethod
    def from_save(cls, data: dict[str, Any], *, follow: bool = False) -> Realm:
        """Play the realm again from its rules and actions, and check that it ends the same.
        ``follow`` keeps its events on the way (``events``)."""
        if not _is_save(data):
            raise ValueError(f"not a {FORMAT} file")
        realm = cls(parse_realm(data["realm"]))
        if follow:
            realm.follow()
        realm._go_on(data["actions"], data["tick"])
        if realm.state_hash() != data["state_hash"]:
            raise ReplayMismatch(
                "replay did not reproduce the saved realm (saved with questless "
                f"{data.get('questless_version')}, running {__version__})"
            )
        return realm

    def _go_on(self, actions: list[dict[str, Any]], until: int) -> None:
        """Do ``actions``, each on its day, and step to the day ``until``."""
        by_day: dict[int, list[dict[str, Any]]] = defaultdict(list)
        for entry in actions:
            by_day[entry["tick"]].append(entry)
        for day in range(self.day, until + 1):
            for entry in by_day[day]:
                action, args, player = entry["action"], entry["args"], entry.get("player")
                signed = entry.get("signed")
                if action == "travel":
                    self.travel(**args, player=player, signed=signed)
                elif action == "sign_with":
                    self._sign_with(player, args, signed)
                elif action == "join":
                    self.join(**args)
                elif "town" not in entry:
                    self.act(action, **args)
                else:
                    self.town(entry["town"])._act(player, action, args, signed)
            if day < until:
                self.step()


# What a copy of a realm holds besides its towns. The save has the rules and the actions.
_KEPT = ("day", "on_the_road", "shipments", "people", "near", "slept", "standing", "news", "_told")


def _is_save(data: Any) -> bool:
    return isinstance(data, dict) and data.get("format") == FORMAT


def _on_road(s: Shipment) -> list[Any]:
    return [s.route, s.to, s.arrives, sorted(s.load.items())]


def _account(player: str | None) -> str:
    return PLAYER if player is None else players.account(player)


def _crossed(town: Town) -> Counter[str]:
    """Units that have left a town by road, less those that came."""
    crossed = town.world.ledger.crossings()
    out = Counter({str(a): q for a, q in crossed["left"].items()})
    out.subtract({str(a): q for a, q in crossed["arrived"].items()})
    return out


def _belongings(town: Town, account: str) -> dict[str, int]:
    held = town.world.ledger.holdings(account)
    return {str(asset): qty for asset, qty in sorted(held.items()) if qty}

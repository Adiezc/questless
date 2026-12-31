# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""``questless serve``: one running world that a game talks to over HTTP and JSON.

Any engine that can make a web request can use it. docs/GAME_API.md lists every address. It uses
only the standard library, and nothing in the simulation knows it exists.

Whoever has the host's key, or can call a solo world that has none, controls the world: they can
move time and cause disasters as well as play. So it listens only to this computer unless a token
is set. In a shared world (docs/SHARED_WORLDS.md) each player has a key too, which only lets them
act as themselves and read what they may see.
"""

from __future__ import annotations

import contextlib
import hashlib
import hmac
import inspect
import ipaddress
import json
import mimetypes
import os
import re
import secrets
import sys
import threading
import time
from collections.abc import Callable
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

from questless import __version__, persistence, snapshot
from questless.api import Simulation, UnknownIdError
from questless.config import ConfigError, ScenarioConfig
from questless.contracts.model import Contract, Status
from questless.events import FORMAT as EVENTS_FORMAT
from questless.player import ACTIONS as ALL_ACTIONS
from questless.player import ActionError, quote_buy, quote_caravan
from questless.sim.players import id_of
from questless.sim.roads import ROAD_ACTIONS

# A game can take every action but the realm's own (questless.sim.roads).
ACTIONS = {k: v for k, v in ALL_ACTIONS.items() if k not in ROAD_ACTIONS}

FORMAT = "questless-api/1"
KEYS_FORMAT = "questless-keys/1"
MAX_BODY = 64 * 1024
MAX_DAYS = 365  # per request, so one call can't hold the world for minutes
# A world this many days old gets a copy that opens fast, and a new one this often as it runs.
SNAPSHOT_FROM = 100
SNAPSHOT_EVERY = 30
# Actions of a shared world that also change what the engine doesn't keep: keys, and who's done.
ELSEWHERE = {"join": "/v1/players", "ready": "/v1/ready"}
KEPT = ("", ".old", ".running", ".snapshot", ".keys")  # what a save and the files beside it end in
LOCAL_HOSTS = ("localhost", "127.0.0.1")
# Fixed, because on Windows other programs can change what the system calls a script, and a browser
# won't run one that arrives as plain text.
FILE_TYPES = {
    ".html": "text/html",
    ".css": "text/css",
    ".js": "text/javascript",
    ".mjs": "text/javascript",
    ".json": "application/json",
    ".svg": "image/svg+xml",
    ".wasm": "application/wasm",
}


class ApiError(Exception):
    def __init__(self, status: HTTPStatus, code: str, message: str) -> None:
        super().__init__(message)
        self.status, self.code = status, code


def _bad(message: str) -> ApiError:
    return ApiError(HTTPStatus.BAD_REQUEST, "bad_request", message)


def _host_only(what: str) -> ApiError:
    return ApiError(HTTPStatus.FORBIDDEN, "forbidden", f"only whoever runs this world can {what}")


def _hashed(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()  # a key is random, so it needs no salt


class Game:
    """One world and everything a client may ask of it. Every method takes the lock, so requests
    from several clients, and the clock, happen one after another. ``who`` is the player asking in a
    shared world, or ``None`` for whoever runs it. A solo world has nobody to name."""

    def __init__(
        self,
        config: ScenarioConfig,
        *,
        save: str | Path | None = None,
        clock: float | None = None,
        when_ready: float | None = None,
        now: Callable[[], float] = time.monotonic,
    ) -> None:
        self.save = Path(save) if save else None
        self.running: persistence.RunningFile | None = None  # from the first change, or write_save
        self.unsaved = False  # the last change couldn't be written
        self._copied = 0  # the day of the last snapshot
        self.stopped = False
        self.clock = clock  # seconds per day, or None when the game decides when a day passes
        self.lock = threading.RLock()
        self.resumed = bool(self.save and self.save.exists())
        if self.save and self.resumed:
            self.sim = Simulation.load(self.save, quick=True)
            self.config = self.sim.world.original
        else:
            self.sim = Simulation.from_scenario(config)
            self.config = config
        self.shared = self.sim.world.shared
        if when_ready is not None and not self.shared:
            raise ConfigError("this world has one player, so there is nobody to wait for")
        if when_ready is not None and clock is not None:
            raise ConfigError("days pass either on the clock or when everyone is ready, not both")
        self.when_ready = when_ready  # seconds after which somebody quiet holds nobody up
        self.now = now
        # When each player last did something. After a break, everyone gets time to come back.
        self.active: dict[str, float] = {}
        if self.resumed:
            self.active = dict.fromkeys(self.sim.world.players, now())
        self.ready: set[str] = set()  # done for today
        self.keys = self._read_keys()  # player id -> hash of their key
        self.sim.events()  # start following now, so later calls never need a replay
        self.run = secrets.token_hex(4)  # changes when event numbers start again

    # --- players --------------------------------------------------------------------------------

    def _view(self, who: str | None) -> Simulation:
        return self.sim if who is None else self.sim.seat(who)

    def _seat(self, who: str | None) -> Simulation:
        if self.shared and who is None:
            raise _bad("several people share this world, so say who: add ?as= and a player's id")
        return self._view(who)

    def owner(self, key: str) -> str | None:
        """Whose key this is."""
        given = _hashed(key)
        with self.lock:
            found = [p for p, h in self.keys.items() if hmac.compare_digest(h, given)]
            return found[0] if found else None

    def join(self, player_id: Any, with_role: Any = False) -> dict[str, Any]:
        """Add a player, and give their key: the only time it can be read."""
        with self.lock:
            try:
                self.sim.join(player_id, with_role=with_role)
            except ActionError as exc:
                raise ApiError(HTTPStatus.CONFLICT, "not_allowed", str(exc)) from None
            self._changed()
            try:
                return self.new_key(player_id)
            except ApiError as exc:
                raise ApiError(exc.status, exc.code, f"{player_id} joined, but {exc}") from None

    def new_key(self, player_id: str) -> dict[str, Any]:
        """A fresh key for somebody who has joined. Their old one stops working."""
        with self.lock:
            self.sim.seat(player_id)
            key = secrets.token_urlsafe(24)
            self._set_keys({**self.keys, player_id: _hashed(key)})
            return {"id": player_id, "key": key}

    def players(self, who: str | None = None) -> list[dict[str, Any]]:
        with self.lock:
            return [{**p, "ready": p["id"] in self.ready} for p in self._view(who).players()]

    def done(self, who: str | None, day: Any = None) -> dict[str, Any]:
        """``who`` is done for today. With ``when_ready``, that can end the day. ``day`` says which
        day they mean, so that asking twice can't skip one."""
        if day is not None and (not isinstance(day, int) or isinstance(day, bool)):
            raise _bad("day must be a whole number")
        with self.lock:
            if day not in (None, self.sim.day):
                raise ApiError(
                    HTTPStatus.CONFLICT, "not_allowed", f"it's day {self.sim.day}, not day {day}"
                )
            seat = self._seat(who)
            if who is None:
                raise ApiError(
                    HTTPStatus.CONFLICT, "not_allowed", "this world has one player: use /v1/step"
                )
            if self.sim.world.players[who].last_seen != self.sim.day:  # once a day is enough
                seat.ready()
                self._changed()
            self.active[who] = self.now()
            self.ready.add(who)
            self.end_day_if_done()
            return {"day": self.sim.day, "waiting_for": sorted(self._here() - self.ready)}

    def _here(self) -> set[str]:
        """Who has done something lately, so the day waits for them."""
        if self.when_ready is None:
            return set()
        now = self.now()
        return {p for p, at in self.active.items() if now - at < self.when_ready}

    def end_day_if_done(self) -> None:
        """End the day once somebody is done and nobody who is here isn't. With nobody there, the
        world waits."""
        with self.lock:
            if self.when_ready is not None and self.ready and self._here() <= self.ready:
                self.advance()

    def _keys_file(self) -> Path | None:
        return self.save.with_name(self.save.name + ".keys") if self.save else None

    def _read_keys(self) -> dict[str, str]:
        """Keys live beside the save, never in it, because saves are shared in bug reports."""
        file = self._keys_file()
        if not self.shared or file is None or not file.exists():
            return {}
        if not self.resumed:  # they belong to a world that's gone, and could open this one
            try:
                file.unlink()
            except OSError as exc:
                raise ConfigError(f"{file} belongs to an older world. Delete it: {exc}") from None
            return {}
        try:
            data = json.loads(file.read_text(encoding="utf-8"))
            keys = data["players"]
            hashes = all(re.fullmatch("[0-9a-f]{64}", h) for h in keys.values())
            if data["format"] != KEYS_FORMAT or not hashes:
                raise ValueError
            return {p: h for p, h in keys.items() if p in self.sim.world.players}
        except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
            raise ConfigError(
                f"{file} can't be read. Delete it to start, then give each player a new key"
            ) from None

    def _set_keys(self, keys: dict[str, str]) -> None:
        """Write the keys, then use them. If they can't be written nothing changes, because a key
        somebody replaced would work again the next time the server starts."""
        file = self._keys_file()
        if file is not None:
            part = file.with_name(file.name + ".part")
            try:
                part.unlink(missing_ok=True)
                with open(os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as out:
                    json.dump({"format": KEYS_FORMAT, "players": keys}, out, indent=2)
                os.replace(part, file)
            except OSError as exc:
                print(f"could not save to {file}: {exc}", file=sys.stderr)
                raise ApiError(
                    HTTPStatus.INTERNAL_SERVER_ERROR,
                    "internal",
                    "the keys couldn't be saved, so none has changed. Once that's fixed, ask for a "
                    "new key for each player who needs one",
                ) from None
        self.keys = keys

    # --- reading --------------------------------------------------------------------------------

    def world(self, who: str | None = None) -> dict[str, Any]:
        with self.lock:
            sim, cfg = self._view(who), self.sim.config
            everyone = {
                "you": who,
                "players": len(sim.world.players),
                "places": cfg.players.places if cfg.players else 1,
                "seconds_until_away": self.when_ready,
            }
            return {
                "format": FORMAT,
                "questless": __version__,
                "run": self.run,
                "name": cfg.name,  # not the description: authors use it to say what will happen
                "day": sim.day,
                "days": cfg.days,  # how long its author meant it to last; it carries on after
                "last_event": sim.event_count(),
                "seconds_per_day": self.clock,
                "labels": {
                    "town": cfg.labels.town,
                    "watch": cfg.labels.watch,
                    "guards": cfg.labels.guards,
                    "road": cfg.labels.road,
                    "hungry": cfg.labels.hungry,
                },
                "staple": str(cfg.needs.staple),
                "goods": [
                    {"id": str(g), "price": round(sim.world.prices[g], 2), "base": gc.base_price}
                    for g, gc in cfg.goods.items()
                ],
                "sites": [str(s) for s in cfg.sites],
                "guilds": [sim.guild(g) for g in sim.world.guilds],
                "institutions": sim.institutions(),
                "shocks": sim.shocks(),
                "people": len(sim.world.npcs),
                "hungry": sim.world.stats[-1].hungry_npcs if sim.world.stats else 0,
                "credits": sim.credits(),
                "caravan_days": cfg.contracts.caravan_days,
                **(everyone if self.shared else {}),
            }

    def appeals(self) -> list[dict[str, Any]]:
        with self.lock:
            sim = self.sim
            return [
                {
                    "id": a.id,
                    "institution": a.institution,
                    "posted": a.posted,
                    "asked": a.asked,
                    "left": a.left,
                    "given": a.given,
                    "expected_failure": a.expected_failure,
                    "status": str(a.status),
                    "closed": a.closed,
                    "why": sim.explain_appeal(a.id),
                }
                for a in sim.appeals()
            ]

    def agenda(self, who: str | None = None) -> list[dict[str, Any]]:
        with self.lock:
            return self._seat(who).agenda()

    def player(self, who: str | None = None) -> dict[str, Any]:
        with self.lock:
            return {**self._seat(who).player(), "started_with": self.sim.config.player_wallet}

    def contracts(self, status: str | None = None, who: str | None = None) -> list[dict[str, Any]]:
        with self.lock:
            if status is not None and status not in list(Status):
                raise _bad(f"status must be one of: {', '.join(Status)}")
            view = self._view(who)
            return [self._contract(c, view) for c in self.sim.contracts(status)]

    def contract(self, contract_id: str, who: str | None = None) -> dict[str, Any]:
        with self.lock:
            c = self.sim.contract(contract_id)
            return {
                **self._contract(c, self._view(who)),
                "summary": self.sim.summarise(c.id),
                "why": self.sim.explain(c.id),
                **self.sim.lineage(c.id),
            }

    def _contract(self, c: Contract, view: Simulation) -> dict[str, Any]:
        quote = view.quote(c.id) if c.live else None
        taken = {"taken_by": id_of(c.accepted_by) if c.accepted_by else None}
        return {
            "id": c.id,
            "kind": str(c.kind),
            "status": str(c.status),
            "reason": c.reason,
            "requester": c.requester,
            "requester_name": self._name(c.requester),
            "good": str(c.good),
            "qty": c.qty,
            "reward": c.reward,
            "reputation": c.rep_reward,
            "created": c.created_tick,
            "deadline": c.deadline_tick,
            "parent": c.parent_id,
            "quote": {"source": quote.source, "cost": quote.cost, "profit": quote.profit}
            if quote
            else None,
            **(taken if self.shared else {}),
        }

    def _name(self, account: str) -> str:
        return self.sim.world.display_names().get(account, account)

    def people(self) -> list[dict[str, Any]]:
        with self.lock:
            return [self.sim.npc(n) for n in self.sim.world.npcs]

    def person(self, npc_id: str) -> dict[str, Any]:
        with self.lock:
            return self.sim.npc(npc_id)

    def story(self) -> list[dict[str, Any]]:
        with self.lock:
            return self.sim.story()

    def steering(self) -> dict[str, Any]:
        with self.lock:
            return self.sim.steering()

    def quote(self, good: str, qty: int) -> dict[str, Any]:
        """What ``qty`` would cost today at the market and by caravan; null if it can't be had."""
        with self.lock:
            asset = next((g for g in self.sim.world.goods if g == good), None)
            if asset is None:
                raise ApiError(HTTPStatus.NOT_FOUND, "not_found", f"unknown good {good!r}")
            if qty < 1:
                raise _bad("qty must be 1 or more")
            return {
                "good": good,
                "qty": qty,
                "market": quote_buy(self.sim.world, asset, qty),
                "caravan": quote_caravan(self.sim.world, asset, qty),
            }

    def events(self, since: int = 0, who: str | None = None) -> dict[str, Any]:
        with self.lock:
            events = self._view(who).events(since)
            return {"format": EVENTS_FORMAT, "run": self.run, "events": events}

    # --- changing -------------------------------------------------------------------------------

    def act(self, action: Any, args: Any, who: str | None = None) -> dict[str, Any]:
        handler = ACTIONS.get(action) if isinstance(action, str) else None
        if handler is None:
            raise _bad(f"action must be one of: {', '.join(ACTIONS)}")
        if not isinstance(args, dict):
            raise _bad("args must be an object")
        if self.shared and action in ELSEWHERE:
            raise _bad(f"{action!r} has its own address: POST {ELSEWHERE[action]}")
        if who is not None and "by" in inspect.signature(handler).parameters:
            args = {"by": who, **args}  # the engine refuses anybody else's name
        _check_args(handler, args)
        with self.lock:
            view = self._view(who)
            try:
                result = view.act(action, **args)
            except ActionError as exc:
                raise ApiError(HTTPStatus.CONFLICT, "not_allowed", str(exc)) from None
            self._changed()
            if who is not None:  # busy again, so not done for today
                self.active[who] = self.now()
                self.ready.discard(who)
            seen = None if self.shared and who is None else self.player(who)
            return {"result": result, "day": self.sim.day, "player": seen}

    def step(self, days: Any = 1) -> dict[str, Any]:
        if self.clock is not None:
            raise ApiError(
                HTTPStatus.CONFLICT, "not_allowed", "this world's days pass on their own"
            )
        if not isinstance(days, int) or isinstance(days, bool) or not 1 <= days <= MAX_DAYS:
            raise _bad(f"days must be a whole number from 1 to {MAX_DAYS}")
        return self.advance(days)

    def advance(self, days: int = 1) -> dict[str, Any]:
        with self.lock:
            posted = self.sim.step(days)
            self.ready.clear()
            self._changed()
            return {"day": self.sim.day, "posted": posted}

    def restart(self) -> dict[str, Any]:
        """Begin the same world again from day 0. A save file is kept beside it as ``.old``. In a
        shared world everybody joins again, with a new key."""
        with self.lock:
            if self.save:
                self._leave_whole()  # soon the only copy; if this fails, nothing has changed
            keys = self.keys
            if self.shared:
                self._set_keys({})
            if self.save and self.save.exists():
                try:
                    os.replace(self.save, self.save.with_name(self.save.name + ".old"))
                except OSError:  # the old world goes on, so its players do too
                    if self.shared:
                        self._set_keys(keys)
                    raise
                with contextlib.suppress(OSError):  # the old world's; it wouldn't fit the new one
                    snapshot.beside(self.save).unlink()
            self.sim = Simulation.from_scenario(self.config)
            self.sim.events()
            self._copied = 0
            self.run = secrets.token_hex(4)
            if self.shared:
                self.active, self.ready = {}, set()
            self._changed()
            return {"day": 0, "run": self.run}

    def write_save(self) -> None:
        """Write the whole save file, if there is one. Later changes are added beside it, a line
        each."""
        with self.lock:  # the clock may be running already
            if self.save is not None:
                if self.running:
                    self.running.stop()
                self.running = None
                self.running = persistence.RunningFile(self.sim.world, self.save)
                self.unsaved = self.stopped = False

    def keeps(self, file: Path) -> bool:
        """Whether this is the save or something kept beside it, which hold what everybody did."""
        if self.save is None:
            return False
        real = Path(os.path.realpath(self.save))
        given = self.save.parent.resolve() / self.save.name  # the keys go by the name it was given
        names = {f"{path}{end}".casefold() for path in (real, given) for end in KEPT}
        return str(file).removesuffix(".part").casefold() in names

    def _keep_copy(self, every: int) -> None:
        """Leave a copy of an old world beside its save, so that it opens fast next time. It takes
        about half a second, and does without if it can't be written."""
        day = self.sim.day
        if self.save is None or day < SNAPSHOT_FROM or day - self._copied < every:
            return
        self._copied = day
        try:
            self.sim.save_snapshot(self.save)
        except OSError as exc:
            print(f"could not write {snapshot.beside(self.save)}: {exc}", file=sys.stderr)

    def _leave_whole(self) -> None:
        """Leave one whole save, whatever has happened to the files."""
        assert self.save is not None
        persistence.write_whole(self.sim.world, self.save)
        self._keep_copy(1)
        if self.running:
            self.running.stop(remove=True)
        self.running, self.unsaved = None, False

    def close(self) -> None:
        """Leave one whole save, for good."""
        with self.lock:
            self.stopped = True
            running = self.running
            if running and running.holds(self.sim.world) and running.replaced():
                print(f"{self.save} was replaced by something else, so it stays as it is now")
                running.stop(remove=True)
                self.running = None
            elif running or self.unsaved:
                self._leave_whole()

    def _changed(self) -> None:
        if self.save is None:
            return
        try:
            if self.stopped:  # a request that was still at work when the server closed
                self._leave_whole()
            elif self.running and self.running.intact():
                self.running.add(self.sim.world)
            else:
                self.write_save()
            self._keep_copy(SNAPSHOT_EVERY)
        except OSError as exc:  # the change itself happened, so don't fail the request
            print(f"could not save to {self.save}: {exc}", file=sys.stderr)
            self.unsaved = True
            if self.running:
                self.running.stop()
            self.running = None  # write everything again next time


def _check_args(handler: Callable[..., Any], args: dict[str, Any]) -> None:
    """Match ``args`` to the action's own parameters. The actions check the values."""
    params = list(inspect.signature(handler).parameters.values())[1:]  # not world
    names = [p.name for p in params]
    missing = [p.name for p in params if p.default is p.empty and p.name not in args]
    unknown = sorted(set(args) - set(names))
    if missing or unknown:
        wrong = [f"missing {n!r}" for n in missing] + [f"unknown {n!r}" for n in unknown]
        raise _bad(f"{', '.join(wrong)}; this action takes: {', '.join(names)}")
    for p in params:
        if p.annotation in (str, "str") and not isinstance(args.get(p.name, ""), str):
            raise _bad(f"{p.name!r} must be text")


def _no_such(target: str) -> ApiError:
    return ApiError(HTTPStatus.NOT_FOUND, "not_found", f"no such address: {target[:200]}")


def respond(
    game: Game,
    method: str,
    target: str,
    body: dict[str, Any] | None = None,
    who: str | None = None,
) -> Any:
    """The answer to one request under ``/v1/``, ready for JSON. Raises ``ApiError`` or
    ``UnknownIdError``. ``who`` is the player whose key came with it, or ``None`` for the host's. It
    knows nothing about connections, so a page can use it too (``questless.web``)."""
    url = urlsplit(target)
    path = [unquote(p) for p in url.path.split("/") if p]
    query = parse_qs(url.query)
    named_by = parse_qs(url.query, keep_blank_values=True).get("as")  # empty mustn't mean the host

    def number(name: str, default: int) -> int:
        text = query.get(name, [str(default)])[-1]
        if not text.isdecimal() or len(text) > 12:
            raise _bad(f"{name} must be a whole number")
        return int(text)

    host = who is None
    if game.shared and named_by:
        named = named_by[-1]
        if who not in (None, named):
            raise _host_only("act or look as somebody else")
        if not named:
            raise _bad("?as= needs a player's id")
        game.sim.seat(named)  # refuses anybody who hasn't joined
        who = named

    body = body or {}
    if game.shared:
        match [method, *path]:
            case ["GET", "v1", "players"]:
                return {"players": game.players(who)}
            case ["POST", "v1", "ready"]:
                return game.done(who, body.get("day"))
            case ["POST", "v1", "players", *_] if not host:
                raise _host_only("add players or give out keys")
            case ["POST", "v1", "players"]:
                return game.join(body.get("id"), body.get("with_role", False))
            case ["POST", "v1", "players", player_id, "key"]:
                return game.new_key(player_id)
            case ["POST", "v1", "step" | "restart"] if not host:
                raise _host_only("move time or start it again")
    match [method, *path]:
        case ["GET", "v1", "world"]:
            return game.world(who)
        case ["GET", "v1", "player"]:
            return game.player(who)
        case ["GET", "v1", "contracts"]:
            return {"contracts": game.contracts(query.get("status", [None])[-1], who)}
        case ["GET", "v1", "contracts", contract_id]:
            return game.contract(contract_id, who)
        case ["GET", "v1", "people"]:
            return {"people": game.people()}
        case ["GET", "v1", "people", npc_id]:
            return game.person(npc_id)
        case ["GET", "v1", "appeals"]:
            return {"appeals": game.appeals()}
        case ["GET", "v1", "agenda"]:
            return {"agenda": game.agenda(who)}
        case ["GET", "v1", "story"]:
            return {"story": game.story()}
        case ["GET", "v1", "steering"]:
            return game.steering()
        case ["GET", "v1", "quote"]:
            return game.quote(query.get("good", [""])[-1], number("qty", 1))
        case ["GET", "v1", "events"]:
            return game.events(number("since", 0), who)
        case ["POST", "v1", "actions"]:
            return game.act(body.get("action"), body.get("args", {}), who)
        case ["POST", "v1", "step"]:
            return game.step(body.get("days", 1))
        case ["POST", "v1", "restart"]:
            return game.restart()
    raise _no_such(target)


class Handler(BaseHTTPRequestHandler):
    server: Server
    server_version = f"questless/{__version__}"
    sys_version = ""
    protocol_version = "HTTP/1.1"
    timeout = 30  # seconds a silent connection may hold a thread

    def do_GET(self) -> None:
        self._answer(self._get)

    def do_POST(self) -> None:
        self._answer(self._post)

    def do_OPTIONS(self) -> None:
        self._answer(self._preflight)

    def _answer(self, route: Callable[[], None]) -> None:
        self._body_read = False
        chunked = "Transfer-Encoding" in self.headers
        if chunked or (self.command != "POST" and "Content-Length" in self.headers):
            self.close_connection = True  # nobody reads this body, so don't take it for a request
        try:
            self._check_host()
            if chunked:
                raise ApiError(HTTPStatus.LENGTH_REQUIRED, "bad_request", "send a Content-Length")
            route()
        except ApiError as exc:
            self._error(exc)
        except UnknownIdError as exc:
            self._error(ApiError(HTTPStatus.NOT_FOUND, "not_found", str(exc)))
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            self.close_connection = True
        except Exception as exc:  # a bug: tell the author here, and the client only that it broke
            print(f"{self.command} {self.path}: {type(exc).__name__}: {exc}", file=sys.stderr)
            self._error(ApiError(HTTPStatus.INTERNAL_SERVER_ERROR, "internal", "internal error"))

    # --- routes ---------------------------------------------------------------------------------

    def _get(self) -> None:
        path = urlsplit(self.path).path
        if path.split("/")[1:2] != ["v1"]:
            self._file(path)
            return
        who = self._who()
        self._json(respond(self.server.game, "GET", self.path, who=who))

    def _post(self) -> None:
        who = self._who()
        self._json(respond(self.server.game, "POST", self.path, self._body(), who))

    def _preflight(self) -> None:
        self.send_response(HTTPStatus.NO_CONTENT)
        self._cors()
        self.send_header("Access-Control-Allow-Methods", "GET, POST")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _file(self, path: str) -> None:
        """A file from the game's folder. Anything outside it, or hidden, doesn't exist."""
        root = self.server.game_dir
        if root is None:
            if path == "/":
                self._json({"questless": __version__, "start_here": "/v1/world"})
                return
            raise _no_such(self.path)
        parts = [p for p in unquote(path).split("/") if p] or ["index.html"]
        if any(p.startswith(".") or "\\" in p or ":" in p or "\0" in p for p in parts):
            raise _no_such(self.path)
        file = root.joinpath(*parts).resolve()
        if not file.is_relative_to(root) or not file.is_file() or self.server.game.keeps(file):
            raise _no_such(self.path)
        kind = (
            FILE_TYPES.get(file.suffix.lower())
            or mimetypes.guess_type(file.name)[0]
            or "application/octet-stream"
        )
        if kind.startswith("text/"):
            kind += "; charset=utf-8"
        self._send(HTTPStatus.OK, file.read_bytes(), kind)

    # --- who may ask ----------------------------------------------------------------------------

    def _check_host(self) -> None:
        """On this computer only, refuse other host names: a web page elsewhere could otherwise
        point its own name here and act as the game (DNS rebinding)."""
        if not self.server.local:
            return
        try:
            name = urlsplit(f"//{self.headers.get('Host', '')}").hostname
        except ValueError:
            name = None
        if name not in LOCAL_HOSTS:
            raise ApiError(HTTPStatus.FORBIDDEN, "forbidden", "use http://localhost")

    def _who(self) -> str | None:
        """The player whose key came with this request, or ``None`` for whoever runs the world."""
        token = self.server.token
        if token is None:
            return None
        given = self.headers.get("Authorization", "").removeprefix("Bearer ")
        if hmac.compare_digest(given.encode(), token.encode()):
            return None
        player = self.server.game.owner(given) if self.server.game.shared else None
        if player is None:
            raise ApiError(HTTPStatus.UNAUTHORIZED, "unauthorized", "missing or wrong token")
        return player

    def _body(self) -> dict[str, Any]:
        # Requiring JSON makes browsers ask first (_preflight) before another site can post here.
        if self.headers.get_content_type() != "application/json":
            raise ApiError(
                HTTPStatus.UNSUPPORTED_MEDIA_TYPE,
                "bad_request",
                "send Content-Type: application/json",
            )
        length = self.headers.get("Content-Length", "")
        if not length.isdecimal() or len(length) > 12:
            raise ApiError(HTTPStatus.LENGTH_REQUIRED, "bad_request", "send a Content-Length")
        if int(length) > MAX_BODY:
            raise ApiError(
                HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "bad_request", "the body is too large"
            )
        raw = self.rfile.read(int(length))
        self._body_read = True
        try:
            body = json.loads(raw or b"{}", parse_constant=_no_constant)
        except (ValueError, RecursionError):
            raise _bad("the body isn't valid JSON") from None
        if not isinstance(body, dict):
            raise _bad("the body must be a JSON object")
        return body

    # --- answering ------------------------------------------------------------------------------

    def _cors(self) -> None:
        origin = self.headers.get("Origin")
        if origin is not None and origin in self.server.origins:
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")

    def _json(self, data: Any, status: HTTPStatus = HTTPStatus.OK) -> None:
        self._send(status, json.dumps(data).encode(), "application/json")

    def _error(self, exc: ApiError) -> None:
        if self.command == "POST" and not self._body_read:
            self.close_connection = True  # an unread body would be taken for the next request
        self._json({"error": {"code": exc.code, "message": str(exc)}}, exc.status)

    def _send(self, status: HTTPStatus, body: bytes, kind: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        if self.close_connection:
            self.send_header("Connection", "close")
        self._cors()
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: Any) -> None:
        """Quiet: a game polling for events would fill the terminal."""


def _no_constant(name: str) -> None:
    raise ValueError(f"{name} isn't a number")


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(
        self,
        game: Game,
        *,
        host: str = "127.0.0.1",
        port: int = 8777,
        game_dir: str | Path | None = None,
        token: str | None = None,
        origins: tuple[str, ...] = (),
    ) -> None:
        self.local = host in LOCAL_HOSTS
        if not self.local and not token:
            raise ValueError(
                f"listening on {host} lets other computers control this world, so set a password "
                "for it first, in the environment variable QUESTLESS_TOKEN"
            )
        self.game = game
        self.game_dir = Path(game_dir).resolve() if game_dir else None
        # A shared world always has a host's key, or leaving yours out would make you the host.
        self.made_key = game.shared and not token
        self.token = secrets.token_urlsafe(24) if self.made_key else token or None
        self.origins = tuple(o.rstrip("/") for o in origins)
        self._stop = threading.Event()
        super().__init__((host, port), Handler)
        if game.clock is not None:
            threading.Thread(target=self._tick, args=(game.clock,), daemon=True).start()
        if game.when_ready is not None:  # somebody going quiet can end the day too
            threading.Thread(target=self._watch, daemon=True).start()

    @property
    def url(self) -> str:
        address = str(self.server_address[0])
        everywhere = ipaddress.ip_address(address).is_unspecified  # every address, ours included
        host = "localhost" if self.local or everywhere else address
        return f"http://{host}:{self.server_address[1]}"

    def _tick(self, seconds: float) -> None:
        while not self._stop.wait(seconds):
            self.game.advance()

    def _watch(self) -> None:
        while not self._stop.wait(1):
            try:
                self.game.end_day_if_done()
            except Exception as exc:  # a bug, but the others shouldn't be left waiting for good
                print(f"could not end the day: {type(exc).__name__}: {exc}", file=sys.stderr)

    def server_close(self) -> None:
        self._stop.set()
        try:
            self.game.close()  # before another server can have the port, and the save
        except OSError as exc:
            print(f"could not save to {self.game.save}: {exc}", file=sys.stderr)
        super().server_close()

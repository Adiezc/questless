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
import io
import ipaddress
import json
import mimetypes
import os
import secrets
import shutil
import sys
import threading
import time
from collections.abc import Callable
from datetime import date
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import SplitResult, parse_qs, unquote, urlsplit

from questless import __version__, ark, persistence, post, promise, signing, snapshot
from questless.api import Simulation, UnknownIdError
from questless.config import ConfigError, ScenarioConfig
from questless.contracts.model import Contract, Status
from questless.events import FORMAT as EVENTS_FORMAT
from questless.link import LinkError, check_key, name_of, new_key, outgoing, read, receive
from questless.player import ACTIONS as ALL_ACTIONS
from questless.player import ActionError, quote_buy, quote_caravan
from questless.post import Entry, Post
from questless.realm import FORMAT as REALM_FORMAT
from questless.realm import Realm, RealmConfig, Town
from questless.sim.players import id_of
from questless.sim.port import LETTERS, OPEN
from questless.sim.roads import ROAD_ACTIONS
from questless.sim.world import World

# A game can take every action but the realm's own (questless.sim.roads), a partner world's (POST
# /v1/letters) and those with a real date in them, which this server fills in (/v1/promise/...).
ACTIONS = {
    k: v
    for k, v in ALL_ACTIONS.items()
    if k not in ROAD_ACTIONS and k not in promise.ACTIONS and k not in LETTERS
}

FORMAT = "questless-api/1"
MAX_BODY = 64 * 1024
BLOCK = 256 * 1024
MAX_DAYS = 365  # per request, so one call can't hold the world for minutes
# A world this many days old gets a copy that opens fast, and a new one this often as it runs.
SNAPSHOT_FROM = 100
SNAPSHOT_EVERY = 30
COPY_EVERY = 60  # seconds a copy is handed out for before a player's request makes a new one
# Actions of a shared world that also change what the engine doesn't keep: keys, and who's done.
ELSEWHERE = {"join": "/v1/players", "ready": "/v1/ready"}
# What belongs to one town, in a world that has several.
IN_TOWN = frozenset(
    {"world", "player", "players", "contracts", "people", "appeals", "agenda", "story", "steering"}
    | {"quote"}
)
_CANT_SAVE = "this world can't be saved right now, so it takes no letters"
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


_SAY_WHO = "several people share this world, so say who: add ?as= and a player's id"


class Place:
    """One town, and everything a client may read of it or do there. ``who`` is the player asking in
    a shared world, or ``None`` for whoever runs it. A solo world has nobody to name. Every method
    takes the lock, so requests from several clients, and the clock, happen one after another."""

    hub: Game  # what the town belongs to
    sim: Simulation
    lock: threading.RLock
    shared: bool

    def _view(self, who: str | None) -> Simulation:
        return self.sim if who is None else self.sim.seat(who)

    def _seat(self, who: str | None) -> Simulation:
        if self.shared and who is None:
            raise _bad(_SAY_WHO)
        return self._view(who)

    def _where(self) -> dict[str, Any]:
        """Which town this is, if there are several."""
        return {}

    def players(self, who: str | None = None) -> list[dict[str, Any]]:
        with self.lock:
            return [{**p, "ready": p["id"] in self.hub.ready} for p in self._view(who).players()]

    def world(self, who: str | None = None) -> dict[str, Any]:
        with self.lock:
            sim, cfg, hub = self._view(who), self.sim.config, self.hub
            ending = hub.whole.standing.ending
            everyone = {
                "you": who,
                "players": len(hub.whole.players),
                "places": cfg.players.places if cfg.players else 1,
                "seconds_until_away": hub.when_ready,
            }
            return {
                "format": FORMAT,
                "questless": __version__,
                "run": hub.run,
                "name": cfg.name,  # not the description: authors use it to say what will happen
                "day": sim.day,
                "days": hub.config.days,  # how long its author meant it to last; it can go on
                "last_event": hub.event_count(who),
                "seconds_per_day": hub.clock,
                # Whether all of it is on disk: null where nothing is kept.
                "saved": hub.saved,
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
                # The last real day it is promised to run, once its keeper has announced an end.
                "closes": ending.last if ending else None,
                **(everyone if self.shared else {}),
                **self._where(),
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
            return {
                **self._seat(who).player(),
                "started_with": self.sim.config.player_wallet,
                **self._where(),
            }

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
                "why": self.hub.explain(self, c.id),
                **({"suspects": s} if (s := self.sim.suspects(c.id)) else {}),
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
            **({"progress": dict(c.progress)} if c.progress else {}),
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

    def act_signed(self, signed: Any, who: str | None = None) -> dict[str, Any]:
        """Do what a player signed. Whoever brings it, it's theirs, but one player's key can't
        bring another's."""
        try:
            said = signing.read(signed)
        except signing.SigningError as exc:
            raise _bad(str(exc)) from None
        if who is not None and said["player"] != who:
            raise _host_only("bring what somebody else signed")
        if not isinstance(said["player"], str) or not self.shared:
            raise _bad("only players in a shared world sign what they do")
        self.hub.check_player(said["player"])
        return self._signed(said["player"], said["action"], said["args"], signed)

    def _signed(self, who: str, action: str, args: Any, signed: dict[str, str]) -> dict[str, Any]:
        return self.act(action, args, who, signed)

    def act(
        self, action: Any, args: Any, who: str | None = None, signed: dict[str, str] | None = None
    ) -> dict[str, Any]:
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
                if signed is not None and who is not None:
                    result = self.sim.seat(who).act_signed(signed)
                else:
                    result = view.act(action, **args)
            except ActionError as exc:
                raise ApiError(HTTPStatus.CONFLICT, "not_allowed", str(exc)) from None
            except RecursionError:  # lists in lists in lists, before anything has happened
                raise _bad("args go too deep") from None
            self.hub._changed()
            if who is not None:  # busy again, so not done for today
                self.hub.active[who] = self.hub.now()
                self.hub.ready.discard(who)
            seen = None if self.shared and who is None else self.player(who)
            return {
                "result": result,
                "day": self.sim.day,
                "player": seen,
                **({"saved": False} if self.hub.unsaved else {}),  # it'd be gone after a crash
            }


class Game(Place):
    """One running world: its players and their keys, its days, its promise and its save. ``host``
    makes the right kind."""

    config: ScenarioConfig | RealmConfig

    def __init__(
        self,
        config: ScenarioConfig | RealmConfig | None,
        *,
        save: str | Path | None = None,
        clock: float | None = None,
        when_ready: float | None = None,
        now: Callable[[], float] = time.monotonic,
        today: Callable[[], date] = promise.today,
    ) -> None:
        self.hub = self
        self.save = Path(save) if save else None
        self.running: persistence.RunningFile | None = None  # from the first change, or write_save
        self.unsaved = False  # the last change couldn't be written
        self._copied = 0  # the day of the last snapshot
        self.stopped = False
        self.clock = clock  # seconds per day, or None when the game decides when a day passes
        self.lock = threading.RLock()
        self.resumed = bool(self.save and self.save.exists())
        if self.save and self.resumed:
            self._open(self.save)
            self.config = self.whole.original
        elif config is None:
            raise ConfigError(f"there is no world to run: {save} doesn't exist")
        else:
            self._make(config)
            self.config = config
        self.today = today  # the real day, for a world with a [promise]
        self.game_dir: Path | None = None  # the game a copy of this world comes with
        self._copy: tuple[float, bytes] | None = None  # when the last copy was made, and it
        self._copying = threading.Lock()
        self._seal: str | None = None  # today's, once somebody has asked
        self.seal_key: promise.SealKey | None = None
        self.warnings: list[str] = []  # what whoever starts it should know
        self.shared = self.whole.shared
        if when_ready is not None and not self.shared:
            raise ConfigError("this world has one player, so there is nobody to wait for")
        if when_ready is not None and clock is not None:
            raise ConfigError("days pass either on the clock or when everyone is ready, not both")
        self.when_ready = when_ready  # seconds after which somebody quiet holds nobody up
        self.now = now
        # When each player last did something. After a break, everyone gets time to come back.
        self.active: dict[str, float] = {}
        if self.resumed:
            self.active = dict.fromkeys(self.whole.players, now())
        self.ready: set[str] = set()  # done for today
        self.keys = self._read_keys()  # player id -> hash of their key
        self.book = self._read_book()  # partner world -> its link's key and where its server is
        self.calls: dict[str, dict[str, Any]] = {}  # how the last letter to or from each went
        self.post: Post | None = None  # the server's, if this world has a port
        self._new_seal_key = self._needs_seals and (
            self.seal_key is None or not self.seal_key.fits(self.whole)
        )
        if self._new_seal_key:
            if self.seal_key and self.save:  # another world's, perhaps by mistake: don't lose it
                theirs = persistence.keys_beside(self.save)
                shutil.copy2(theirs, theirs.with_name(theirs.name + ".old"))
                self.warnings.append(f"{theirs} is another world's. A copy ends in .keys.old.")
            self.seal_key = promise.SealKey.new(self.whole)
        if self.config.promise:
            size = self.save.stat().st_size if self.save and self.save.exists() else 0
            if ark.is_large(size, self.day):
                self.warnings.append("Copies of a world this large need --large to be opened.")
            if wrong := promise.wrong_clock(self.whole, self.today()):
                self.warnings.append(
                    f"{wrong[0].upper()}{wrong[1:]}. If it is right, give a sign of life now, or "
                    "players can't count your silence (POST /v1/promise/check-in)."
                )
        if self.whole.players and self.save:
            file = persistence.keys_beside(self.save)
            if lost := len(self.whole.players) - len(self.keys):
                self.warnings.append(
                    f"{lost} of the {len(self.whole.players)} players have no key in {file}. "
                    "If you moved the save, bring that file too. Otherwise give them new keys."
                )
            if self._new_seal_key and self.config.promise is not None:
                self.warnings.append(
                    f"{file} had no key for this world's seals, so there is a new one now. Seals "
                    "that players wrote down before will not fit any more."
                )
        if self._new_seal_key and self.save and self.has_port and self.sim.port()["links"]:
            self.warnings.append(
                f"{persistence.keys_beside(self.save)} had no key for this world's seals, so there "
                "is a new one now. If linked worlds kept seals of it from before, those will not "
                "fit any more."
            )
        self._first_sign()
        self.run = secrets.token_hex(4)  # changes when event numbers start again

    # --- what one world and a realm do differently ----------------------------------------------

    def _open(self, save: Path) -> None:
        self.sim = Simulation.load(save, quick=True)
        self.sim.events()  # start following now, so later calls never need a replay

    def _make(self, config: ScenarioConfig | RealmConfig) -> None:
        assert isinstance(config, ScenarioConfig)
        self.sim = Simulation.from_scenario(config)
        self.sim.events()

    @property
    def whole(self) -> World | Realm:
        """What is saved, promised and copied."""
        return self.sim.world

    @property
    def day(self) -> int:
        return self.whole.tick

    def place(self, who: str | None, town: str | None = None) -> Place:
        """Where a request happens."""
        return self

    def check_player(self, player_id: str) -> None:
        """Raises ``UnknownIdError`` for somebody who hasn't joined."""
        self.sim.seat(player_id)

    def explain(self, place: Place, contract_id: str) -> list[str]:
        return place.sim.explain(contract_id)

    def _add_player(self, player_id: Any, with_role: Any) -> None:
        self.sim.join(player_id, with_role=with_role)

    def _seen_today(self, who: str) -> None:
        """They are done, which counts as being there."""
        if self.sim.world.players[who].last_seen != self.day:  # once a day is enough
            self.sim.seat(who).ready()
            self._changed()

    def _step(self, days: int) -> Any:
        return self.sim.step(days)

    def _keep(self, action: str, **args: Any) -> None:
        self.sim.act(action, **args)

    def _promised(self, today: date) -> dict[str, Any]:
        return self.sim.promise(today)

    def _events(self, since: int, who: str | None) -> list[dict[str, Any]]:
        return self._view(who).events(since)

    def event_count(self, who: str | None = None) -> int:
        return self._view(who).event_count()

    def _snapshot(self, save: Path) -> None:
        self.sim.save_snapshot(save)

    # --- players --------------------------------------------------------------------------------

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
                self._add_player(player_id, with_role)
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
            self.check_player(player_id)
            key = secrets.token_urlsafe(24)
            while key.startswith("-"):  # a command line would take it for an option
                key = secrets.token_urlsafe(24)
            self._set_keys({**self.keys, player_id: _hashed(key)})
            return {"id": player_id, "key": key}

    def done(self, who: str | None, day: Any = None) -> dict[str, Any]:
        """``who`` is done for today. With ``when_ready``, that can end the day. ``day`` says which
        day they mean, so that asking twice can't skip one."""
        if day is not None and (not isinstance(day, int) or isinstance(day, bool)):
            raise _bad("day must be a whole number")
        with self.lock:
            if day not in (None, self.day):
                raise ApiError(
                    HTTPStatus.CONFLICT, "not_allowed", f"it's day {self.day}, not day {day}"
                )
            if who is None:
                raise _bad(_SAY_WHO)
            self._seen_today(who)
            self.active[who] = self.now()
            self.ready.add(who)
            self.end_day_if_done()
            return {"day": self.day, "waiting_for": sorted(self._here() - self.ready)}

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

    @property
    def _needs_seals(self) -> bool:
        """Whether anybody else needs to know that its past wasn't changed."""
        return self.shared or self.has_port

    def _read_keys(self) -> dict[str, str]:
        file = persistence.keys_beside(self.save) if self.save else None
        if not self._needs_seals or self.save is None or file is None or not file.exists():
            return {}
        if not self.resumed:  # they belong to a world that's gone, and could open this one
            try:
                file.unlink()
            except OSError as exc:
                raise ConfigError(f"{file} belongs to an older world. Delete it: {exc}") from None
            return {}
        try:
            keys, self.seal_key = persistence.read_keys(self.save)
        except ValueError:
            raise ConfigError(
                f"{file} can't be read. Restore it from a backup if you can. If not, delete it to "
                "start, and give each player a new key. Seals written down until now then stop "
                "working"
            ) from None
        return {p: h for p, h in keys.items() if p in self.whole.players}

    def _set_keys(self, keys: dict[str, str]) -> None:
        """Write the keys, then use them. If they can't be written nothing changes, because a key
        somebody replaced would work again the next time the server starts."""
        if self.save is not None:
            try:
                persistence.write_keys(self.save, keys, self.seal_key)
            except OSError as exc:
                file = persistence.keys_beside(self.save)
                print(f"could not save to {file}: {exc}", file=sys.stderr)
                raise ApiError(
                    HTTPStatus.INTERNAL_SERVER_ERROR,
                    "internal",
                    "the keys couldn't be saved, so none has changed. Once that's fixed, ask for a "
                    "new key for each player who needs one",
                ) from None
            self._new_seal_key = False
        self.keys = keys

    # --- other worlds ---------------------------------------------------------------------------

    @property
    def has_port(self) -> bool:
        return isinstance(self.whole, World) and self.whole.port is not None

    def _read_book(self) -> dict[str, Entry]:
        file = post.beside(self.save) if self.save else None
        if self.save is None or file is None or not file.exists():
            return {}
        if not self.resumed:  # it belongs to a world that's gone
            try:
                file.unlink()
            except OSError as exc:
                raise ConfigError(f"{file} belongs to an older world. Delete it: {exc}") from None
            return {}
        try:
            return post.read_book(self.save)
        except ValueError as exc:
            raise ConfigError(
                f"{exc}. Restore it from a backup if you can. If not, delete it to start, and "
                "agree on a new key with each partner"
            ) from None

    def _set_book(self, book: dict[str, Entry]) -> None:
        """Write the address book, then use it."""
        if self.save is not None:
            try:
                post.write_book(self.save, book)
            except OSError as exc:
                print(f"could not save to {post.beside(self.save)}: {exc}", file=sys.stderr)
                raise ApiError(
                    HTTPStatus.INTERNAL_SERVER_ERROR,
                    "internal",
                    "the links' keys couldn't be saved, so none has changed. If you were opening a "
                    "link, it has no key yet: once this is fixed, send the same without goods",
                ) from None
        self.book = book

    def _entry(self, partner: str) -> Entry | None:
        """What the post needs for a link, unless it was for one that has been opened again since:
        that one's key may be why it was closed."""
        entry, port = self.book.get(partner), self.sim.world.port
        link = port.links.get(partner) if port else None
        return entry if entry and link and entry.series == link.series else None

    def port(self, who: str | None = None) -> dict[str, Any]:
        """The port as anybody may see it, and for the host how the post is doing."""
        with self.lock:
            try:
                found = self.sim.port()
            except ActionError as exc:
                raise ApiError(HTTPStatus.CONFLICT, "not_allowed", str(exc)) from None
            if who is not None:
                return found
            calls = {}
            for partner in found["links"]:
                entry = self._entry(partner)
                last = self.calls.get(partner, {"day": None, "trouble": None})
                trouble = last["trouble"] if entry else "this link has no key yet"
                url = entry.url if entry else None
                calls[partner] = {"url": url, "last_heard": last["day"], "trouble": trouble}
            return {**found, "post": calls}

    def link(self, partner: str, body: dict[str, Any]) -> dict[str, Any]:
        """Open a link if ``goods`` are given, and set its key and its partner's address. Without a
        ``key`` it makes one, which can only be read in this answer."""
        if unknown := sorted(set(body) - {"goods", "series", "key", "url"}):
            raise _bad(f"unknown {', '.join(map(repr, unknown))}: give goods, series, key or url")
        key = body.get("key")
        try:
            if key is not None:
                check_key(key)
            url = None if body.get("url") is None else post.check_url(body["url"])
        except LinkError as exc:
            raise _bad(str(exc)) from None
        with self.lock:
            links = self.port()["links"]  # refuses a world without a port
            opening = "goods" in body
            if opening:
                try:
                    self.sim.act(
                        "open_link",
                        partner=partner,
                        goods=body["goods"],
                        series=body.get("series"),
                    )
                except ActionError as exc:
                    raise ApiError(HTTPStatus.CONFLICT, "not_allowed", str(exc)) from None
                self._changed()
                links = self.port()["links"]
            elif "series" in body:
                raise _bad("series goes with goods, when a link is opened")
            elif partner not in links:
                raise ApiError(
                    HTTPStatus.NOT_FOUND,
                    "not_found",
                    "there is no such link: give goods to open it",
                )
            if "url" not in body and partner in self.book:
                url = self.book[partner].url
            old, made = self._entry(partner), {}
            if key is None and old is not None:
                key = old.key
            elif key is None:
                key = new_key()
                made = {"key": key}
            entry = Entry(key, links[partner]["series"], url)
            self._set_book({**self.book, partner: entry})
            self.calls.pop(partner, None)
            if self.post is not None:
                self.post.forget(partner)
            return {"partner": partner, "series": links[partner]["series"], "url": url, **made}

    def letter(self, envelope: dict[str, Any]) -> dict[str, str]:
        """What a partner's server brought. The answer is what there is for them. The signature is
        their only key, so nothing else may be told to somebody whose letter doesn't have one."""
        refused = ApiError(
            HTTPStatus.FORBIDDEN,
            "forbidden",
            "that isn't a letter from a partner of this world. Both need the same key",
        )
        partner = envelope.get("from")
        entry = self._entry(partner) if isinstance(partner, str) else None
        if entry is None or not isinstance(partner, str):
            raise refused
        try:
            read(envelope, name_of(self.sim), partner, entry.key)  # before anybody has to wait
        except LinkError:
            raise refused from None
        with self.lock:
            if self._entry(partner) != entry:  # the key changed meanwhile
                raise refused
            if self.unsaved:
                raise ApiError(HTTPStatus.SERVICE_UNAVAILABLE, "internal", _CANT_SAVE)
            try:
                self._hear(partner, envelope, entry)
                return outgoing(self.sim, partner, entry.key, self._past)
            except LinkError as exc:
                self._note(partner, str(exc))
                raise ApiError(HTTPStatus.CONFLICT, "not_allowed", str(exc)) from None

    def _hear(self, partner: str, envelope: Any, entry: Entry) -> None:
        before = self.whole.tick, len(self.whole.actions)
        status = receive(self.sim, partner, envelope, entry.key)
        if (self.whole.tick, len(self.whole.actions)) != before:
            self._changed()
        if status == "frozen":
            raise LinkError(f"the link to {partner} is frozen")
        self._note(partner, None)

    def _note(self, partner: str, trouble: str | None) -> None:
        last = self.calls.get(partner, {"day": None})["day"] if trouble else self.day
        self.calls[partner] = {"day": last, "trouble": trouble}

    def calling(self) -> list[str]:
        """The partners to take letters to."""
        with self.lock:
            if self.unsaved:  # a partner must not be told what this world may forget
                return []
            links = self.sim.port()["links"]
            ours = [p for p, x in links.items() if x["status"] == OPEN]
            return [p for p in ours if (e := self._entry(p)) and e.url]

    def _same(self, partner: str, entry: Entry | None) -> bool:
        """Whether what somebody left with still holds: nothing was closed, started again or
        changed since."""
        return not self.stopped and self._entry(partner) == entry

    def call(self, partner: str) -> bool:
        """Take a partner what there is for them, and bring back what they have. Nobody has to wait
        for the trip. False if it should be left for a while."""
        entry = None
        try:
            with self.lock:
                entry = self._entry(partner)
                if entry is None or entry.url is None or self.unsaved:
                    return True
                envelope = outgoing(self.sim, partner, entry.key, self._past)
            answer = post.carry(entry.url, envelope)
            with self.lock:
                if self._same(partner, entry):
                    self._hear(partner, answer, entry)
            return True
        except LinkError as exc:
            with self.lock:
                if not self._same(partner, entry):
                    return True
                self._note(partner, str(exc))
        except Exception as exc:  # a bug: say so, and try again later
            print(f"the post to {partner}: {type(exc).__name__}: {exc}", file=sys.stderr)
        return False

    # --- the founding promise -------------------------------------------------------------------

    def _first_sign(self) -> None:
        """Somebody started this world today, so somebody is there."""
        if self.config.promise is not None and self.whole.standing.last_sign is None:
            self._keep("check_in", today=str(self.today()))

    def promise(self, who: str | None = None) -> dict[str, Any]:
        """What players are owed, how it stands, and a code for the history so far."""
        with self.lock:
            today = self.today()
            out = {**self._promised(today), "today": str(today)}
            if self.config.promise is None:
                return out
            if self.shared and self.seal_key:
                out["seal"] = self._sealed()
            return {**out, "you_may_copy": promise.may_copy(self.whole, who, today)}

    def _sealed(self) -> str | None:
        """Today's seal. It takes longer the more has happened, so it's made once a day."""
        if self._seal is None and self.seal_key is not None:
            self._seal = promise.seal(self.whole, self.day, self.seal_key)
        return self._seal

    def _past(self) -> str | None:
        """The seal that goes with a letter. Not one made with a key that could still be lost."""
        return None if self.save and self._new_seal_key else self._sealed()

    def keep_promise(self, what: str, body: dict[str, Any]) -> dict[str, Any]:
        """One of the host's four steps, dated today."""
        action, takes = {
            "check-in": ("check_in", ()),
            "end": ("announce_end", ("last", "why")),
            "stay": ("call_off_end", ()),
            "hand-over": ("hand_over", ("keeper", "why")),
        }[what]
        if set(body) != set(takes):
            raise _bad(f"this takes: {', '.join(takes) or 'nothing'}")
        args = {**body, "today": str(self.today())}
        if action == "hand_over":
            args["agreed"] = True  # whoever asks runs this world
        with self.lock:
            try:
                self._keep(action, **args)
            except ActionError as exc:
                raise ApiError(HTTPStatus.CONFLICT, "not_allowed", str(exc)) from None
            self._changed()
            return self.promise()

    def copy(self, who: str | None = None) -> bytes:
        """The whole world as an ark, for somebody its promise lets have one. Making one can take
        seconds, so players who ask at about the same time get the same one, and the world goes on
        meanwhile."""
        with self._copying:
            with self.lock:
                if not promise.may_copy(self.whole, who, self.today()):
                    raise ApiError(
                        HTTPStatus.FORBIDDEN,
                        "forbidden",
                        "this world's promise doesn't let you take a copy today (GET /v1/promise)",
                    )
                made = self._copy
                if who is not None and made and self.now() - made[0] < COPY_EVERY:
                    return made[1]
                contents = ark.gather(
                    self.whole, keys=self.keys, seal_key=self.seal_key, game=self.game_dir
                )
            out = io.BytesIO()
            ark.pack(contents, out, self.keeps)
            self._copy = (self.now(), out.getvalue())
            return self._copy[1]

    def copy_sent(self, who: str | None) -> None:
        """Keep that a player has a copy now, for the promise and for everybody to see. Once a day
        for each of them is enough."""
        with self.lock:
            today = str(self.today())
            if who is None or self.config.promise is None or self.stopped:
                return
            if self.whole.standing.copies.get(who) != today:
                self._keep("copy_taken", who=who, today=today)
                self._changed()

    def events(self, since: int = 0, who: str | None = None) -> dict[str, Any]:
        with self.lock:
            events = self._events(since, who)
            return {"format": EVENTS_FORMAT, "run": self.run, "events": events}

    # --- changing -------------------------------------------------------------------------------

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
            posted = self._step(days)
            self.ready.clear()
            self._seal = None
            self._changed()
            if self.post is not None:
                self.post.soon()
            lost = {"saved": False} if self.unsaved else {}
            return {"day": self.day, "posted": posted, **lost}

    def restart(self) -> dict[str, Any]:
        """Begin the same world again from day 0. A save file is kept beside it as ``.old``. In a
        shared world everybody joins again, with a new key."""
        with self.lock:
            if self.shared and self.config.promise is not None and self.whole.players:
                raise ApiError(
                    HTTPStatus.CONFLICT,
                    "not_allowed",
                    "people live here, and this world promised to keep their history. To close it, "
                    "announce an end (POST /v1/promise/end)",
                )
            if self.save:
                self._leave_whole()  # soon the only copy; if this fails, nothing has changed
            keys, book = self.keys, self.book
            try:
                if self.shared:
                    self._set_keys({})
                if book:  # the new world has no links
                    self._set_book({})
                if self.save and self.save.exists():
                    os.replace(self.save, self.save.with_name(self.save.name + ".old"))
            except (OSError, ApiError):  # the old world goes on, so its players and partners do too
                changed = self.keys != keys, self.book != book
                self.keys, self.book = keys, book  # even if they can't be written back
                if changed[0]:
                    self._set_keys(keys)
                if changed[1]:
                    self._set_book(book)
                raise
            if self.save:
                with contextlib.suppress(OSError):  # the old world's; it wouldn't fit the new one
                    snapshot.beside(self.save).unlink()
            self._make(self.config)
            self._first_sign()
            self._copied, self._copy, self._seal, self.calls = 0, None, None, {}
            self.run = secrets.token_hex(4)
            if self.shared:
                self.active, self.ready = {}, set()
            self._changed()
            return {"day": 0, "run": self.run}

    @property
    def saved(self) -> bool | None:
        """Whether everything that has happened is on disk. ``None`` where nothing is kept."""
        return None if self.save is None else not self.unsaved

    def write_save(self) -> None:
        """Write the whole save file, if there is one. Later changes are added beside it, a line
        each."""
        with self.lock:  # the clock may be running already
            if self.save is not None:
                if self.running:
                    self.running.stop()
                self.running = None
                self.running = persistence.RunningFile(self.whole, self.save)
                if self._new_seal_key and (self.config.promise is not None or self.has_port):
                    # Or a seal somebody writes down today would mean nothing after a restart.
                    persistence.write_keys(self.save, self.keys, self.seal_key)
                    self._new_seal_key = False
                self.unsaved = self.stopped = False

    def keeps(self, file: Path) -> bool:
        """Whether this is a save or something kept beside one, which hold what everybody did."""
        if file.name.lower().endswith((".ark", ".ark.part")):  # a whole world, keys and all
            return True
        if self.save is not None and persistence.belongs(self.save, file):
            return True
        return persistence.is_private(file)  # another world's, or a copy made by hand

    def _keep_copy(self, every: int) -> None:
        """Leave a copy of an old world beside its save, so that it opens fast next time. It takes
        about half a second (a big realm one or more), and does without if it can't be written."""
        day = self.day
        if self.save is None or day < SNAPSHOT_FROM or day - self._copied < every:
            return
        self._copied = day
        try:
            self._snapshot(self.save)
        except Exception as exc:  # the save has it all, so nothing is lost
            why = f"{type(exc).__name__}: {exc}"
            print(f"could not write {snapshot.beside(self.save)}: {why}", file=sys.stderr)

    def _leave_whole(self) -> None:
        """Leave one whole save, whatever has happened to the files."""
        assert self.save is not None
        persistence.write_whole(self.whole, self.save)
        self._keep_copy(1)
        if self.running:
            self.running.stop(remove=True)
        self.running, self.unsaved = None, False

    def close(self) -> None:
        """Leave one whole save, for good."""
        with self.lock:
            self.stopped = True
            running = self.running
            if running and running.holds(self.whole) and running.replaced():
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
                self.running.add(self.whole)
            else:
                self.write_save()
            self._keep_copy(SNAPSHOT_EVERY)
        except Exception as exc:  # the change itself happened, so don't fail the request
            print(f"could not save to {self.save}: {exc}", file=sys.stderr)
            self.unsaved = True
            if self.running:
                self.running.stop()
            self.running = None  # write everything again next time


class TownDesk(Place):
    """One town of a realm, for one request."""

    def __init__(self, hub: RealmGame, town: Town) -> None:
        self.hub, self.sim = hub, town
        self.lock, self.shared, self.town = hub.lock, hub.shared, town.id

    def _where(self) -> dict[str, Any]:
        assert isinstance(self.hub, RealmGame)
        asleep = self.hub.realm.asleep.get(self.town)
        return {"town": self.town, **({"asleep_since": asleep.since} if asleep else {})}


class RealmGame(Game):
    """A running realm of several towns (docs/REALMS.md). What a player asks or does happens in the
    town where they are, unless they name another they have been to."""

    realm: Realm

    def _open(self, save: Path) -> None:
        self.realm = Realm.load(save, quick=True)
        self.realm.follow()  # start now, so later calls never need a replay

    def _make(self, config: ScenarioConfig | RealmConfig) -> None:
        assert isinstance(config, RealmConfig)
        self.realm = Realm(config)
        self.realm.follow()

    @property
    def whole(self) -> World | Realm:
        return self.realm

    def place(self, who: str | None, town: str | None = None) -> Place:
        if town is None:
            if self.shared and who is None:
                raise _bad("this realm has several towns, so say which: add ?town= and its id")
            person = self.realm.people[who]
            if person.trip is not None:
                raise ApiError(
                    HTTPStatus.CONFLICT,
                    "not_allowed",
                    f"on the road to {person.trip.to} until day {person.trip.arrives}. Until then, "
                    "add ?town= to look at a town, or ask /v1/realm",
                )
            assert person.here is not None
            town = person.here
        if who is not None:
            self.realm.seat(who).town(town)  # refuses a town they have never been to
        return TownDesk(self, self.realm.town(town))

    def map(self, who: str | None = None) -> dict[str, Any]:
        """The towns, the roads between them as they are today, and who is where."""
        with self.lock:
            realm, cfg = self.realm, self.realm.config
            ending = realm.standing.ending
            known = realm.known(
                who
            )  # of thousands of towns, only those there is something to say of
            out: dict[str, Any] = {
                "format": FORMAT,
                "questless": __version__,
                "run": self.run,
                "name": cfg.name,
                "day": realm.day,
                "days": cfg.days,
                "last_event": self.event_count(who),
                "seconds_per_day": self.clock,
                "closes": ending.last if ending else None,
                "start": cfg.start,
                "towns": [{"id": t, "name": c.name} for t, c in cfg.towns.items() if t in known],
                "unknown": len(cfg.towns) - len(known),
                "roads": [
                    {
                        "between": list(road.between),
                        "days": road.days,
                        "open": realm.road_factor(road.id) > 0,
                    }
                    for road in cfg.routes
                    if known.issuperset(road.between)
                ],
                "may_carry": cfg.travel.carries,
                "saved": self.saved,
                "you": who,
                "journey": realm.player(who) if who is not None or not self.shared else None,
            }
            if cfg.players is None:
                return out
            return {
                **out,
                "places": cfg.players.places,
                "seconds_until_away": self.when_ready,
                "players": [
                    {
                        "id": p,
                        "ready": p in self.ready,
                        # Where everybody is, is for whoever runs it. A town says who is there.
                        **({"town": realm.people[p].here} if who is None else {}),
                    }
                    for p in realm.players
                ],
            }

    def travel(
        self, who: str | None, body: dict[str, Any], signed: dict[str, str] | None = None
    ) -> dict[str, Any]:
        unknown = sorted(set(body) - {"to", "goods", "coin"})
        if unknown or "to" not in body:
            raise _bad("this takes: to (a town's id), and if you like goods and coin")
        with self.lock:
            if self.shared and who is None:
                raise _bad(_SAY_WHO)
            try:
                arrives = self.realm.travel(
                    body["to"], body.get("goods"), body.get("coin"), player=who, signed=signed
                )
            except ActionError as exc:
                raise ApiError(HTTPStatus.CONFLICT, "not_allowed", str(exc)) from None
            self._changed()
            if who is not None:
                self.active[who] = self.now()
                self.ready.discard(who)
            return {"arrives": arrives, "day": self.day, "journey": self.realm.player(who)}

    def _signed(self, who: str, action: str, args: Any, signed: dict[str, str]) -> dict[str, Any]:
        if action == "travel":
            return self.travel(who, args, signed)
        if action == "sign_with":
            return self.for_all(who, action, args, signed)
        return self.place(who).act(action, args, who, signed)

    def for_all(
        self, who: str | None, action: str, args: Any, signed: dict[str, str] | None = None
    ) -> dict[str, Any]:
        """What counts in every town: a player's key to sign with, and giving it up."""
        if not isinstance(args, dict):
            raise _bad("args must be an object")
        _check_args(ACTIONS[action], args)
        if who is None and action == "sign_with" and self.shared:
            raise _bad(_SAY_WHO)
        with self.lock:
            result = None
            try:
                if who is None:
                    if action == "sign_with":
                        raise ActionError(
                            "this world has one player, so nobody else can act as them"
                        )
                    result = self.realm.act(action, **args)
                elif action == "unlock":
                    raise _host_only("give up somebody's key")
                elif signed is not None:
                    result = self.realm.seat(who).act_signed(signed)
                else:
                    self.realm.seat(who).sign_with(**args)
            except ActionError as exc:
                raise ApiError(HTTPStatus.CONFLICT, "not_allowed", str(exc)) from None
            self._changed()
            if who is not None:
                self.active[who] = self.now()
                self.ready.discard(who)
            return {
                "result": result,
                "day": self.day,
                "player": None if who is None else self.realm.player(who),
                **({"saved": False} if self.unsaved else {}),
            }

    def check_player(self, player_id: str) -> None:
        self.realm.seat(player_id)

    def explain(self, place: Place, contract_id: str) -> list[str]:
        assert isinstance(place, TownDesk)
        return self.realm.explain(place.town, contract_id)

    def _add_player(self, player_id: Any, with_role: Any) -> None:
        self.realm.join(player_id, with_role=with_role)

    def _seen_today(self, who: str) -> None:
        here = self.realm.people[who].here
        if here is None:  # on the road, where nothing they do is written down
            return
        town = self.realm.town(here)
        if town.world.players[who].last_seen != self.day:
            town.seat(who).ready()
            self._changed()

    def _step(self, days: int) -> Any:
        return self.realm.step(days)

    def _keep(self, action: str, **args: Any) -> None:
        self.realm.act(action, **args)

    def _promised(self, today: date) -> dict[str, Any]:
        return self.realm.promise(today)

    def _events(self, since: int, who: str | None) -> list[dict[str, Any]]:
        return self.realm.events(since, player=who)

    def event_count(self, who: str | None = None) -> int:
        return self.realm.event_count(who)

    def _snapshot(self, save: Path) -> None:
        self.realm.save_snapshot(save)


def host(config: ScenarioConfig | RealmConfig | None, **options: Any) -> Game:
    """The game that runs ``config``, or the save in ``options``: one world or a realm."""
    save = Path(options["save"]) if options.get("save") else None
    several = isinstance(config, RealmConfig)
    if save and save.exists():
        data = persistence.read_save(save)
        several = isinstance(data, dict) and data.get("format") == REALM_FORMAT
    return RealmGame(config, **options) if several else Game(config, **options)


def _check_args(handler: Callable[..., Any], args: dict[str, Any]) -> None:
    """Match ``args`` to the action's own parameters. The actions check the values."""
    params = list(inspect.signature(handler).parameters.values())[1:]  # not world
    if open_ended := any(p.kind is p.VAR_KEYWORD for p in params):  # it checks the rest itself
        params = [p for p in params if p.kind is not p.VAR_KEYWORD]
    names = [p.name for p in params]
    missing = [p.name for p in params if p.default is p.empty and p.name not in args]
    spare = set(args) - set(names)
    unknown = sorted(spare & {"self", "world", "action", "player"} if open_ended else spare)
    if missing or unknown:
        wrong = [f"missing {n!r}" for n in missing] + [f"unknown {n!r}" for n in unknown]
        raise _bad(f"{', '.join(wrong)}; this action takes: {', '.join(names)}")
    for p in params:
        if p.annotation in (str, "str") and not isinstance(args.get(p.name, ""), str):
            raise _bad(f"{p.name!r} must be text")


def _split(target: str) -> SplitResult:
    try:
        return urlsplit(target)
    except ValueError:  # such as an address with half an IPv6 host in it
        raise _no_such(target) from None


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
    url = _split(target)
    path = [unquote(p) for p in url.path.split("/") if p]
    query = parse_qs(url.query)
    named_by = parse_qs(url.query, keep_blank_values=True).get("as")  # empty mustn't mean the host

    host = who is None
    if game.shared and named_by:
        named = named_by[-1]
        if who not in (None, named):
            raise _host_only("act or look as somebody else")
        if not named:
            raise _bad("?as= needs a player's id")
        game.check_player(named)  # refuses anybody who hasn't joined
        who = named

    body = body or {}
    with game.lock:  # so that nobody travels between finding their town and the answer
        return _route(game, method, target, path, query, body, who, host)


def _route(
    game: Game,
    method: str,
    target: str,
    path: list[str],
    query: dict[str, list[str]],
    body: dict[str, Any],
    who: str | None,
    host: bool,
) -> Any:
    def number(name: str, default: int) -> int:
        text = query.get(name, [str(default)])[-1]
        if not text.isdecimal() or len(text) > 12:
            raise _bad(f"{name} must be a whole number")
        return int(text)

    if game.shared:
        match [method, *path]:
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
            case ["POST", "v1", "promise", *_] if not host:
                raise _host_only("say when it closes or who runs it")
            case ["POST", "v1", "links", *_] if not host:
                raise _host_only("open a link")
    match [method, *path]:
        case ["GET", "v1", "promise"]:
            return game.promise(who)
        case ["POST", "v1", "promise", "check-in" | "end" | "stay" | "hand-over" as what]:
            return game.keep_promise(what, body)
        case ["GET", "v1", "events"]:
            return game.events(number("since", 0), who)
        case ["GET", "v1", "port"] if not isinstance(game, RealmGame):
            return game.port(who)
        case ["POST", "v1", "links", partner] if not isinstance(game, RealmGame):
            return game.link(partner, body)
        case ["POST", "v1", "step"]:
            return game.step(body.get("days", 1))
        case ["POST", "v1", "restart"]:
            return game.restart()
        case ["GET", "v1", "realm"] if isinstance(game, RealmGame):
            return game.map(who)
        case ["POST", "v1", "travel"] if isinstance(game, RealmGame):
            return game.travel(who, body)
        case ["GET", "v1", what, *_] if what in IN_TOWN:
            pass
        case ["POST", "v1", "actions"]:
            pass
        case _:
            raise _no_such(target)
    if (method, path) == ("POST", ["v1", "actions"]):
        if "signed" in body:
            if len(body) > 1:
                raise _bad("signed: it says everything, so send nothing beside it")
            return game.act_signed(body["signed"], who)
        action = body.get("action")
        if isinstance(game, RealmGame) and action in ("sign_with", "unlock"):
            return game.for_all(who, action, body.get("args", {}))
    place = game.place(who, query.get("town", [None])[-1])
    match [method, *path]:
        case ["GET", "v1", "world"]:
            return place.world(who)
        case ["GET", "v1", "players"] if game.shared:
            return {"players": place.players(who)}
        case ["GET", "v1", "player"]:
            return place.player(who)
        case ["GET", "v1", "contracts"]:
            return {"contracts": place.contracts(query.get("status", [None])[-1], who)}
        case ["GET", "v1", "contracts", contract_id]:
            return place.contract(contract_id, who)
        case ["GET", "v1", "people"]:
            return {"people": place.people()}
        case ["GET", "v1", "people", npc_id]:
            return place.person(npc_id)
        case ["GET", "v1", "appeals"]:
            return {"appeals": place.appeals()}
        case ["GET", "v1", "agenda"]:
            return {"agenda": place.agenda(who)}
        case ["GET", "v1", "story"]:
            return {"story": place.story()}
        case ["GET", "v1", "steering"]:
            return place.steering()
        case ["GET", "v1", "quote"]:
            return place.quote(query.get("good", [""])[-1], number("qty", 1))
        case ["POST", "v1", "actions"]:
            return place.act(body.get("action"), body.get("args", {}), who)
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
        with contextlib.suppress(BrokenPipeError, ConnectionResetError):  # gone before the answer
            self._try(route)
            return
        self.close_connection = True

    def _try(self, route: Callable[[], None]) -> None:
        self._body_read = False
        chunked = "Transfer-Encoding" in self.headers
        if chunked or (self.command != "POST" and "Content-Length" in self.headers):
            self.close_connection = True  # nobody reads this body, so don't take it for a request
        try:
            if not self._is_letter():  # those are signed, so it doesn't matter how they got here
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
        path = _split(self.path).path
        if path.split("/")[1:2] != ["v1"]:
            self._file(path)
            return
        who = self._who()
        if path.rstrip("/") == "/v1/ark":  # the only answer that isn't JSON
            self._send(HTTPStatus.OK, self.server.game.copy(who), "application/zip")
            try:
                self.server.game.copy_sent(who)
            except Exception as exc:  # a bug, but the answer has gone, so there can't be another
                print(f"could not record a copy: {type(exc).__name__}: {exc}", file=sys.stderr)
            return
        self._json(respond(self.server.game, "GET", self.path, who=who))

    def _is_letter(self) -> bool:
        return self.command == "POST" and self.path == post.ADDRESS and self.server.game.has_port

    def _post(self) -> None:
        if self._is_letter():
            self._json(self.server.game.letter(self._body()))
            return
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
        if len(raw) < int(length):  # cut short, so what arrived may not be what was meant
            self.close_connection = True
            raise _bad("the body ended too soon")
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
        for start in range(0, len(body), BLOCK):  # the time a client has is for each of these
            self.wfile.write(body[start : start + BLOCK])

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
        self.game_dir = game.game_dir = Path(game_dir).resolve() if game_dir else None
        # A shared world always has a host's key, or leaving yours out would make you the host.
        self.made_key = game.shared and not token
        self.token = secrets.token_urlsafe(24) if self.made_key else token or None
        self.origins = tuple(o.rstrip("/") for o in origins)
        self._stop = threading.Event()
        super().__init__((host, port), Handler)
        if game.clock is not None:
            threading.Thread(target=self._tick, args=(game.clock,), daemon=True).start()
        if game.has_port:
            game.post = Post(game.calling, game.call)
            game.post.start()
        if isinstance(game, RealmGame) and game.realm.config.wilds:
            threading.Thread(target=self._ahead, daemon=True).start()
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

    def _ahead(self) -> None:
        """Get towns that somebody may soon be near ready, a little at a time, while nothing else
        needs the realm."""
        assert isinstance(self.game, RealmGame)
        pause = 1.0
        while not self._stop.wait(pause):
            try:
                with self.game.lock:
                    pause = 0.05 if self.game.realm.work_ahead() else 1.0
            except Exception as exc:  # a bug, but the game only gets slower without this
                print(f"could not work ahead: {type(exc).__name__}: {exc}", file=sys.stderr)
                return

    def server_close(self) -> None:
        self._stop.set()
        if self.game.post is not None:
            self.game.post.stop()
        try:
            self.game.close()  # before another server can have the port, and the save
        except Exception as exc:  # the port must be given back whatever happens
            print(f"could not save to {self.game.save}: {exc}", file=sys.stderr)
        super().server_close()

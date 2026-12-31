# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""``questless serve``: one running world that a game talks to over HTTP and JSON.

Any engine that can make a web request can use it. docs/GAME_API.md lists every address. It uses
only the standard library, and nothing in the simulation knows it exists.

Whoever can call it controls the world: they can move time and cause disasters as well as play.
So it listens only to this computer unless a token is set, and it's meant for your game or your
game's own server, not for players to call directly.
"""

from __future__ import annotations

import hmac
import inspect
import ipaddress
import json
import mimetypes
import os
import secrets
import sys
import threading
from collections.abc import Callable
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

from questless import __version__, persistence
from questless.api import Simulation, UnknownIdError
from questless.config import ConfigError, ScenarioConfig
from questless.contracts.model import Contract, Status
from questless.events import FORMAT as EVENTS_FORMAT
from questless.player import ACTIONS, ActionError, quote_buy, quote_caravan

FORMAT = "questless-api/1"
MAX_BODY = 64 * 1024
MAX_DAYS = 365  # per request, so one call can't hold the world for minutes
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


class Game:
    """One world and everything a client may ask of it. Every method takes the lock, so requests
    from several clients, and the clock, happen one after another."""

    def __init__(
        self,
        config: ScenarioConfig,
        *,
        save: str | Path | None = None,
        clock: float | None = None,
    ) -> None:
        self.save = Path(save) if save else None
        self.clock = clock  # seconds per day, or None when the game decides when a day passes
        self.lock = threading.RLock()
        self.resumed = bool(self.save and self.save.exists())
        if self.save and self.resumed:
            self.sim = Simulation.load(self.save)
            self.config = self.sim.world.original
        else:
            self.sim = Simulation.from_scenario(config)
            self.config = config
        if self.sim.world.shared:
            raise ConfigError(
                "this world is for several players, and questless serve is for one so far. Use "
                "Simulation.join in Python (docs/SHARED_WORLDS.md)"
            )
        self.sim.events()  # start following now, so later calls never need a replay
        self.run = secrets.token_hex(4)  # changes when event numbers start again

    # --- reading --------------------------------------------------------------------------------

    def world(self) -> dict[str, Any]:
        with self.lock:
            sim, cfg = self.sim, self.sim.config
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

    def agenda(self) -> list[dict[str, Any]]:
        with self.lock:
            return self.sim.agenda()

    def player(self) -> dict[str, Any]:
        with self.lock:
            return {**self.sim.player(), "started_with": self.sim.config.player_wallet}

    def contracts(self, status: str | None = None) -> list[dict[str, Any]]:
        with self.lock:
            if status is not None and status not in list(Status):
                raise _bad(f"status must be one of: {', '.join(Status)}")
            return [self._contract(c) for c in self.sim.contracts(status)]

    def contract(self, contract_id: str) -> dict[str, Any]:
        with self.lock:
            c = self.sim.contract(contract_id)
            return {
                **self._contract(c),
                "summary": self.sim.summarise(c.id),
                "why": self.sim.explain(c.id),
                **self.sim.lineage(c.id),
            }

    def _contract(self, c: Contract) -> dict[str, Any]:
        quote = self.sim.quote(c.id) if c.live else None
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

    def events(self, since: int = 0) -> dict[str, Any]:
        with self.lock:
            return {"format": EVENTS_FORMAT, "run": self.run, "events": self.sim.events(since)}

    # --- changing -------------------------------------------------------------------------------

    def act(self, action: Any, args: Any) -> dict[str, Any]:
        handler = ACTIONS.get(action) if isinstance(action, str) else None
        if handler is None:
            raise _bad(f"action must be one of: {', '.join(ACTIONS)}")
        if not isinstance(args, dict):
            raise _bad("args must be an object")
        _check_args(handler, args)
        with self.lock:
            try:
                result = self.sim.act(action, **args)
            except ActionError as exc:
                raise ApiError(HTTPStatus.CONFLICT, "not_allowed", str(exc)) from None
            self._changed()
            return {"result": result, "day": self.sim.day, "player": self.player()}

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
            self._changed()
            return {"day": self.sim.day, "posted": posted}

    def restart(self) -> dict[str, Any]:
        """Begin the same world again from day 0. A save file is kept beside it as ``.old``."""
        with self.lock:
            if self.save and self.save.exists():
                os.replace(self.save, self.save.with_name(self.save.name + ".old"))
            self.sim = Simulation.from_scenario(self.config)
            self.sim.events()
            self.run = secrets.token_hex(4)
            return {"day": 0, "run": self.run}

    def write_save(self) -> None:
        """Write the save file, if there is one. A crash part-way leaves the last good save."""
        if self.save is None:
            return
        part = self.save.with_name(self.save.name + ".part")
        with self.lock:  # the clock may be running already
            persistence.save(self.sim.world, part)
            os.replace(part, self.save)

    def _changed(self) -> None:
        try:
            self.write_save()
        except OSError as exc:  # the change itself happened, so don't fail the request
            print(f"could not save to {self.save}: {exc}", file=sys.stderr)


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


def respond(game: Game, method: str, target: str, body: dict[str, Any] | None = None) -> Any:
    """The answer to one request under ``/v1/``, ready for JSON. Raises ``ApiError`` or
    ``UnknownIdError``. It knows nothing about connections, so a page can use it too
    (``questless.web``)."""
    url = urlsplit(target)
    path = [unquote(p) for p in url.path.split("/") if p]
    query = parse_qs(url.query)

    def number(name: str, default: int) -> int:
        text = query.get(name, [str(default)])[-1]
        if not text.isdecimal() or len(text) > 12:
            raise _bad(f"{name} must be a whole number")
        return int(text)

    body = body or {}
    match [method, *path]:
        case ["GET", "v1", "world"]:
            return game.world()
        case ["GET", "v1", "player"]:
            return game.player()
        case ["GET", "v1", "contracts"]:
            return {"contracts": game.contracts(query.get("status", [None])[-1])}
        case ["GET", "v1", "contracts", contract_id]:
            return game.contract(contract_id)
        case ["GET", "v1", "people"]:
            return {"people": game.people()}
        case ["GET", "v1", "people", npc_id]:
            return game.person(npc_id)
        case ["GET", "v1", "appeals"]:
            return {"appeals": game.appeals()}
        case ["GET", "v1", "agenda"]:
            return {"agenda": game.agenda()}
        case ["GET", "v1", "story"]:
            return {"story": game.story()}
        case ["GET", "v1", "steering"]:
            return game.steering()
        case ["GET", "v1", "quote"]:
            return game.quote(query.get("good", [""])[-1], number("qty", 1))
        case ["GET", "v1", "events"]:
            return game.events(number("since", 0))
        case ["POST", "v1", "actions"]:
            return game.act(body.get("action"), body.get("args", {}))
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
        self._check_token()
        self._json(respond(self.server.game, "GET", self.path))

    def _post(self) -> None:
        self._check_token()
        self._json(respond(self.server.game, "POST", self.path, self._body()))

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
        if not file.is_relative_to(root) or not file.is_file():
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

    def _check_token(self) -> None:
        token = self.server.token
        if token is None:
            return
        given = self.headers.get("Authorization", "").removeprefix("Bearer ")
        if not hmac.compare_digest(given.encode(), token.encode()):
            raise ApiError(HTTPStatus.UNAUTHORIZED, "unauthorized", "missing or wrong token")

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
        self.token = token or None
        self.origins = tuple(o.rstrip("/") for o in origins)
        self._stop = threading.Event()
        super().__init__((host, port), Handler)
        if game.clock is not None:
            threading.Thread(target=self._tick, args=(game.clock,), daemon=True).start()

    @property
    def url(self) -> str:
        address = str(self.server_address[0])
        everywhere = ipaddress.ip_address(address).is_unspecified  # every address, ours included
        host = "localhost" if self.local or everywhere else address
        return f"http://{host}:{self.server_address[1]}"

    def _tick(self, seconds: float) -> None:
        while not self._stop.wait(seconds):
            self.game.advance()

    def server_close(self) -> None:
        self._stop.set()
        super().server_close()

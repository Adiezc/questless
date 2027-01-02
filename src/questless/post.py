# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""The post between worlds on different computers (docs/LINKED_WORLDS.md, "On two computers").

``questless serve`` keeps an address book here: the key of each link, and where the partner's server
is. It carries letters there and brings the partner's back in the answer, so only one of the two
servers has to be reachable. What a letter may do is up to ``questless.link`` and the port.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import socket
import ssl
import sys
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import asdict, dataclass
from http import HTTPStatus
from http.client import HTTPConnection, HTTPException, HTTPSConnection
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from questless.config import one_line
from questless.link import LinkError, check_key

FORMAT = "questless-links/1"
ADDRESS = "/v1/letters"
LARGEST = 64 * 1024  # bytes of an answer
TIMEOUT = 10.0  # seconds for a whole trip
CONNECT = 20.0  # and to be let in
OFTEN, SELDOM = 15.0, 600.0  # seconds between trips, and at most while a partner doesn't answer


@dataclass(frozen=True)
class Entry:
    """What one link needs besides what the world keeps."""

    key: str
    series: int  # of the link it was made for. One that is opened again needs a new key
    url: str | None = None  # None: the partner calls us


def check_url(url: Any) -> str:
    """The address of a partner's server, such as ``https://harbour.example``."""
    wrong = LinkError("url: give the address of the partner's server, like https://harbour.example")
    if not isinstance(url, str) or len(url) > 300 or not re.fullmatch("[!-~]+", url):
        raise wrong
    try:
        parts = urlsplit(url)
        known = parts.scheme in ("http", "https") and parts.hostname and parts.port != 0
    except ValueError:
        raise wrong from None
    if not known or parts.username is not None or "?" in url or "#" in url:
        raise wrong
    return url.rstrip("/").removesuffix("/v1")


# --- the address book -----------------------------------------------------------------------------
#
# Beside the save and never in it, because saves are shared. Unlike players' keys these can't be
# scrambled: signing a letter takes the key itself.


def beside(save: Path) -> Path:
    return save.with_name(save.name + ".links")


def read_book(save: Path) -> dict[str, Entry]:
    """Raises ``ValueError`` if the file is there and can't be read."""
    file = beside(save)
    if not file.exists():
        return {}
    try:
        data = json.loads(file.read_text(encoding="utf-8"))
        if data["format"] != FORMAT:
            raise ValueError
        book = {partner: Entry(**entry) for partner, entry in data["links"].items()}
        for entry in book.values():
            check_key(entry.key)
            if type(entry.series) is not int:
                raise ValueError
            if entry.url is not None:
                check_url(entry.url)
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        raise ValueError(f"{file} can't be read as a list of links") from None
    return book


def write_book(save: Path, book: dict[str, Entry]) -> None:
    """Only this computer's user may read it. A crash part-way leaves the last good one."""
    file = beside(save)
    part = file.with_name(file.name + ".part")
    part.unlink(missing_ok=True)
    with open(os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as out:
        json.dump({"format": FORMAT, "links": {p: asdict(e) for p, e in book.items()}}, out)
    os.replace(part, file)


# --- carrying letters -----------------------------------------------------------------------------


@contextlib.contextmanager
def reach(url: str, timeout: float, longest: float) -> Iterator[HTTPConnection]:
    """A connection to the server at ``url``, and to no other. After ``longest`` seconds it is cut
    off, and ``TimeoutError`` says so. A socket's own ``timeout`` isn't enough, because it starts
    again with every byte, so a slow server could hold it for ever."""
    parts = urlsplit(url)
    assert parts.hostname is not None  # check_url
    secure = parts.scheme == "https"
    kind = HTTPSConnection if secure else HTTPConnection
    # Always with a port, or it would take the end of an IPv6 address for one.
    conn = kind(
        parts.hostname, parts.port or (443 if secure else 80), timeout=min(timeout, CONNECT)
    )
    late = threading.Event()

    def hang_up() -> None:
        late.set()
        with contextlib.suppress(OSError):  # not SSLSocket's own, which isn't for other threads
            socket.socket.shutdown(sock, socket.SHUT_RDWR)

    clock = threading.Timer(longest, hang_up)
    clock.daemon = True
    try:
        HTTPConnection.connect(conn)
        sock: socket.socket = conn.sock  # the connection lets go of it before the answer is read
        sock.settimeout(timeout)
        if secure:
            sock = conn.sock = ssl.create_default_context().wrap_socket(
                sock, server_hostname=parts.hostname, do_handshake_on_connect=False
            )
        clock.start()
        if isinstance(sock, ssl.SSLSocket):
            sock.do_handshake()
        yield conn
        if late.is_set():
            raise TimeoutError
    except (OSError, HTTPException) as exc:
        if late.is_set():
            raise TimeoutError("it took too long") from None
        raise exc
    finally:
        clock.cancel()
        conn.close()


def carry(url: str, envelope: dict[str, str]) -> Any:
    """Take a letter to a partner's server, and return what it answers, which nobody has checked
    yet. Raises ``LinkError`` with why it didn't work.

    It goes to that address alone: no answer can send it on to another, such as one inside this
    network."""
    try:
        with reach(url, TIMEOUT, TIMEOUT) as conn:
            head = {"Content-Type": "application/json", "User-Agent": "questless"}
            path = urlsplit(url).path + ADDRESS
            conn.request("POST", path, json.dumps(envelope).encode(), head)
            answer = conn.getresponse()
            said = answer.read(LARGEST + 1)
        if answer.status != HTTPStatus.OK:
            raise LinkError(f"it answered {answer.status}{_why(said)}")
        if len(said) > LARGEST:
            raise ValueError
        return json.loads(said)
    except LinkError:
        raise
    except (OSError, HTTPException) as exc:
        raise LinkError(f"no answer: {one_line(str(exc))[:200] or type(exc).__name__}") from None
    except (ValueError, RecursionError):
        raise LinkError("what answers there isn't a Questless world") from None


def _why(said: bytes) -> str:
    try:
        why = json.loads(said)["error"]["message"]
    except (ValueError, KeyError, TypeError, RecursionError):
        return ""
    return f": {one_line(why)[:200]}" if isinstance(why, str) else ""


class Post:
    """Makes the trips, each partner's on its own, so that one who is slow holds up nobody else.

    ``rounds`` says which partners to call on now. ``trip`` calls on one, and returns whether that
    worked, or no longer matters."""

    def __init__(self, rounds: Callable[[], list[str]], trip: Callable[[str], bool]) -> None:
        self._rounds, self._trip = rounds, trip
        self._wake, self._stop = threading.Event(), threading.Event()
        self._away: dict[str, threading.Thread] = {}
        self._next: dict[str, float] = {}  # when to call on a partner again
        self._wait: dict[str, float] = {}  # and how long to leave it after that

    def start(self) -> None:
        threading.Thread(target=self._run, daemon=True).start()

    def soon(self) -> None:
        """There may be a new letter, so call on everybody who answered last time."""
        self._wake.set()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()

    def forget(self, partner: str) -> None:
        """Their address changed, so try at once."""
        self._away.pop(partner, None)  # whoever is still on the way to the old one
        self._next.pop(partner, None)
        self._wait.pop(partner, None)
        self._wake.set()

    def _run(self) -> None:
        while not self._stop.is_set():
            new = self._wake.wait(1)
            self._wake.clear()
            if self._stop.is_set():
                return
            try:
                self._round(new)
            except Exception as exc:  # a bug or no threads left, but the next round may work
                print(f"the post: {type(exc).__name__}: {exc}", file=sys.stderr)

    def _round(self, new: bool) -> None:
        for partner in self._rounds():
            there = self._away.get(partner)
            if there is not None and there.is_alive():
                if new:  # it set off before the news, so go again when it's back
                    self._next[partner] = 0.0
                continue
            fine = self._wait.get(partner, OFTEN) <= OFTEN
            if (new and fine) or time.monotonic() >= self._next.get(partner, 0.0):
                trip = threading.Thread(target=self._go, args=(partner,), daemon=True)
                self._away[partner] = trip
                self._next[partner] = time.monotonic() + self._wait.get(partner, OFTEN)
                trip.start()

    def _go(self, partner: str) -> None:
        if self._trip(partner):
            self._wait.pop(partner, None)
        else:
            wait = min(self._wait.get(partner, OFTEN) * 2, SELDOM)
            self._wait[partner] = wait
            self._next[partner] = time.monotonic() + wait

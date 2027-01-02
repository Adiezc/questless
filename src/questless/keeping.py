# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""Keeping a fresh copy of somebody else's world (docs/OUTLIVING.md, "If you play in one").

    questless ark keep https://harbour.example --out harbour.ark

A world can only be carried on by somebody who has it, and a server that is switched off hands out
nothing. So players fetch a copy now and then while it runs. Each new one is checked before it takes
the place of the last, and has to carry on from it: whoever runs the world can add to its history,
but can't change what a copy already holds without this saying so.
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass
from http import HTTPStatus
from http.client import HTTPConnection, HTTPException, HTTPSConnection
from pathlib import Path
from typing import IO
from urllib.parse import urlsplit

from questless import ark
from questless.ark import ArkError, Checked
from questless.config import one_line
from questless.link import LinkError
from questless.persistence import ReplayMismatch
from questless.post import check_url

TIMEOUT = 300.0  # seconds without a byte: making a copy of an old world can take minutes
LONGEST = 3600.0  # for the whole of it
_BLOCK = 1024 * 1024


@dataclass
class Kept:
    checked: Checked
    before: int | None  # the day of the copy it replaced


def keep(url: str, out: str | Path, *, key: str | None = None, large: bool = False) -> Kept:
    """Fetch a copy from a world's server, check it, and put it at ``out`` in place of an older one
    it carries on from. Raises ``ArkError`` with what went wrong. ``out`` is then as it was, and a
    copy that came but can't be trusted is left beside it under another name."""
    out = Path(out)
    older = ark.read(out, large=True) if out.exists() else None  # not some other file
    out.parent.mkdir(parents=True, exist_ok=True)
    part = out.with_name(out.name + ".part")
    try:
        part.unlink(missing_ok=True)
        with open(os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as file:
            _fetch(url, key, file)
        found = ark.read(part, large=large)
        try:
            checked = ark.check(part, large=large)
        except ReplayMismatch as exc:
            if found.same_engine:
                why = "its end doesn't follow from its history"
            else:
                theirs = one_line(str(found.manifest["questless"]))
                why = f"it runs on another engine ({theirs}), so this one can't check it"
            raise ArkError(f"{why}. {_aside(part, out, 'unchecked')}") from exc
        if older and (wrong := ark.departs(older, checked.ark)):
            raise ArkError(f"{wrong}. {_aside(part, out, 'differs')}")
        os.replace(part, out)
    finally:
        part.unlink(missing_ok=True)
    checked.ark.path = out
    return Kept(checked, int(older.manifest["day"]) if older else None)


def _aside(part: Path, out: Path, why: str) -> str:
    """Leave a copy that can't be trusted where it overwrites nothing that was there before."""
    number, there = 1, out.with_name(f"{out.stem}.{why}.ark")
    while there.exists():
        number += 1
        there = out.with_name(f"{out.stem}.{why}-{number}.ark")
    os.replace(part, there)
    return f"It is in {there}, and {out} {'is as it was' if out.exists() else 'was not made'}"


def _fetch(url: str, key: str | None, out: IO[bytes]) -> None:
    """Ask that address alone: no answer can send the player's key on to another."""
    try:
        parts = urlsplit(check_url(url))
    except LinkError:
        raise ArkError(
            "give the address of the world's server, such as https://harbour.example"
        ) from None
    assert parts.hostname is not None  # check_url
    secure = parts.scheme == "https"
    kind = HTTPSConnection if secure else HTTPConnection
    conn = kind(parts.hostname, parts.port or (443 if secure else 80), timeout=TIMEOUT)
    head = {"User-Agent": "questless"}
    if key is not None:
        if not key.isascii() or not key.isprintable():
            raise ArkError("that isn't a player's key")
        head["Authorization"] = f"Bearer {key}"
    until = time.monotonic() + LONGEST
    try:
        conn.request("GET", f"{parts.path}/v1/ark", headers=head)
        answer = conn.getresponse()
        if answer.status != HTTPStatus.OK:
            raise ArkError(f"the server answered {answer.status}{_why(answer.read(_BLOCK))}")
        size = 0
        while block := answer.read(_BLOCK):
            size += len(block)
            if size > ark.MOST_BYTES:
                raise ArkError(f"what it sent is over {ark.MOST_BYTES // 1024**3} GB")
            if time.monotonic() > until:
                raise ArkError("it took too long")
            out.write(block)
    except (OSError, HTTPException) as exc:
        why = one_line(str(exc))[:200] or type(exc).__name__
        raise ArkError(f"no copy came: {why}") from None
    finally:
        conn.close()


def _why(said: bytes) -> str:
    try:
        why = json.loads(said)["error"]["message"]
    except (ValueError, KeyError, TypeError, RecursionError):
        return ""
    return f": {one_line(why)[:300]}" if isinstance(why, str) else ""

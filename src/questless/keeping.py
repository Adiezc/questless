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

import contextlib
import glob
import os
import re
import tempfile
import time
from dataclasses import dataclass
from http import HTTPStatus
from http.client import HTTPException
from pathlib import Path
from typing import IO
from urllib.parse import urlsplit

from questless import ark
from questless.ark import UNREADABLE, ArkError, Checked
from questless.config import one_line
from questless.link import LinkError
from questless.persistence import ReplayMismatch
from questless.post import _why, check_url, reach

TIMEOUT = 300.0  # seconds without a byte: making a copy of an old world can take minutes
LONGEST = 3600.0  # for the whole of it


MOST_ASIDE = 5  # copies that couldn't be trusted, kept beside the good one
_BLOCK = 1024 * 1024


@dataclass
class Kept:
    checked: Checked
    before: int | None  # the day of the copy it replaced
    notes: list[str]  # what whoever keeps it should know


def keep(url: str, out: str | Path, *, key: str | None = None, large: bool = False) -> Kept:
    """Fetch a copy from a world's server, check it, and put it at ``out`` in place of an older one
    it carries on from. Raises ``ArkError`` with what went wrong. ``out`` is then as it was, and a
    copy that came but can't be trusted is left beside it under another name."""
    out = Path(out)
    if out.exists():
        ark.read(out, large=True)  # refuses some other file before anything is fetched
    out.parent.mkdir(parents=True, exist_ok=True)
    # A name of its own, because two of these may run at once. Only this user may read it.
    for left in out.parent.glob(f".{glob.escape(out.name)}-*.ark.part"):  # by one that was killed
        with contextlib.suppress(OSError):
            if time.time() - left.stat().st_mtime > 2 * LONGEST:
                left.unlink()
    handle, name = tempfile.mkstemp(dir=out.parent, prefix=f".{out.name}-", suffix=".ark.part")
    part = Path(name)
    try:
        with open(handle, "wb") as file:
            _fetch(url, key, file)
        try:
            return _take(part, out, key, large)
        except UNREADABLE as exc:
            if isinstance(exc, ArkError):
                raise
            raise ArkError(
                f"the world that came can't be read: {one_line(str(exc))[:300]}"
            ) from exc
    finally:
        part.unlink(missing_ok=True)


def _take(part: Path, out: Path, key: str | None, large: bool) -> Kept:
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
    older = ark.read(out, large=True) if out.exists() else None
    notes = list(checked.notes)
    whose = checked.whose(key) if key else None
    before: Path | None = None
    if older is not None:
        wrong = ark.departs(older, checked.ark)
        if wrong is None and key and whose is None and ark.opens(older, key):
            wrong = "your key opened your place in the older copy, and opens nobody's in this one"
        if wrong:
            raise ArkError(
                f"{wrong}. {_aside(part, out, 'differs')}. If you know why and want the new one, "
                "move the old one away first"
            )
        if changed := ark.changes(older, checked.ark):
            # Often honest, and sometimes not, so the older one stays too.
            before = _replaced(out, int(older.manifest["day"]))
            notes = [*changed, f"Your older copy is in {before}.", *notes]
    elif not checked.ark.same_engine:
        notes.append("The engine inside isn't the one that checked it.")
    if key:
        opens = f"{whose}'s place" if whose else "nobody's place"
        notes.insert(0, f"Your key opens {opens} in it.")
    if before is not None:
        try:
            os.link(out, before)  # so that there is a good copy at ``out`` all along
        except OSError:  # a disk that can't
            os.replace(out, before)
    os.replace(part, out)
    mine = re.compile(rf"{re.escape(out.stem)}\.day-\d+(-\d+)?\.ark")
    replaced = [p for p in out.parent.iterdir() if mine.fullmatch(p.name) and p != before]
    for old in sorted(replaced, key=lambda p: p.stat().st_mtime)[: -(MOST_ASIDE - 1)]:
        old.unlink(missing_ok=True)
    checked.ark.path = out
    return Kept(checked, int(older.manifest["day"]) if older else None, notes)


def _replaced(out: Path, day: int) -> Path:
    """A name that nothing has yet: a second change on the same day mustn't cost the first copy."""
    there, number = out.with_name(f"{out.stem}.day-{day}.ark"), 1
    while there.exists():
        number += 1
        there = out.with_name(f"{out.stem}.day-{day}-{number}.ark")
    return there


def _aside(part: Path, out: Path, why: str) -> str:
    """Leave a copy that can't be trusted beside the good one. After a few, the last is replaced, so
    that they can't fill the disk."""
    for number in range(1, MOST_ASIDE + 1):
        there = out.with_name(f"{out.stem}.{why}{'' if number == 1 else f'-{number}'}.ark")
        if not there.exists():
            break
    os.replace(part, there)
    return f"It is in {there}, and {out} {'is as it was' if out.exists() else 'was not made'}"


def _fetch(url: str, key: str | None, out: IO[bytes]) -> None:
    """Ask that address alone: no answer can send the player's key on to another."""
    try:
        url = check_url(url)
    except LinkError:
        raise ArkError(
            "give the address of the world's server, such as https://harbour.example"
        ) from None
    head = {"User-Agent": "questless"}
    if key is not None:
        if not key.isascii() or not key.isprintable():
            raise ArkError("that isn't a player's key")
        head["Authorization"] = f"Bearer {key}"
    try:
        with reach(url, TIMEOUT, LONGEST) as conn:
            conn.request("GET", f"{urlsplit(url).path}/v1/ark", headers=head)
            answer = conn.getresponse()
            if answer.status != HTTPStatus.OK:
                raise ArkError(f"the server answered {answer.status}{_why(answer.read(_BLOCK))}")
            size, whole = 0, answer.length
            while block := answer.read(_BLOCK):
                size += len(block)
                if size > ark.MOST_BYTES:
                    raise ArkError(f"what it sent is over {ark.MOST_BYTES // 1024**3} GB")
                out.write(block)
        if whole is not None and size < whole:
            raise ArkError(f"the download was cut short, after {size:,} of {whole:,} bytes")
    except (OSError, HTTPException) as exc:
        why = one_line(str(exc))[:200] or type(exc).__name__
        raise ArkError(f"no copy came: {why}") from None

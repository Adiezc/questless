# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""Save, load and replay.

The simulation is deterministic, so a save file is tiny: the full scenario, the player's action
log and the tick reached. Loading replays the run and checks the resulting state hash against the
one recorded at save time, so a save also proves that replay is exact.

A world that is being served would rewrite that whole file after every action, which gets slow once
there are many. So ``RunningFile`` adds one line per change to a second file beside it, ending in
``.running``, and ``load`` reads both.

``load`` replays from day 0. ``resume`` starts from a stored copy of the world if there is one that
fits (``questless.snapshot``), which is fast and proves nothing about the days before it.
"""

from __future__ import annotations

import contextlib
import errno
import json
import os
import re
import secrets
import sys
from collections import defaultdict
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Any, BinaryIO

from questless import __version__, snapshot
from questless.config import ScenarioConfig, parse_scenario, to_dict
from questless.events import EventLog
from questless.player import apply_action
from questless.promise import SealKey
from questless.sim.world import World, build_world

if TYPE_CHECKING:
    from questless.realm import Realm

FORMAT = "questless-save/1"
RUNNING_FORMAT = "questless-running/1"
KEYS_FORMAT = "questless-keys/1"
KEPT = (
    "",
    ".old",
    ".running",
    ".snapshot",
    ".keys",
    ".keys.old",
    ".links",  # questless.post
    ".lock",
)  # what a save and the files beside it end in


class ReplayMismatch(RuntimeError):
    """Replaying the save did not reproduce the recorded state."""


def replay(
    config: ScenarioConfig,
    actions: list[dict[str, Any]],
    until: int,
    watch: Callable[[World], None] | None = None,
) -> World:
    """Build the world and re-run it to tick ``until``, applying each logged action at the tick it
    was originally taken (before that tick's simulation step). ``watch`` is called with the new
    world, then after every action and every day; it must only read."""
    world = build_world(config)
    if watch:
        watch(world)
    _go_on(world, actions, until, watch)
    return world


def _go_on(
    world: World,
    actions: list[dict[str, Any]],
    until: int,
    watch: Callable[[World], None] | None = None,
) -> None:
    """Take ``world`` on to tick ``until``, with these actions on the way."""
    by_tick: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for entry in actions:
        by_tick[entry["tick"]].append(entry)
    for tick in range(world.tick, until + 1):
        for entry in by_tick.get(tick, []):
            who, signed = entry.get("player"), entry.get("signed")
            apply_action(world, entry["action"], player=who, signed=signed, **entry["args"])
            if watch:
                watch(world)
        if tick < until:
            world.step()
            if watch:
                watch(world)


def to_save(world: World | Realm) -> dict[str, Any]:
    if not isinstance(world, World):
        return world.to_save()
    return {
        "format": FORMAT,
        "questless_version": __version__,
        "scenario": to_dict(world.original),
        "tick": world.tick,
        "actions": world.actions,
        "state_hash": world.state_hash(),
    }


def save(world: World, path: str | Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(to_save(world), indent=2) + "\n")
    return path


def load(path: str | Path) -> World:
    """The world in a save, with whatever its running file has added since."""
    return from_save(read_save(Path(path)))


def resume(path: str | Path) -> tuple[World, EventLog | None]:
    """The same world, from the snapshot beside the save if one fits it, and the events that are
    kept with it. Without one this is ``load``."""
    data = read_save(Path(path))
    found = snapshot.read(Path(path), data) if data.get("format") == FORMAT else None
    if found:
        world, log = found
        try:
            _go_on(world, data["actions"][len(world.actions) :], data["tick"], log.observe)
        except Exception:  # noqa: BLE001 (the full replay says what is wrong, if anything is)
            return from_save(data), None
        if world.state_hash() == data["state_hash"]:
            return world, log
    return from_save(data), None


def read_save(path: Path) -> dict[str, Any]:
    """What is in a save, with whatever its running file has added since."""
    while True:
        before = _seen(path)
        data = json.loads(path.read_text())
        if isinstance(data, dict) and "running" in data:
            data = _with_changes(data, running_beside(path))
        if _seen(path) == before:  # else a server wrote it again in between
            return data


def running_beside(path: Path) -> Path:
    real = Path(os.path.realpath(path))  # a link to a save finds the same one
    return real.with_name(real.name + ".running")


def belongs(save: Path, file: Path) -> bool:
    """Whether ``file`` is this save or something kept beside it, or any world's link keys."""
    if file.name.casefold().endswith((".links", ".links.part")):
        return True
    real = Path(os.path.realpath(save))
    given = save.parent.resolve() / save.name  # the keys go by the name it was given
    names = {f"{path}{end}".casefold() for path in (real, given) for end in KEPT}
    return str(file.resolve()).removesuffix(".part").casefold() in names


_PRIVATE = re.compile(rb'"format"\s*:\s*"questless-(save|realm|running|snapshot|keys|links)/')


def is_private(file: Path) -> bool:
    """Whether ``file`` is a save, or something kept beside one, of any world and under any name:
    they hold what everybody did, or keys. A file that can't be read isn't called private."""
    try:
        with file.open("rb") as fh:
            last, started = b"", False
            while block := fh.read(1 << 20):
                if not started and (first := block.lstrip()[:1]):
                    if first != b"{":
                        return False  # none of them starts like this, so don't read all of a film
                    started = True
                last = last[-200:] + block
                if _PRIVATE.search(last):
                    return True
            return False
    except OSError:
        return False


class InUse(OSError):
    """Another program is running this save."""


@contextlib.contextmanager
def only_one(save: Path) -> Iterator[None]:
    """Hold a save, so that two servers never run the same one: each would write over what the
    other's players did. The system lets go by itself if this program dies. The empty ``.lock``
    file stays, because removing it would let a third server in beside a second.
    ``questless serve`` takes it. A program that runs a ``Game`` of its own has to ask for it."""
    real = Path(os.path.realpath(save))
    real.parent.mkdir(parents=True, exist_ok=True)
    with open(real.with_name(real.name + ".lock"), "ab") as file:
        if not _hold(file.fileno()):
            raise InUse(f"{save} is in use by another server")
        yield


def _hold(file: int) -> bool:
    """False if somebody else holds it. Some network drives can't tell, and then nobody does."""
    try:
        if sys.platform == "win32":
            import msvcrt

            msvcrt.locking(file, msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        return exc.errno not in (errno.EWOULDBLOCK, errno.EAGAIN, errno.EACCES, errno.EDEADLK)
    return True


# --- players' keys ------------------------------------------------------------------------------
#
# ``questless serve`` keeps the hash of each player's key beside the save, never in it, because
# saves are shared in bug reports. The seal key is with them (``questless.promise.SealKey``).


def keys_beside(save: Path) -> Path:
    return save.with_name(save.name + ".keys")


def read_keys(save: Path) -> tuple[dict[str, str], SealKey | None]:
    """The hash of each player's key, and the seal key, from beside a save. Raises ``ValueError``
    if the file is there and can't be read."""
    file = keys_beside(save)
    if not file.exists():
        return {}, None
    return parse_keys(file.read_text(encoding="utf-8"), str(file))


def parse_keys(text: str, where: str) -> tuple[dict[str, str], SealKey | None]:
    try:
        data = json.loads(text)
        players, seal = data["players"], data.get("seal")
        hashes = [*players.values(), *([] if seal is None else [seal["key"]])]
        if data["format"] != KEYS_FORMAT or not all(
            re.fullmatch("[0-9a-f]{64}", h) for h in hashes
        ):
            raise ValueError
        if seal is not None and not isinstance(seal["founding"], dict):
            raise ValueError
        seal_key = None if seal is None else SealKey(seal["key"], seal["founding"])
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        raise ValueError(f"{where} can't be read as a list of players' keys") from None
    return players, seal_key


def keys_text(players: dict[str, str], seal_key: SealKey | None) -> str:
    seal = {"seal": {"key": seal_key.key, "founding": seal_key.founding}} if seal_key else {}
    return json.dumps({"format": KEYS_FORMAT, "players": players, **seal}, indent=2)


def write_keys(save: Path, players: dict[str, str], seal_key: SealKey | None) -> None:
    """Only this computer's user may read them. A crash part-way leaves the last good ones."""
    file = keys_beside(save)
    part = file.with_name(file.name + ".part")
    part.unlink(missing_ok=True)
    with open(os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as out:
        out.write(keys_text(players, seal_key))
    os.replace(part, file)


def _seen(path: Path) -> tuple[int, int, int] | None:
    """What tells this file from another put in its place, or ``None`` if there is none."""
    try:
        found = path.stat()
    except FileNotFoundError:
        return None
    return found.st_ino, found.st_size, found.st_mtime_ns


def _header(running: Path) -> dict[str, Any] | None:
    """The first line of a running file, or ``None`` if this isn't one."""
    try:
        with running.open("rb") as file:
            entry = json.loads(file.readline(1000))
    except (FileNotFoundError, ValueError, RecursionError):
        return None
    return entry if isinstance(entry, dict) and entry.get("format") == RUNNING_FORMAT else None


def _with_changes(data: dict[str, Any], running: Path) -> dict[str, Any]:
    """``data`` brought up to date. A running file that carries on from some other save is left
    alone. A crash can leave the last line half written, so that one is left out if it can't be
    read."""
    header = _header(running)
    if header is None or header.get("id") != data["running"]:
        return data
    try:
        _first, *lines = running.read_bytes().removesuffix(b"\n").split(b"\n")
    except FileNotFoundError:  # the server has just stopped, and ``load`` will look again
        return data
    changes: list[dict[str, Any]] = []
    for number, line in enumerate(lines, 2):
        try:
            entry = json.loads(line)
            if not isinstance(entry["actions"], list) or not isinstance(entry["tick"], int):
                raise ValueError
            changes.append({k: entry[k] for k in ("tick", "actions", "state_hash")})
        except (ValueError, KeyError, TypeError, RecursionError):
            if number == len(lines) + 1:
                break
            day = changes[-1]["tick"] if changes else data["tick"]
            raise ValueError(
                f"{running} is damaged at line {number}. To open the world as it was just "
                f"before, on day {day}, keep a copy and delete everything from that line on"
            ) from None
    if not changes:
        return data
    added = [action for change in changes for action in change["actions"]]
    return {**data, **changes[-1], "actions": data["actions"] + added}


class RunningFile:
    """Keeps a world saved while it runs. It starts with a whole save, then ``add`` writes one line
    however long the world has been going. To leave a single save again, ``write_whole`` and then
    ``stop``.

    The save and its running file share a random id, so neither is ever read with another's."""

    def __init__(self, world: World | Realm, path: Path) -> None:
        self.path = Path(os.path.realpath(path))
        self._beside = running_beside(path)
        if _seen(self._beside) and self._beside.stat().st_size and not _header(self._beside):
            raise FileExistsError(f"{self._beside} is some other file, so move it first")
        self._id = secrets.token_hex(8)
        write_whole(world, self.path, self._id)
        part = self._beside.with_name(self._beside.name + ".part")
        header = json.dumps({"format": RUNNING_FORMAT, "id": self._id}).encode() + b"\n"
        with part.open("wb") as out:
            _finish(out, header)
        os.replace(part, self._beside)  # a new file, so another server's isn't written into
        self._file = open(self._beside, "ab", buffering=0)  # noqa: SIM115 (open until close)
        self._written = (world.tick, len(world.actions))
        self._whole = _seen(self.path)
        self._size = len(header)

    def intact(self) -> bool:
        """Whether both files are still as this left them. If somebody has replaced or removed one,
        nothing added would be found again, so start another ``RunningFile``."""
        now = _seen(self._beside)
        mine = (os.fstat(self._file.fileno()).st_ino, self._size)
        return _seen(self.path) == self._whole and now is not None and now[:2] == mine

    def add(self, world: World | Realm) -> None:
        """Write what has happened since the last call. After an ``OSError`` the file may end in
        half a line, so start another ``RunningFile``."""
        new = world.actions[self._written[1] :]
        entry = {"tick": world.tick, "actions": new, "state_hash": world.state_hash()}
        line = json.dumps(entry, separators=(",", ":")).encode() + b"\n"
        if self._file.write(line) != len(line):
            raise OSError("only part of a line could be written")
        self._written = (world.tick, len(world.actions))
        self._size += len(line)

    def holds(self, world: World | Realm) -> bool:
        """Whether everything that has happened was written."""
        return self._written == (world.tick, len(world.actions))

    def replaced(self) -> bool:
        """Whether somebody has put another save in this one's place."""
        return _seen(self.path) not in (None, self._whole)

    def stop(self, *, remove: bool = False) -> None:
        """Write no more. ``remove`` is for when the save has it all, or is another world's."""
        self._file.close()
        if remove:
            with contextlib.suppress(OSError):  # left behind, it belongs to no save
                if (_header(self._beside) or {}).get("id") == self._id:
                    self._beside.unlink()


def write_whole(world: World | Realm, path: Path, running: str | None = None) -> None:
    """A whole save. A crash part-way leaves the last good one."""
    path = Path(os.path.realpath(path))
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(path.name + ".part")
    data = to_save(world) | ({"running": running} if running else {})
    with part.open("wb") as out:
        _finish(out, json.dumps(data, indent=2).encode() + b"\n")
    os.replace(part, path)


def _finish(out: BinaryIO, data: bytes) -> None:
    """Write, and wait for the disk: these files are written rarely, and all else rests on them."""
    out.write(data)
    out.flush()
    os.fsync(out.fileno())


def from_save(data: dict[str, Any]) -> World:
    if data.get("format") == "questless-realm/1":
        raise ValueError(
            "this is a realm of several towns, which this command can't read yet. `questless run`, "
            "`serve` and `ark` can (docs/REALMS.md)"
        )
    if data.get("format") != FORMAT:
        raise ValueError(f"not a {FORMAT} file")
    world = replay(parse_scenario(data["scenario"], source="save"), data["actions"], data["tick"])
    if world.state_hash() != data["state_hash"]:
        raise ReplayMismatch(
            "replay did not reproduce the saved state (saved with questless "
            f"{data.get('questless_version')}, running {__version__})"
        )
    return world

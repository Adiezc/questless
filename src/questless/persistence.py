# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""Save, load and replay.

The simulation is deterministic, so a save file is tiny: the full scenario, the player's action
log and the tick reached. Loading replays the run and checks the resulting state hash against the
one recorded at save time, so a save also proves that replay is exact.

A world that is being served would rewrite that whole file after every action, which gets slow once
there are many. So ``RunningFile`` adds one line per change to a second file beside it, ending in
``.log``, and ``load`` reads both.
"""

from __future__ import annotations

import json
import os
from collections import defaultdict
from collections.abc import Callable
from pathlib import Path
from typing import Any

from questless import __version__
from questless.config import ScenarioConfig, parse_scenario, to_dict
from questless.player import apply_action
from questless.sim.world import World, build_world

FORMAT = "questless-save/1"
LOG_FORMAT = "questless-log/1"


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
    by_tick: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for entry in actions:
        by_tick[entry["tick"]].append(entry)
    for tick in range(until + 1):
        for entry in by_tick.get(tick, []):
            apply_action(world, entry["action"], player=entry.get("player"), **entry["args"])
            if watch:
                watch(world)
        if tick < until:
            world.step()
            if watch:
                watch(world)
    return world


def to_save(world: World) -> dict[str, Any]:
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
    log_beside(path).unlink(missing_ok=True)  # this save replaces whatever it carried on from
    return path


def load(path: str | Path) -> World:
    """The world in a save, with whatever its running file has added since."""
    path = Path(path)
    data = json.loads(path.read_text())
    log = log_beside(path)
    if isinstance(data, dict) and data.get("format") == FORMAT and log.exists():
        data = _with_log(data, log)
    return from_save(data)


def log_beside(path: Path) -> Path:
    return path.with_name(path.name + ".log")


def _base(data: dict[str, Any]) -> dict[str, Any]:
    """Which save a running file carries on from."""
    return {k: data[k] for k in ("tick", "state_hash")} | {"actions": len(data["actions"])}


def _with_log(data: dict[str, Any], log: Path) -> dict[str, Any]:
    """``data`` brought up to date. A crash can leave the last line half written, so that one is
    left out if it can't be read. A file that carries on from some other save is left alone: the
    save was written later, and has it all."""
    *lines, _unfinished = log.read_bytes().split(b"\n")
    changes: list[dict[str, Any]] = []
    for number, line in enumerate(lines, 1):
        try:
            entry = json.loads(line)
            if number == 1:
                if entry["format"] != LOG_FORMAT:
                    raise ValueError
                if entry["after"] != _base(data):
                    return data
            elif isinstance(entry["actions"], list) and isinstance(entry["tick"], int):
                changes.append({k: entry[k] for k in ("tick", "actions", "state_hash")})
            else:
                raise ValueError
        except (ValueError, KeyError, TypeError, RecursionError):
            if number == len(lines):
                break
            raise ValueError(f"{log} is damaged at line {number}") from None
    if not changes:
        return data
    added = [action for change in changes for action in change["actions"]]
    return {**data, **changes[-1], "actions": data["actions"] + added}


class RunningFile:
    """Keeps a world saved while it runs. It starts with a whole save, then ``add`` writes one line
    however long the world has been going. ``close`` leaves a single, whole save again."""

    def __init__(self, world: World, path: Path) -> None:
        self.path = path
        self._log = log_beside(path)
        self._actions = 0  # how many the files hold
        base = self._write(world)
        self._file = open(self._log, "wb", buffering=0)  # noqa: SIM115 (open until close)
        try:
            self._line({"format": LOG_FORMAT, "after": base})
        except OSError:
            self._file.close()
            raise
        self._lines = 0

    def add(self, world: World) -> None:
        """Write what has happened since the last call. After an ``OSError`` the file may end in
        half a line, so start another ``RunningFile``."""
        self._line(
            {
                "tick": world.tick,
                "actions": world.actions[self._actions :],
                "state_hash": world.state_hash(),
            }
        )
        self._actions = len(world.actions)
        self._lines += 1

    def close(self, world: World) -> None:
        """If the whole save can't be written, the running file stays, so nothing is lost."""
        self._file.close()
        if self._lines:
            self._write(world)
        self._log.unlink(missing_ok=True)

    def abandon(self) -> None:
        self._file.close()

    def _line(self, entry: dict[str, Any]) -> None:
        line = json.dumps(entry, separators=(",", ":")).encode() + b"\n"
        if self._file.write(line) != len(line):
            raise OSError("only part of a line could be written")

    def _write(self, world: World) -> dict[str, Any]:
        """The whole save. A crash part-way leaves the last good one."""
        part = self.path.with_name(self.path.name + ".part")
        data = to_save(world)
        part.parent.mkdir(parents=True, exist_ok=True)
        part.write_text(json.dumps(data, indent=2) + "\n")
        os.replace(part, self.path)
        self._actions = len(world.actions)
        return _base(data)


def from_save(data: dict[str, Any]) -> World:
    if data.get("format") != FORMAT:
        raise ValueError(f"not a {FORMAT} file")
    world = replay(parse_scenario(data["scenario"], source="save"), data["actions"], data["tick"])
    if world.state_hash() != data["state_hash"]:
        raise ReplayMismatch(
            "replay did not reproduce the saved state (saved with questless "
            f"{data.get('questless_version')}, running {__version__})"
        )
    return world

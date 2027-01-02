# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""A copy of a world as it stands, so that an old one opens without replaying every day.

A save proves itself by being replayed from day 0, which takes longer the older the world is. A
snapshot is a second file beside it, ending in ``.snapshot``, with the world and its events on one
day. Only what came after that day is then replayed.

It is a shortcut and never the record. One that is damaged, belongs to another save, or was made by
other code is ignored, and the save is replayed in full. Whoever can write the file can change what
is in it, so it proves nothing about the past: ``questless replay`` never reads one.

The state is pickled, because that opens ten years in a third of a second. An ordinary pickle can
run any code, so this one may only name the engine's own data classes and a few plain containers.
That is a second line of defence: a snapshot is for the computer that made it.
"""

from __future__ import annotations

import enum
import gc
import hashlib
import io
import json
import os
import pickle  # nosec B403 (see _Reader)
import random
import sys
import zlib
from collections import Counter, deque
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from copy import copy
from dataclasses import is_dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, TypeVar

from questless.config import to_dict
from questless.events import EventLog
from questless.sim.ids import Id

if TYPE_CHECKING:
    from questless.realm import Realm
    from questless.sim.world import World

Found = TypeVar("Found")

FORMAT = "questless-snapshot/1"
_PLAIN = {
    ("collections", "Counter"): Counter,
    ("collections", "deque"): deque,
    ("random", "Random"): random.Random,
}

# Where the classes a world is made of are.
_WITH_STATE = (
    "questless.aims",
    "questless.charter",
    "questless.config",
    "questless.contracts.",
    "questless.events",
    "questless.promise",
    "questless.quests",
    "questless.sim.",
    "questless.steering",
    "questless.story",
)


# What a realm keeps besides its towns. The module's other classes have no place in a snapshot.
_OF_A_REALM = ("Asleep", "News", "Person", "Shipment")


def beside(save: Path) -> Path:
    real = Path(os.path.realpath(save))
    return real.with_name(real.name + ".snapshot")


def write(save: Path, world: World, log: EventLog) -> None:
    """Keep ``world`` and its events beside ``save``. A crash part-way leaves the last one."""
    bare = copy(world)
    bare.actions = []  # the save has them
    write_state(save, (bare, log), to_dict(world.original), world)


def write_state(save: Path, state: Any, rules: dict[str, Any], of: World | Realm) -> None:
    """Keep ``state`` beside ``save``, with what tells ``read_state`` whether it fits."""
    body = pack(state)
    header = {
        "format": FORMAT,
        "code": _CODE,
        "scenario": _digest(rules),
        "tick": of.tick,
        "actions": len(of.actions),
        "actions_digest": _digest(of.actions),
        "state_hash": of.state_hash(),
        "body": hashlib.sha256(body).hexdigest(),
    }
    path = beside(save)
    part = path.with_name(path.name + ".part")
    part.write_bytes(json.dumps(header).encode() + b"\n" + body)
    os.replace(part, path)


def read(save: Path, data: dict[str, Any]) -> tuple[World, EventLog] | None:
    """The world on the day of the snapshot beside ``save``, whose contents are ``data``, or
    ``None`` if there is none that fits."""

    def build(state: Any, actions: list[dict[str, Any]]) -> tuple[World, tuple[World, EventLog]]:
        world, log = state
        world.actions = actions
        if not log.in_step(world):
            raise ValueError("the events are of another day")
        return world, (world, log)

    return read_state(save, data, data.get("scenario"), build)


def read_state(
    save: Path,
    data: dict[str, Any],
    rules: Any,
    build: Callable[[Any, list[dict[str, Any]]], tuple[World | Realm, Found]],
) -> Found | None:
    """What ``build`` makes of the state beside ``save`` and the actions until then. It returns the
    world too, which must have the hash that was written down."""
    try:
        first, body = beside(save).read_bytes().split(b"\n", 1)
        header = json.loads(first)
        done = header["actions"]
        actions = data["actions"][:done]
        if (
            header["format"] != FORMAT
            or header["code"] != _CODE
            or header["body"] != hashlib.sha256(body).hexdigest()
            or header["scenario"] != _digest(rules)
            or header["tick"] > data["tick"]
            or len(actions) != done
            or header["actions_digest"] != _digest(actions)
        ):
            return None
        world, found = build(unpack(body), actions)
        same = world.state_hash() == header["state_hash"]
    except Exception:  # whatever is wrong with it, the save can still be replayed
        return None
    return found if same else None


def pack(state: Any) -> bytes:
    """Part of a running world as bytes, to keep out of the way or beside a save."""
    return zlib.compress(_pickled(state), 1)


def unpack(blob: bytes) -> Any:
    return _unpickled(zlib.decompress(blob))


def _pickled(state: Any) -> bytes:
    out = io.BytesIO()
    pickler = pickle.Pickler(out, protocol=5)
    pickler.dispatch_table = {c: _by_value for c in _ours().values() if issubclass(c, enum.Enum)}
    with _no_collecting():
        pickler.dump(state)
    return out.getvalue()


def _unpickled(blob: bytes) -> Any:
    with _no_collecting():
        return _Reader(io.BytesIO(blob)).load()


class _Reader(pickle.Unpickler):
    """Refuses everything but plain data."""

    def __init__(self, file: io.BytesIO) -> None:
        super().__init__(file)
        self._allowed = _ours()

    def find_class(self, module: str, name: str) -> Any:
        found = _PLAIN.get((module, name)) or self._allowed.get((module, name))
        if found is None:
            raise pickle.UnpicklingError(f"{module}.{name} has no place in a snapshot")
        return found


def _ours() -> dict[tuple[str, str], type]:
    """The engine's data classes, enums and ids, and its few other classes that hold state."""
    from questless.sim.ledger import Ledger
    from questless.sim.rng import RngStreams
    from questless.sim.shocks import Modifiers

    states = (EventLog, Ledger, Modifiers, RngStreams)
    realm = sys.modules.get("questless.realm")
    found = {("questless.realm", n): getattr(realm, n) for n in _OF_A_REALM if realm}
    return found | {
        (cls.__module__, cls.__qualname__): cls
        for name, module in list(sys.modules.items())
        if name.startswith(_WITH_STATE)
        for cls in list(vars(module).values())
        if isinstance(cls, type)
        and cls.__module__ == name
        and (is_dataclass(cls) or issubclass(cls, (enum.Enum, Id)) or cls in states)
    }


def _by_value(member: enum.Enum) -> tuple[type, tuple[Any]]:
    return type(member), (member.value,)  # some Pythons would write a call to ``getattr``


def _digest(data: Any) -> str:
    blob = json.dumps(data, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode()).hexdigest()


def _code() -> str:
    """Tells this engine and Python from any other, so that a changed rule or field never meets a
    state it didn't make."""
    digest = hashlib.sha256(sys.version.encode())
    root = Path(__file__).parent
    for path in sorted(root.rglob("*.py")):
        digest.update(str(path.relative_to(root)).encode() + b"\0" + path.read_bytes())
    return digest.hexdigest()


# Read as the engine loads, because its files may be updated while a world runs.
_CODE = _code()


@contextmanager
def _no_collecting() -> Iterator[None]:
    """Making a few hundred thousand objects at once is four times faster without the collector."""
    was = gc.isenabled()
    gc.disable()
    try:
        yield
    finally:
        if was:
            gc.enable()

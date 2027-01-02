# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""Letters between two worlds that different people run (docs/LINKED_WORLDS.md).

    from questless import Simulation, link

    key = link.new_key()                     # both owners need the same one, and nobody else
    link.exchange(harbour, valley, key)      # after each day: whoever has a letter waiting sends it

What a letter may do is up to the port it reaches (``questless.sim.port``). This module only makes
sure of who wrote it. The two worlds share one key for each link, so a leak harms that link alone.
It proves to each of them that a letter is the other's, and proves nothing to anybody else: either
of them could have written it.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
from collections.abc import Callable
from typing import Any

from questless.api import Simulation
from questless.config import ConfigError
from questless.player import ActionError
from questless.sim import port

PROTOCOL = "questless-link/1"
LARGEST = 32 * 1024  # characters of a letter
_FIELDS = ("protocol", "from", "to", "letter")


class LinkError(ValueError):
    """The letter wasn't taken. Nothing was changed."""


def new_key() -> str:
    return secrets.token_hex(32)


def check_key(key: Any) -> None:
    if not isinstance(key, str) or not re.fullmatch("[0-9a-f]{64}", key):
        raise LinkError("that isn't the key of a link (questless.link.new_key)")


def name_of(sim: Simulation) -> str:
    """What partners call this world."""
    if sim.world.config.port is None:
        raise LinkError("this world has no [port], so it can't link to another")
    return sim.world.config.port.name


def seal(
    sender: str, to: str, letter: dict[str, Any] | None, key: str, past: str | None = None
) -> dict[str, str]:
    """A signed envelope. The letter travels as text, so that what is signed is exactly what is
    read. ``None`` is an empty envelope, which only asks for the partner's letter. ``past`` is the
    sender's seal of everything that has happened there (``questless.promise.seal``)."""
    text = json.dumps(letter, sort_keys=True, separators=(",", ":"))
    envelope = {"protocol": PROTOCOL, "from": sender, "to": to, "letter": text}
    if past is not None:
        envelope["past"] = past
    return {**envelope, "signature": _signature(envelope, key)}


def _signature(envelope: dict[str, str], key: str) -> str:
    check_key(key)
    past = [envelope["past"]] if "past" in envelope else []
    signed = json.dumps([*(envelope[f] for f in _FIELDS), *past]).encode()
    return hmac.new(key.encode(), signed, hashlib.sha256).hexdigest()


def read(envelope: Any, me: str, partner: str, key: str) -> dict[str, Any] | None:
    """The letter inside, if ``partner`` sealed it for the world called ``me``."""
    if (
        not isinstance(envelope, dict)
        or set(envelope) - {"past"} != {*_FIELDS, "signature"}
        or not all(isinstance(v, str) for v in envelope.values())
    ):
        raise LinkError("that isn't a letter from another world")
    if not envelope["signature"].isascii():  # or it couldn't be compared
        raise LinkError("that isn't a letter from another world")
    if envelope["protocol"] != PROTOCOL:
        raise LinkError(f"this engine only reads {PROTOCOL}")
    if (envelope["from"], envelope["to"]) != (partner, me):
        raise LinkError(f"that letter isn't from {partner} to {me}")
    if len(envelope["letter"]) > LARGEST:
        raise LinkError("that letter is too long")
    if not hmac.compare_digest(_signature(envelope, key).encode(), envelope["signature"].encode()):
        raise LinkError(f"the signature is wrong, so that letter isn't from {partner}")
    try:
        letter = json.loads(envelope["letter"])
        return None if letter is None else port.check_letter(letter)
    except (ValueError, RecursionError) as exc:  # ConfigError is one
        raise LinkError(f"{partner}'s letter can't be read: {exc}") from None


def outgoing(
    sim: Simulation, partner: str, key: str, past: Callable[[], str | None] = lambda: None
) -> dict[str, str]:
    """What to send a partner now: the last letter to them, again and again until they answer it,
    or an empty envelope. Repeating one is harmless. Raises ``LinkError`` while the link
    isn't open. ``past`` makes this world's seal, for a letter that needs one."""
    me, link = name_of(sim), _with(sim, partner)
    if link.status != port.OPEN:
        raise LinkError(f"the link to {partner} is {link.status}")
    return seal(me, partner, link.letter, key, past() if link.letter else None)


def receive(sim: Simulation, partner: str, envelope: Any, key: str) -> str:
    """Take in what a partner sent. Returns ``"heard"``, ``"nothing new"`` or ``"frozen"``. Raises
    ``LinkError`` for a letter that isn't theirs, can't be read or is out of step, and while the
    link isn't open."""
    letter = read(envelope, name_of(sim), partner, key)
    link = _with(sim, partner)
    if letter is None or port.heard_already(link, letter):
        return "nothing new"
    try:
        past = {"past": envelope["past"]} if "past" in envelope else {}
        status = sim._apply(None, "hear_link", {"partner": partner, "letter": letter, **past})
    except ActionError as exc:
        raise LinkError(str(exc)) from exc
    return "heard" if status == port.OPEN else status


def exchange(a: Simulation, b: Simulation, key: str) -> None:
    """Carry what two worlds in this program have for each other. Whatever can't be taken is left,
    like a letter to somebody who is away."""
    check_key(key)
    for sender, to in ((a, b), (b, a)):
        try:
            envelope = outgoing(sender, name_of(to), key)
            receive(to, name_of(sender), envelope, key)
        except LinkError:
            continue


def _with(sim: Simulation, partner: str) -> port.Link:
    try:
        return port._link(sim.world, partner)
    except ConfigError as exc:
        raise LinkError(str(exc)) from exc

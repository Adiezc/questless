# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""Players sign what they do, so that nobody else can do it in their name (docs/SHARED_WORLDS.md,
section 8).

A player's ordinary key goes to the server with every request, so whoever runs the server, or a
copy of the world, can use it. A signing key never leaves the player's device. Once they have shown
the world the public half (``sign_with``), it takes nothing in their name that isn't signed, not
even from whoever runs it. The signatures stay in the history, so every replay checks them again.

What is signed is a text, so that both sides read the same bytes:

    {"player": "ada", "day": 12, "chain": "...", "action": "buy",
     "args": {"good": "food", "qty": 2}}

``chain`` ties each one to the one before, to this world and to whoever keeps it, so a signed
action can't be used twice, left out from the middle, or carried over to a world with another name
or to a copy that somebody else has taken over.

The signatures are Ed25519 (RFC 8032), which browsers and phones can make. Python's standard library
can't, so the arithmetic is here. It is for checking: making signatures with it takes a time that
depends on the secret key, so a game should sign with its platform's own library.
"""

from __future__ import annotations

import hashlib
import json
import re
import secrets
from functools import lru_cache
from typing import Any, Protocol

_SIGNATURE = re.compile("[0-9a-f]{128}")
LONGEST = 64 * 1024  # characters of one signed action
FIELDS = frozenset({"player", "day", "chain", "action", "args"})


class SigningError(ValueError):
    """It isn't signed, or not by them, or not for this moment."""


# --- what is signed -----------------------------------------------------------------------------


def first_link(world: str, player: str, public: str, fresh: str) -> str:
    """Where a player's chain starts, in the world with this name. ``fresh`` is random and counts
    once in a world, so nobody can start the same chain there again."""
    return _hash(f"questless-signing/1\n{player}\n{public}\n{fresh}\n{world}")


def next_link(text: str) -> str:
    return _hash(text)


def after_handover(chain: str, keeper: str, since: str, origin: str | None) -> str:
    """Somebody else keeps the world now. From here on a copy and the world it came from take
    different signatures."""
    return _hash(f"handed over\n{chain}\n{since}\n{origin or ''}\n{keeper}")


def _hash(text: str) -> str:
    """Simple enough for a game to work out its own chain instead of asking the server."""
    return hashlib.sha256(_bytes(text)).hexdigest()


def _bytes(text: str) -> bytes:
    return text.encode("utf-8", "surrogatepass")  # JSON can hold half a character


def write(player: str, day: int, chain: str, action: str, args: dict[str, Any]) -> str:
    """The text to sign. Any JSON with these five fields will do."""
    return json.dumps(
        {"player": player, "day": day, "chain": chain, "action": action, "args": args}
    )


def sealed(secret: str, text: str) -> dict[str, str]:
    """What to send: the text and its signature."""
    return {"text": text, "signature": sign(secret, _bytes(text))}


def read(signed: Any) -> dict[str, Any]:
    """What a signed text says. Nobody has checked the signature yet."""
    if (
        not isinstance(signed, dict)
        or set(signed) != {"text", "signature"}
        or not all(isinstance(v, str) for v in signed.values())
        or len(signed["text"]) > LONGEST
    ):
        raise SigningError("signed: expected a text and its signature")
    if not _SIGNATURE.fullmatch(signed["signature"]):
        raise SigningError("signature: expected 128 digits and letters a to f")
    try:
        said = json.loads(signed["text"], parse_constant=_no_constant)
    except (ValueError, RecursionError):
        raise SigningError("the signed text isn't valid JSON") from None
    if (
        not isinstance(said, dict)
        or set(said) != FIELDS
        or not isinstance(said["action"], str)
        or not isinstance(said["args"], dict)
    ):
        raise SigningError(f"the signed text needs exactly: {', '.join(sorted(FIELDS))}")
    return said


class Signs(Protocol):
    """Somebody who may sign what they do: a player of one world, or a person in a realm."""

    public: str | None
    chain: str


def begin(
    who: Signs, world: str, player: str, public: Any, fresh: Any, log: list[dict[str, Any]]
) -> None:
    """From now on ``who`` signs with the secret half of ``public``. ``log`` is what everybody has
    done so far. Raises ``SigningError``."""
    if not is_public(public):
        raise SigningError("public: expected an Ed25519 public key as 64 digits and letters a to f")
    if not isinstance(fresh, str) or not re.fullmatch("[0-9a-f]{32,64}", fresh):
        raise SigningError("fresh: expected 32 to 64 random digits and letters a to f")
    if any(a["action"] == "sign_with" and a["args"]["fresh"] == fresh for a in log):
        raise SigningError("fresh: that was used before, and then old signatures would count again")
    who.public = public
    # After a signed action the chain is that action's, so this is only for the first.
    who.chain = first_link(world, player, public, fresh)


def require(
    who: Signs,
    player: str,
    day: int,
    action: str,
    args: dict[str, Any],
    signed: Any,
    named: bool = False,
) -> None:
    """Raise ``SigningError`` if somebody who signs didn't sign this. ``ready`` only says that they
    are there, and the server says it for them. ``named`` is for an action with ``by`` in it, which
    was filled in if they left it out."""
    if who.public is None:
        if signed is not None:
            raise SigningError(f"{player} hasn't shown this world a key to sign with (sign_with)")
        return
    if action == "ready" and signed is None:
        return
    if signed is not None and named and "by" not in read(signed)["args"]:
        args = {k: v for k, v in args.items() if k != "by"}
    check(signed, who.public, player, day, who.chain, action, args)


def news(entry: dict[str, Any]) -> tuple[str, str, str, dict[str, Any]] | None:
    """What everybody hears of an action about signing: its type, whom it's about, the text and the
    data. ``None`` for any other."""
    args = entry["args"]
    if entry["action"] == "sign_with":
        who = entry["player"]
        text = f"{who} signs what they do from now on, so nobody else can act as them."
        if "signed" in entry:
            text = f"{who} changed the key they sign with."
        return "player.signs", who, text, {"key": args["public"]}
    if entry["action"] == "unlock":
        who, why = args["who"], args["why"]
        text = f"{who} no longer signs what they do. Whoever runs this world turned it off: {why}"
        return "player.unlocked", who, text, {"why": why}
    return None


def _no_constant(name: str) -> None:
    raise ValueError(f"{name} isn't a number")


def check(
    signed: Any, public: str, player: str, day: int, chain: str, action: str, args: dict[str, Any]
) -> None:
    """Raise ``SigningError`` unless this player signed exactly this, here and today."""
    if signed is None:
        raise SigningError(f"{player} signs what they do, so nothing else counts as theirs")
    said = read(signed)
    if said["player"] != player or said["action"] != action or not same(said["args"], args):
        raise SigningError("what was signed is something else")
    if type(said["day"]) is not int or said["day"] != day:
        raise SigningError(f"that was signed for day {str(said['day'])[:20]}, and it's day {day}")
    if said["chain"] != chain:
        raise SigningError("that doesn't follow what they signed last: ask for the chain again")
    if not _verified(public, signed["text"], signed["signature"]):
        raise SigningError(f"that isn't {player}'s signature")


_seen: dict[bytes, None] = {}  # what held before, because a world is replayed again and again


def _verified(public: str, text: str, signature: str) -> bool:
    mark = hashlib.sha256(json.dumps([public, signature, text]).encode()).digest()
    if mark in _seen:
        return True
    if not verify(public, _bytes(text), signature):
        return False
    if len(_seen) >= 200_000:
        _seen.clear()
    _seen[mark] = None
    return True


def same(a: Any, b: Any) -> bool:
    """Equal as JSON, where ``1``, ``1.0`` and ``true`` aren't the same."""
    return json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)


# --- Ed25519 (RFC 8032, section 5.1) ------------------------------------------------------------

_P = 2**255 - 19
_L = 2**252 + 27742317777372353535851937790883648493
_D = -121665 * pow(121666, _P - 2, _P) % _P
_ROOT = pow(2, (_P - 1) // 4, _P)  # of -1
_Point = tuple[int, int, int, int]  # X, Y, Z, T with x = X/Z, y = Y/Z, xy = T/Z
_ZERO: _Point = (0, 1, 1, 0)


def _add(p: _Point, q: _Point) -> _Point:
    a = (p[1] - p[0]) * (q[1] - q[0]) % _P
    b = (p[1] + p[0]) * (q[1] + q[0]) % _P
    c = 2 * p[3] * q[3] * _D % _P
    d = 2 * p[2] * q[2] % _P
    e, f, g, h = b - a, d - c, d + c, b + a
    return e * f % _P, g * h % _P, f * g % _P, e * h % _P


def _times(n: int, p: _Point) -> _Point:
    out = _ZERO
    while n:
        if n & 1:
            out = _add(out, p)
        p = _add(p, p)
        n >>= 1
    return out


def _equal(p: _Point, q: _Point) -> bool:
    return (p[0] * q[2] - q[0] * p[2]) % _P == 0 and (p[1] * q[2] - q[1] * p[2]) % _P == 0


def _x(y: int, sign: int) -> int | None:
    if y >= _P:
        return None
    square = (y * y - 1) * pow(_D * y * y + 1, _P - 2, _P) % _P
    if square == 0:
        return None if sign else 0
    x = pow(square, (_P + 3) // 8, _P)
    if (x * x - square) % _P:
        x = x * _ROOT % _P
    if (x * x - square) % _P:
        return None
    return _P - x if x & 1 != sign else x


def _write(p: _Point) -> bytes:
    one = pow(p[2], _P - 2, _P)
    x, y = p[0] * one % _P, p[1] * one % _P
    return (y | (x & 1) << 255).to_bytes(32, "little")


def _read(data: bytes) -> _Point | None:
    y = int.from_bytes(data, "little")
    sign = y >> 255
    y &= (1 << 255) - 1
    x = _x(y, sign)
    return None if x is None else (x, y, 1, x * y % _P)


_Y = 4 * pow(5, _P - 2, _P) % _P
_BASE = _read(_Y.to_bytes(32, "little"))
assert _BASE is not None


def _number(*parts: bytes) -> int:
    return int.from_bytes(hashlib.sha512(b"".join(parts)).digest(), "little")


def _halves(secret: str) -> tuple[int, bytes]:
    digest = hashlib.sha512(bytes.fromhex(secret)).digest()
    a = int.from_bytes(digest[:32], "little")
    return (a & ((1 << 254) - 8)) | (1 << 254), digest[32:]


def new_secret() -> str:
    return secrets.token_hex(32)


def public_of(secret: str) -> str:
    assert _BASE is not None
    return _write(_times(_halves(secret)[0], _BASE)).hex()


def sign(secret: str, message: bytes) -> str:
    assert _BASE is not None
    a, prefix = _halves(secret)
    public = bytes.fromhex(public_of(secret))
    r = _number(prefix, message) % _L
    start = _write(_times(r, _BASE))
    s = (r + _number(start, public, message) * a) % _L
    return (start + s.to_bytes(32, "little")).hex()


def verify(public: str, message: bytes, signature: str) -> bool:
    assert _BASE is not None
    if not is_public(public) or not _SIGNATURE.fullmatch(signature):
        return False
    key, given = _key(public), bytes.fromhex(signature)
    start, s = _read(given[:32]), int.from_bytes(given[32:], "little")
    if key is None or start is None or s >= _L:
        return False
    k = _number(given[:32], bytes.fromhex(public), message) % _L
    return _equal(_times(s, _BASE), _add(start, _times(k, key)))


@lru_cache(maxsize=256)
def _key(public: str) -> _Point | None:
    return _read(bytes.fromhex(public))


def is_public(public: Any) -> bool:
    """Whether this can be a public key. The few points that anybody could sign for are refused."""
    if not isinstance(public, str) or not re.fullmatch("[0-9a-f]{64}", public):
        return False
    point = _key(public)
    return point is not None and not _equal(_times(8, point), _ZERO)

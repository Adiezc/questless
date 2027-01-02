# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""The founding promise: what a world's players are owed if whoever runs it stops.

``[promise]`` in a world file says how much notice players get, who may take a copy of the world,
who may carry it on and on what terms. It is fixed on day 0 like every other rule, no vote can
touch it, and it binds whoever takes over as well.

The engine keeps the parts of it that software can keep:

- an end can only be announced with the promised notice, and never brought forward;
- whoever runs the world gives a sign of life now and then, and counts as gone once they have been
  silent for as long as the promise says;
- from the moment an end is announced, or they have gone silent, every player may take a copy;
- somebody can take over only once the world has ended, its keeper has gone silent or its keeper
  agrees, and only if the promise lets them. Then the last keeper's power over events ends.

Each of these is an action in the log, so a copy carries its own history of who kept it. The dates
in them are real ones, given by whoever calls: nothing in the simulation reads a clock.

What software can't do is make somebody keep a promise. docs/OUTLIVING.md says what is left to
trust. ``questless.ark`` is the copy itself.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
from bisect import bisect_left
from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING, Any, TypeAlias

from questless.config import ConfigError, _keys, _one_of, _pos_int, parse_scenario, to_dict

if TYPE_CHECKING:
    from questless.config import ScenarioConfig
    from questless.realm import Realm, RealmConfig
    from questless.sim.world import TickStats, World
    from questless.steering import SteeringConfig

    # What can make a promise: one world, or a realm of several towns, which makes one for them all.
    Kept: TypeAlias = World | Realm
    KeptConfig: TypeAlias = ScenarioConfig | RealmConfig

SUCCESSORS, PLAYERS, KEEPER = "successors", "players", "keeper"
LEAST_DAYS, MOST_DAYS = 7, 3650  # of notice and of silence
LONGEST_LICENCE = 200  # characters
NO_PROMISE = (
    "This world makes no promise. If whoever runs it stops, it may be gone, with everything that "
    "was done in it."
)
ACTIONS = frozenset({"check_in", "announce_end", "call_off_end", "hand_over", "copy_taken"})


@dataclass(frozen=True)
class PromiseConfig:
    by: str  # who makes it
    notice_days: int  # real days between announcing the end and the end
    silence_days: int  # real days without a sign of life before the keeper counts as gone
    licence: str  # the terms on which the world and its game may be carried on
    copies: str = SUCCESSORS  # who may take a copy while all is well: SUCCESSORS or PLAYERS
    successors: tuple[str, ...] = ()  # who is asked first to carry it on
    anyone_may_continue: bool = True  # or only the successors
    power_passes_to: str = KEEPER  # who steers after a handover: KEEPER or PLAYERS
    includes_game: bool = True  # whether a copy has the game's own files too
    keeps_name: bool = True  # whether it may carry on under its name
    # Real days after which the newest copy a player has is too old, so that everybody may take one.
    fresh_copy_days: int | None = None


@dataclass(frozen=True)
class Ending:
    last: str  # the last real day it is promised to run, such as "2032-05-01"
    said: str  # when that was announced
    tick: int
    why: str


@dataclass(frozen=True)
class Keeper:
    """Somebody who took the world over."""

    who: str
    since: str
    tick: int
    why: str
    origin: str | None = None  # the state hash of the copy they started from


@dataclass
class Standing:
    """How the promise stands. Only actions change it."""

    last_sign: str | None = None
    latest: str | None = None  # the latest day any of this was done on; it never goes back
    ending: Ending | None = None
    keepers: list[Keeper] = field(default_factory=list)
    copies: dict[str, str] = field(default_factory=dict)  # the day each player last took a copy


def today() -> date:
    """The real day, the same everywhere on Earth."""
    return datetime.now(UTC).date()


# --- reading ------------------------------------------------------------------------------------


def parse_promise(table: Any) -> PromiseConfig:
    from questless.steering import LONGEST_NAME, _people
    from questless.story import _text

    where = "promise"
    _keys(
        table,
        where,
        required={"by", "notice_days", "silence_days", "licence"},
        optional={
            "copies",
            "successors",
            "anyone_may_continue",
            "power_passes_to",
            "includes_game",
            "keeps_name",
            "fresh_copy_days",
        },
    )
    days: dict[str, Any] = {}
    for key in ("notice_days", "silence_days", "fresh_copy_days"):
        if key not in table and key == "fresh_copy_days":
            continue
        days[key] = _pos_int(table[key], f"{where}.{key}")
        if not LEAST_DAYS <= days[key] <= MOST_DAYS:
            raise ConfigError(f"{where}.{key}: from {LEAST_DAYS} to {MOST_DAYS} days")
    flags: dict[str, Any] = {}
    for key in ("anyone_may_continue", "includes_game", "keeps_name"):
        flags[key] = table.get(key, True)
        if not isinstance(flags[key], bool):
            raise ConfigError(f"{where}.{key}: expected true or false")
    named = table.get("successors", [])
    successors = () if named in ([], ()) else _people(named, f"{where}.successors")
    copies = _one_of(table.get("copies", SUCCESSORS), (SUCCESSORS, PLAYERS), f"{where}.copies")
    if not successors:
        if not flags["anyone_may_continue"]:
            raise ConfigError(f"{where}: with no successors, nobody could ever carry it on")
        if copies == SUCCESSORS:
            raise ConfigError(
                f"{where}: with no successors, nobody would have a copy if you vanished. Name "
                f'some, or let players take one (copies = "{PLAYERS}")'
            )
    return PromiseConfig(
        by=_text(table["by"], f"{where}.by", LONGEST_NAME),
        licence=_text(table["licence"], f"{where}.licence", LONGEST_LICENCE),
        copies=copies,
        successors=successors,
        power_passes_to=_one_of(
            table.get("power_passes_to", KEEPER), (KEEPER, PLAYERS), f"{where}.power_passes_to"
        ),
        **days,
        **flags,
    )


def _steerings(cfg: KeptConfig) -> dict[str, SteeringConfig | None]:
    """Who steers, by town. One world is a town without a name."""
    towns: Mapping[str, ScenarioConfig] = getattr(cfg, "towns", None) or {"": cfg}
    return {t: c.steering for t, c in towns.items()}


def check_promise(cfg: KeptConfig) -> None:
    """What only makes sense together with the rest of the world."""
    if cfg.promise is None or cfg.promise.power_passes_to == KEEPER:
        return
    for town, steering in _steerings(cfg).items():
        if steering is None or steering.vote is None:
            raise ConfigError(
                f"promise.power_passes_to: players can only steer {town or 'this world'} if it "
                "says how they vote ([steering.vote], docs/STEERING.md)"
            )


def promise_dict(promise: PromiseConfig) -> dict[str, Any]:
    """The TOML-shaped table, for saves. A field added later must be left out while it has its
    default, or the ``promise_id`` of every older promise would change."""
    table = {k: list(v) if isinstance(v, tuple) else v for k, v in asdict(promise).items()}
    if promise.fresh_copy_days is None:
        del table["fresh_copy_days"]
    return table


def promise_id(promise: PromiseConfig) -> str:
    """Tells one promise from any other, so that a player can see whether theirs was swapped."""
    blob = json.dumps(promise_dict(promise), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode()).hexdigest()[:16]


def standing_dict(standing: Standing) -> dict[str, Any]:
    """For saves' state hashes and arks. ``copies`` is left out while nobody has taken one, or the
    hashes of every older world would change."""
    out = asdict(standing)
    if not standing.copies:
        del out["copies"]
    return out


# --- keeping it ---------------------------------------------------------------------------------


def _promise(world: Kept) -> PromiseConfig:
    if world.config.promise is None:
        raise ConfigError("this world made no promise (it has no [promise] table)")
    return world.config.promise


def _date(text: Any, where: str) -> date:
    # Only this one form, because older Pythons read fewer.
    if not isinstance(text, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", text):
        raise ConfigError(f"{where}: expected a date such as 2032-05-01")
    try:
        return date.fromisoformat(text)
    except ValueError:
        raise ConfigError(f"{where}: there is no such day as {text}") from None


def _later(day: date, days: int, where: str) -> date:
    try:
        return day + timedelta(days=days)
    except OverflowError:
        raise ConfigError(f"{where}: too far away") from None


def _why(text: Any) -> str:
    from questless.story import LONGEST_REASON, _text

    return _text(text, "why", LONGEST_REASON)


def _sign(world: Kept, now: date) -> None:
    """Whoever runs the world did something on the day ``now``."""
    world.standing.last_sign = str(now)
    world.standing.latest = max(world.standing.latest or "", str(now))


def check_in(world: Kept, today: str) -> str:
    _promise(world)
    now = _date(today, "today")
    _sign(world, now)
    return str(now)


def announce_end(world: Kept, last: str, why: str, today: str) -> str:
    promise = _promise(world)
    now, end = _date(today, "today"), _date(last, "last")
    why = _why(why)
    before = world.standing.ending
    if before is None:
        # From the latest day on record, or setting the clock back would eat up the notice.
        since = max(now, _date(world.standing.latest or str(now), "latest"))
        soonest = _later(since, promise.notice_days, "today")
        if end < soonest:
            raise ConfigError(
                f"this world promised {_days(promise.notice_days)} of notice, so it can end on "
                f"{soonest} at the soonest"
            )
    elif end < _date(before.last, "last"):
        raise ConfigError(f"players were told {before.last}, so it can't end sooner than that")
    world.standing.ending = Ending(str(end), str(now), world.tick, why)
    _sign(world, now)
    return str(end)


def call_off_end(world: Kept, today: str) -> str:
    _promise(world)
    now = _date(today, "today")
    if world.standing.ending is None:
        raise ConfigError("no end has been announced")
    world.standing.ending = None
    _sign(world, now)
    return str(now)


def hand_over(
    world: Kept,
    keeper: str,
    why: str,
    today: str,
    agreed: bool = False,
    origin: str | None = None,
    trust_clock: bool = False,
) -> str:
    """Record who has taken over. ``pass_power`` does the rest."""
    from questless.steering import _person

    promise, now = _promise(world), _date(today, "today")
    keeper, why = _person(keeper, "keeper"), _why(why)
    for name, flag in (("agreed", agreed), ("trust_clock", trust_clock)):
        if not isinstance(flag, bool):
            raise ConfigError(f"{name}: expected true or false")
    if origin is not None and not (
        isinstance(origin, str) and re.fullmatch(r"[0-9a-f]{64}", origin)
    ):
        raise ConfigError("origin: expected a world's state hash")
    if not promise.anyone_may_continue and keeper not in promise.successors:
        raise ConfigError(
            f"only {_and(promise.successors)} may carry this world on, not {keeper!r}"
        )
    overruled = trust_clock and wrong_clock(world, now) is not None
    if not agreed and (reason := _running(world, now) if overruled else still_kept(world, now)):
        raise ConfigError(reason)
    if overruled:  # or the wrong date would still count against the new keeper
        world.standing.latest = None
    world.standing.keepers.append(Keeper(keeper, str(now), world.tick, why, origin))
    world.standing.ending = None
    _sign(world, now)
    return keeper


def copy_taken(world: Kept, who: str, today: str) -> str:
    """Record that a player was sent a whole copy. It isn't a sign of life from whoever runs the
    world: a server hands out copies by itself."""
    _promise(world)
    now = _date(today, "today")
    if not isinstance(who, str) or who not in world.players:
        raise ConfigError(f"no player {who!r}")
    world.standing.copies[who] = str(now)
    return str(now)


def pass_power(world: World, to: str, keeper: str) -> None:
    """The last keeper steers no more. ``world.original`` stays as it was, as with votes."""
    from questless.steering import Window

    steering = world.config.steering
    if steering is None:  # whoever runs the world decides, so there is nothing to take away
        return
    if to == PLAYERS:
        assert steering.vote is not None  # check_promise
        vote = replace(steering.vote, window=Window(world.tick))
        steering = replace(steering, studio=None, campaign=None, vote=vote)
    else:
        window = Window(world.tick)
        if steering.studio:
            studio = replace(steering.studio, who=(keeper,), window=window)
            steering = replace(steering, studio=studio)
        if steering.campaign:
            campaign = replace(steering.campaign, game_masters=(keeper,), window=window)
            steering = replace(steering, campaign=campaign)
    world.config = replace(world.config, steering=steering)


def silent_for(world: Kept, today: date) -> int | None:
    """Real days since whoever keeps the world last gave a sign of life. ``None`` if this copy never
    recorded one."""
    seen = world.standing.last_sign
    return None if seen is None else max((today - _date(seen, "last_sign")).days, 0)


def wrong_clock(world: Kept, today: date) -> str | None:
    """What to say if the last sign of life is still to come, so that some clock was wrong. Nothing
    can be granted then: a copy that is given away can't be taken back."""
    seen = world.standing.last_sign
    if seen is None or (_date(seen, "last_sign") - today).days <= 2:  # two clocks can differ a bit
        return None
    return (
        f"the last sign of life is from {seen}, but this computer's clock says {today}. Check the "
        "clock"
    )


def _running(world: Kept, today: date) -> str | None:
    """What still stands in the way once the last sign of life is known to have a wrong date: an end
    that was announced and hasn't come, unless that was said on a wrong date too."""
    ending = world.standing.ending
    if ending is None or has_ended(world, today):
        return None
    if (_date(ending.said, "said") - today).days > 2:
        return None
    return f"it was promised to run until {ending.last}, so it can be carried on after that"


def gone_silent(world: Kept, today: date) -> bool:
    quiet = silent_for(world, today)
    return quiet is None or quiet >= _promise(world).silence_days


def has_ended(world: Kept, today: date) -> bool:
    ending = world.standing.ending
    return ending is not None and today > _date(ending.last, "last")


def still_kept(world: Kept, today: date) -> str | None:
    """Why nobody may take this world over yet, as far as this copy knows, or ``None``."""
    if wrong := wrong_clock(world, today):
        return wrong
    if has_ended(world, today) or gone_silent(world, today):
        return None
    ending, seen = world.standing.ending, world.standing.last_sign
    assert seen is not None  # or they would have gone silent
    dates = [(_date(seen, "last_sign"), _promise(world).silence_days)]
    if ending is not None:
        dates.append((_date(ending.last, "last"), 1))
    days_left = min((day - today).days + more for day, more in dates)
    try:
        after = f"from {today + timedelta(days=days_left)}"
    except OverflowError:
        after = "after the year 9999"
    until = f" and it runs until {ending.last}" if ending else ""
    return (
        f"whoever keeps this world gave a sign of life on {seen}{until}. Unless they give another, "
        f"or change that, it can be carried on {after}"
    )


def copy_overdue(world: Kept, today: date) -> bool:
    """Whether the promise wants a player to have a fresher copy than any of them has. A server that
    is switched off hands out nothing, so this asks while it still runs."""
    days = _promise(world).fresh_copy_days
    if days is None:
        return False
    return all((today - day).days > days for _, day in _copies(world, today))


def _copies(world: Kept, today: date | None) -> list[tuple[str, date]]:
    """Who took a copy, and when. A day still to come was some wrong clock's, and if it counted,
    nobody else could have one until then."""
    taken = [(who, _date(day, "copies")) for who, day in world.standing.copies.items()]
    return [(w, day) for w, day in taken if today is None or (day - today).days <= 2]


def may_copy(world: Kept, player: str | None, today: date) -> bool:
    """Whether a player may take a whole copy today. ``None`` is whoever runs the world."""
    if player is None:
        return True
    promise = world.config.promise
    if promise is None:
        return False
    return (
        promise.copies == PLAYERS
        or player in promise.successors
        or world.standing.ending is not None
        or gone_silent(world, today)
        or copy_overdue(world, today)
    )


# --- in words -----------------------------------------------------------------------------------


def describe(cfg: KeptConfig, keeper: str | None = None) -> list[str]:
    """The promise, one sentence or two each, for players to read before they join. ``keeper`` is
    whoever has taken the world over, and is bound by it now."""
    p = cfg.promise
    if p is None:
        return []
    who, by = _and(p.successors), keeper or p.by
    out = [
        f"{by} promises at least {_days(p.notice_days)} of notice before this world closes. The "
        "date can be put off, but never moved closer than that.",
        f"If {by} gives no sign of life for {_days(p.silence_days)}, that counts as closing.",
    ]
    if p.copies == PLAYERS:
        out.append("Any player may take a whole copy of this world, at any time.")
    else:
        out.append(
            f"{who} may take a whole copy of this world at any time. Once an end is announced, or "
            f"{by} has gone silent, every player may."
        )
    if p.fresh_copy_days is not None and p.copies != PLAYERS:
        out.append(
            f"Whenever no player has a copy from the last {_days(p.fresh_copy_days)}, any of them "
            "may take one."
        )
    has = "its rules, its whole history and the engine it runs on"
    out.append(
        f"A copy holds {has}, and the game that was played on it, as far as the server has its "
        "files."
        if p.includes_game
        else f"A copy holds {has}. The game itself isn't part of the promise."
    )
    out.append(
        "The history has what everybody did, their private trades and votes included, under the id "
        "they play by. Choose an id that isn't your name."
    )
    if not p.successors:
        out.append("Once it has closed, anyone may carry this world on.")
    elif p.anyone_may_continue:
        out.append(f"Once it has closed, {who} will be asked first to carry it on, and anyone may.")
    else:
        out.append(f"Once it has closed, only {who} may carry it on.")
    if p.power_passes_to == PLAYERS:
        out.append("Whoever does, the players decide by vote what happens to it from then on.")
    elif any(s and (s.studio or s.campaign) for s in _steerings(cfg).values()):
        out.append(f"Whoever does takes the place of {by} in deciding what happens to it.")
    out.append(
        f"It may {'keep its name' if p.keeps_name else 'be carried on only under another name'}. "
        f"Terms: {p.licence}."
    )
    if cfg.players is not None:
        out.append("Your key opens your place in a copy too, wherever it runs.")
    out.append("No vote can change this promise, and it binds whoever carries the world on.")
    return out


def news(world: Kept, today: date | None = None) -> list[str]:
    """How the promise stands, in words."""
    s, out = world.standing, []
    for k in s.keepers:
        out.append(f"{k.who} took this world over on {k.since}: {k.why}")
    if s.ending:
        ended = today is not None and has_ended(world, today)
        out.append(f"{'It ended on' if ended else 'It ends on'} {s.ending.last}: {s.ending.why}")
    if taken := _copies(world, today):
        who, day = max(taken, key=lambda c: c[1])
        out.append(f"The newest copy that a player has is from {day} ({who}).")
    if s.last_sign:
        out.append(f"The last sign of life from whoever keeps it was on {s.last_sign}.")
        if today is not None and wrong_clock(world, today):
            out.append(
                f"But today is {today} here, so one of those dates is wrong. Until whoever keeps "
                "this world puts it right, their silence can't be counted."
            )
    return out


def _and(names: tuple[str, ...]) -> str:
    if len(names) < 2:
        return "".join(names)
    return f"{', '.join(names[:-1])} and {names[-1]}"


def _days(n: int) -> str:
    return f"{n} days"


# --- seals --------------------------------------------------------------------------------------
#
# A player can't see everybody's private actions, so they can't tell whether a copy that turns up
# later has the true history. A seal lets them: a short code for everything up to a day, which they
# can write down. It's made with a secret key, or somebody could test guesses about other people's
# trades against it. The key goes into every copy.


@dataclass(frozen=True)
class SealKey:
    """What a world's seals are made with. ``founding`` is the world's own file as it was when the
    first seal could be made. It's kept because a newer engine writes the same rules differently."""

    key: str  # 32 random bytes in hex
    founding: Mapping[str, Any]

    @classmethod
    def new(cls, world: Kept) -> SealKey:
        from questless.realm import RealmConfig, realm_dict

        rules = world.original
        founding = realm_dict(rules) if isinstance(rules, RealmConfig) else to_dict(rules)
        return cls(secrets.token_hex(32), json.loads(json.dumps(founding)))

    def fits(self, world: Kept) -> bool:
        """Whether it is for this world: the same rules, whatever engine wrote them."""
        from questless.realm import parse_realm

        try:
            rules = parse_realm if "realm" in self.founding else parse_scenario
            return rules(self.founding) == world.original
        except (ValueError, KeyError, TypeError, AttributeError, OverflowError, RecursionError):
            return False


def seal(world: Kept, day: int, key: SealKey) -> str:
    """The code for every rule the world began with, everybody's actions before ``day``, and how the
    day before ended. ``day`` must be over, or its actions could still grow."""
    return seals(world, [day], key)[0]


def seals(world: Kept, days: Iterable[int], key: SealKey) -> list[str]:
    """One for each of these days, writing the actions out only once."""
    from questless.realm import Realm

    days = list(days)
    for day in days:
        if not 0 <= day <= world.tick:
            raise ValueError(f"this world has reached day {world.tick}, not day {day}")

    def line(entry: Any) -> bytes:
        return json.dumps(entry, sort_keys=True, separators=(",", ":")).encode() + b"\n"

    written, ends = bytearray(), [0]  # the actions in order, and where each one ends
    ticks = [a["tick"] for a in world.actions]  # never going down
    for action in world.actions[: bisect_left(ticks, max(days, default=0))]:
        written += line(action)
        ends.append(len(written))
    out = []
    for day in days:
        digest = hashlib.sha256(line([day, key.founding]))
        digest.update(memoryview(written)[: ends[bisect_left(ticks, day)]])
        if not day:
            pass
        elif isinstance(world, Realm):
            # Left out, as they live that day later or never: towns of the wilds, which are made
            # when somebody gets near, and towns that slept. What was done there is in the actions.
            spans = [*world.slept, *((t, a.since, day) for t, a in world.asleep.items())]
            gone = world.config.wild | {t for t, since, to in spans if since < day <= to}
            kept = {t: town for t, town in world.towns.items() if t not in gone}
            totals = {t: _totals(town.world.stats[day - 1]) for t, town in kept.items()}
            digest.update(line(totals))
        else:
            digest.update(line(_totals(world.stats[day - 1])))
        code = hmac.new(bytes.fromhex(key.key), digest.digest(), "sha256").hexdigest()
        out.append(f"{day}:{code[:40]}")
    return out


def _totals(s: TickStats) -> dict[str, Any]:
    return {
        "prices": {str(g): round(p, 9) for g, p in s.prices.items()},
        "hungry": s.hungry_npcs,
        "idle": s.idle_npcs,
        "levy": s.upkeep,
        "wages": s.wages_paid,
        "coin_gini": round(s.coin_gini, 9),
    }


def seal_matches(world: Kept, given: str, key: SealKey) -> bool:
    found = re.fullmatch(r"\s*([0-9]{1,9}):([0-9a-fA-F]{40})\s*", given)
    if not found:
        raise ConfigError(
            f"{given!r} isn't a seal. One looks like 120:9f2c... with 40 characters after the day"
        )
    return (
        key.fits(world) and seal(world, int(found[1]), key) == f"{int(found[1])}:{found[2].lower()}"
    )


def public(world: Kept, today: date) -> Mapping[str, Any]:
    """Everything about the promise that everybody may read."""
    promise = world.config.promise
    if promise is None:
        return {"promise": None, "text": [NO_PROMISE]}
    keeper = world.standing.keepers[-1].who if world.standing.keepers else None
    return {
        "promise": promise_dict(promise),
        "id": promise_id(promise),
        "text": describe(world.original, keeper),
        "news": news(world, today),
        **standing_dict(world.standing),
        "silent_days": silent_for(world, today),
        "gone_silent": gone_silent(world, today),
        "ended": has_ended(world, today),
        "copies": dict(world.standing.copies),
        "copy_overdue": copy_overdue(world, today),
        "may_be_carried_on": still_kept(world, today) is None,
    }

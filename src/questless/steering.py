# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""Who steers a world: a studio, a game master with dice, its players by vote, anyone, or chance.

The story desk (``questless.story``) says what may be done to a world and how much of it.
``[steering]`` says who decides. Each table in it opens one way in, and a world can open several:

    [steering.studio]      the people named may start any pressure
    [steering.campaign]    a game master may too, and can let a d20 check settle how hard it hits
    [steering.vote]        players propose and vote, by simple or qualified (double) majority
    [steering.anyone]      anybody may, then waits their turn
    [steering.chance]      nobody decides: the world rolls its own dice every day

Each can have a ``first_day`` and a ``last_day``, so a studio can hand its world over to the players
on a date everyone knew from the start.

However it was decided, the result is one ``press`` in the action log, paid from the same public
budget. Whether a press was allowed, and what the dice said, depends only on the published rules,
the seed, the day and the votes, never on the state of the economy. That is what lets a run be
replayed with one pressure taken out and the rest left as they were.

The engine doesn't know who anybody is. The game says who is calling, and has to make sure that one
person can't vote under two names.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
from fractions import Fraction
from typing import TYPE_CHECKING, Any

from questless.config import (
    ConfigError,
    _fraction,
    _int,
    _keys,
    _name,
    _nonneg_int,
    _one_of,
    _pos_int,
)
from questless.sim import shocks
from questless.sim.rng import once

if TYPE_CHECKING:
    from questless.sim.world import World
    from questless.story import Pressure, StoryConfig

CHANCE = "chance"  # who started a pressure when nobody did; no person may use the name
LONGEST_NAME = 60  # characters
WEAKEST_ROLL = 0.25  # the least strength chance gives a pressure

# How a check can turn out, best first, with the share of the pressure's strength that is left.
PASS_OR_FAIL = "pass_or_fail"
FOUR_DEGREES = "four_degrees"
OUTCOMES: dict[str, dict[str, float]] = {
    PASS_OR_FAIL: {"success": 0.5, "failure": 1.0},
    FOUR_DEGREES: {
        "critical_success": 0.25,
        "success": 0.5,
        "failure": 0.75,
        "critical_failure": 1.0,
    },
}


@dataclass(frozen=True)
class Window:
    first_day: int = 0
    last_day: int | None = None  # the last day it applies; None is for good

    def open(self, day: int) -> bool:
        return self.first_day <= day and (self.last_day is None or day <= self.last_day)


@dataclass(frozen=True)
class Studio:
    who: tuple[str, ...]
    window: Window = Window()


@dataclass(frozen=True)
class Campaign:
    game_masters: tuple[str, ...]
    dice: str  # PASS_OR_FAIL or FOUR_DEGREES
    outcomes: Mapping[str, float]  # best first
    window: Window = Window()


@dataclass(frozen=True)
class Vote:
    voting_days: int
    majority: float  # of the votes cast; with members, of all the members
    quorum: int = 1  # votes needed for a result, when everyone votes for themselves
    members: Mapping[str, int] = field(default_factory=dict)  # name -> people it speaks for
    majority_of_people: float = 0.65  # with members: the share of people the yes side speaks for
    block_at_least: int = 1  # with members: fewer than this can't block on numbers of people alone
    window: Window = Window()


@dataclass(frozen=True)
class Anyone:
    wait_days: int  # from one person's pressure to their next
    window: Window = Window()


@dataclass(frozen=True)
class Chance:
    a_day: float  # how likely a pressure is each day
    window: Window = Window()


@dataclass(frozen=True)
class SteeringConfig:
    studio: Studio | None = None
    campaign: Campaign | None = None
    vote: Vote | None = None
    anyone: Anyone | None = None
    chance: Chance | None = None


@dataclass
class Proposal:
    id: str
    tick: int
    closes: int  # the day it is counted; votes are taken until the day before
    by: str
    pressure: str
    days: int
    strength: float
    why: str
    ballots: dict[str, bool] = field(default_factory=dict)  # voter -> yes


@dataclass(frozen=True)
class Roll:
    """A check: a twenty-sided die plus a modifier, against a difficulty."""

    attempt: str  # what somebody tried to do about it
    die: int
    modifier: int
    difficulty: int
    outcome: str


@dataclass(frozen=True)
class Grant:
    """Permission for one press: how it was decided and how hard it may hit."""

    how: str
    source: str  # the shock's source, which decides the words in a quest's evidence
    by: str
    strength: float
    proposal: str | None = None
    roll: Roll | None = None


# --- reading ------------------------------------------------------------------------------------


def parse_steering(table: Any, story: StoryConfig | None) -> SteeringConfig:
    ways: dict[str, Any] = {
        "studio": _studio,
        "campaign": _campaign,
        "vote": _vote,
        "anyone": _anyone,
        "chance": _chance,
    }
    _keys(table, "steering", required=set(), optional=set(ways))
    if story is None:
        raise ConfigError("steering: this world has no [story] table, so there is nothing to steer")
    if not table:
        raise ConfigError(f"steering: say who steers, with at least one of: {', '.join(ways)}")
    return SteeringConfig(
        **{way: read(table[way], f"steering.{way}") for way, read in ways.items() if way in table}
    )


_WINDOW = {"first_day", "last_day"}


def _window(table: Mapping[str, Any], where: str) -> Window:
    first = _nonneg_int(table.get("first_day", 0), f"{where}.first_day")
    last = table.get("last_day")
    if last is not None and _nonneg_int(last, f"{where}.last_day") < first:
        raise ConfigError(f"{where}.last_day: before first_day")
    return Window(first, last)


def _studio(table: Any, where: str) -> Studio:
    _keys(table, where, required={"who"}, optional=_WINDOW)
    return Studio(_people(table["who"], f"{where}.who"), _window(table, where))


def _campaign(table: Any, where: str) -> Campaign:
    _keys(table, where, required={"game_masters", "dice"}, optional={"outcomes", *_WINDOW})
    dice = _one_of(table["dice"], tuple(OUTCOMES), f"{where}.dice")
    given = table.get("outcomes", {})
    _keys(given, f"{where}.outcomes", required=set(), optional=set(OUTCOMES[dice]))
    outcomes: dict[str, float] = {}
    for name, usual in OUTCOMES[dice].items():
        left = _fraction(given.get(name, usual), f"{where}.outcomes.{name}")
        if left == 0:
            raise ConfigError(f"{where}.outcomes.{name}: must be above 0")
        if outcomes and left < max(outcomes.values()):
            raise ConfigError(f"{where}.outcomes.{name}: a worse result can't leave less")
        outcomes[name] = left
    people = _people(table["game_masters"], f"{where}.game_masters")
    return Campaign(people, dice, outcomes, _window(table, where))


def _vote(table: Any, where: str) -> Vote:
    _keys(
        table,
        where,
        required={"voting_days"},
        optional={
            "majority",
            "quorum",
            "members",
            "majority_of_people",
            "block_at_least",
            *_WINDOW,
        },
    )
    members: dict[str, int] = {}
    if "members" in table:
        raw = table["members"]
        if not isinstance(raw, Mapping) or len(raw) < 2:
            raise ConfigError(f"{where}.members: expected a table with at least two members")
        members = {
            _name(m, f"{where}.members"): _pos_int(n, f"{where}.members.{m}")
            for m, n in raw.items()
        }
        if CHANCE in members:
            raise ConfigError(f"{where}.members: {CHANCE!r} is reserved for the dice")
        if "quorum" in table:
            raise ConfigError(f"{where}.quorum: with members, not voting already counts as a no")
    elif extra := {"majority_of_people", "block_at_least"} & table.keys():
        raise ConfigError(f"{where}: {sorted(extra)} only mean something with members")
    block = _pos_int(table.get("block_at_least", 1), f"{where}.block_at_least")
    if members and block > len(members):
        raise ConfigError(f"{where}.block_at_least: there are only {len(members)} members")
    return Vote(
        voting_days=_pos_int(table["voting_days"], f"{where}.voting_days"),
        majority=_majority(table.get("majority", 0.55), f"{where}.majority"),
        quorum=_pos_int(table.get("quorum", 1), f"{where}.quorum"),
        members=members,
        majority_of_people=_majority(
            table.get("majority_of_people", 0.65), f"{where}.majority_of_people"
        ),
        block_at_least=block,
        window=_window(table, where),
    )


def _anyone(table: Any, where: str) -> Anyone:
    _keys(table, where, required={"wait_days"}, optional=_WINDOW)
    return Anyone(_pos_int(table["wait_days"], f"{where}.wait_days"), _window(table, where))


def _chance(table: Any, where: str) -> Chance:
    _keys(table, where, required={"a_day"}, optional=_WINDOW)
    a_day = _fraction(table["a_day"], f"{where}.a_day")
    if a_day == 0:
        raise ConfigError(f"{where}.a_day: 0 would never happen")
    return Chance(a_day, _window(table, where))


def _majority(value: Any, where: str) -> float:
    share = _fraction(value, where)
    if share <= 0.5:
        raise ConfigError(f"{where}: a majority is more than 0.5")
    return share


def _people(value: Any, where: str) -> tuple[str, ...]:
    if not isinstance(value, list) or not value:
        raise ConfigError(f"{where}: expected a list with at least one name")
    names = tuple(_person(v, where) for v in value)
    if len(set(names)) < len(names):
        raise ConfigError(f"{where}: the same name twice")
    return names


def _person(value: Any, where: str) -> str:
    from questless.story import _text

    name = _text(value, where, LONGEST_NAME)
    if name == CHANCE:
        raise ConfigError(f"{where}: {CHANCE!r} is reserved for the dice")
    return name


def steering_dict(steering: SteeringConfig) -> dict[str, Any]:
    """The TOML-shaped table for ``steering``, for saves."""
    out: dict[str, Any] = {}
    for way, rules in vars(steering).items():
        if rules is None:
            continue
        table = asdict(rules)
        window = table.pop("window")
        if way == "vote":
            # The loader refuses settings that mean nothing for this kind of vote.
            unused = ("quorum",) if table["members"] else ("majority_of_people", "block_at_least")
            for key in (*unused, *(() if table["members"] else ("members",))):
                del table[key]
        table = {k: list(v) if isinstance(v, tuple) else v for k, v in table.items()}
        table["first_day"] = window["first_day"]
        if window["last_day"] is not None:
            table["last_day"] = window["last_day"]
        out[way] = table
    return out


# --- deciding -----------------------------------------------------------------------------------


def authorise(
    world: World,
    pressure: str,
    days: int,
    strength: float,
    why: str,
    *,
    by: str | None = None,
    proposal: str | None = None,
    check: Mapping[str, Any] | None = None,
) -> Grant:
    """Whether this press may happen today. Raises ``ConfigError`` if not. The caller has checked
    ``pressure``, ``days``, ``strength`` and ``why`` against the story desk's own rules."""
    steering = world.config.steering
    if steering is None:
        if not by is proposal is check is None:
            raise ConfigError("this world doesn't say who steers it (it has no [steering] table)")
        return Grant("storyteller", shocks.STORYTELLER, "storyteller", strength)
    wanted = (pressure, days, strength, why)
    if proposal is not None:
        if by is not None or check is not None:
            raise ConfigError("a vote's result is started by the vote, with nothing added")
        p = _proposal(world, proposal)
        if world.tick != p.closes or not passed(world, p):
            raise ConfigError(f"{p.id} has no result to carry out today")
        if wanted != (p.pressure, p.days, p.strength, p.why):
            raise ConfigError(f"that isn't what {p.id} asked for")
        return Grant("vote", shocks.VOTE, p.by, strength, proposal=p.id)
    if by == CHANCE:
        if check is not None or wanted != dice(world):
            raise ConfigError("the dice didn't say that today")
        return Grant("chance", shocks.CHANCE, CHANCE, strength)
    if by is None:
        raise ConfigError(f"say who this is from (by). {_who_now(world)}")
    by = _person(by, "by")
    day = world.tick
    campaign = steering.campaign
    if campaign and by in campaign.game_masters and campaign.window.open(day):
        if check is None:
            return Grant("campaign", shocks.STORYTELLER, by, strength)
        roll = _roll(world, campaign, pressure, check)
        rules = world.config.story
        assert rules is not None  # parse_steering requires it
        left = share_left(campaign, rules.pressures[pressure], roll.outcome)
        return Grant("campaign", shocks.STORYTELLER, by, round(strength * left, 6), roll=roll)
    if check is not None:
        raise ConfigError("only a campaign's game master can call for a check")
    if steering.studio and by in steering.studio.who and steering.studio.window.open(day):
        return Grant("studio", shocks.STORYTELLER, by, strength)
    if steering.anyone and steering.anyone.window.open(day):
        last = max((p.tick for p in world.pressures if p.how == "anyone" and p.by == by), default=0)
        used = any(p.how == "anyone" and p.by == by for p in world.pressures)
        if used and day < last + steering.anyone.wait_days:
            raise ConfigError(
                f"{by} can start the next one on day {last + steering.anyone.wait_days}"
            )
        return Grant("anyone", shocks.ANYONE, by, strength)
    raise ConfigError(f"{by} can't start a pressure today. {_who_now(world)}")


def _who_now(world: World) -> str:
    now = [way for way, rules in _ways(world) if rules.window.open(world.tick)]
    return f"Deciding today: {', '.join(now) or 'nobody'}"


def _ways(world: World) -> list[tuple[str, Any]]:
    steering = world.config.steering
    return [(w, r) for w, r in vars(steering).items() if r is not None] if steering else []


# --- dice ---------------------------------------------------------------------------------------
#
# Every roll has its own generator, made from the seed, the day and what it is for. So a roll can't
# be tried again by loading a save, and taking one pressure out of a run doesn't change the others.


def _roll(world: World, rules: Campaign, pressure: str, check: Any) -> Roll:
    from questless.story import LONGEST_REASON, _text

    _keys(check, "check", required={"attempt", "difficulty"}, optional={"modifier"})
    attempt = _text(check["attempt"], "check.attempt", LONGEST_REASON)
    difficulty = _pos_int(check["difficulty"], "check.difficulty")
    modifier = _int(check.get("modifier", 0), "check.modifier")
    if difficulty > 100 or abs(modifier) > 100:
        raise ConfigError("check: difficulty and modifier can be at most 100")
    die = once(world.config.seed, f"check:{world.tick}:{pressure}").randint(1, 20)
    return Roll(attempt, die, modifier, difficulty, outcome(rules.dice, die, modifier, difficulty))


def outcome(kind: str, die: int, modifier: int, difficulty: int) -> str:
    """``pass_or_fail``: reach the difficulty and it works. ``four_degrees``: ten or more either
    side of it is critical, and a natural 20 or 1 moves the result one step up or down."""
    margin = die + modifier - difficulty
    if kind == PASS_OR_FAIL:
        return "success" if margin >= 0 else "failure"
    step = 0 if margin >= 10 else 1 if margin >= 0 else 2 if margin > -10 else 3
    step += {20: -1, 1: 1}.get(die, 0)
    return tuple(OUTCOMES[FOUR_DEGREES])[min(max(step, 0), 3)]


def share_left(rules: Campaign, pressure: Pressure, result: str) -> float:
    """How much of the pressure's strength is left. A good roll softens trouble; for a gift the
    order is turned round, so a good roll brings more of it."""
    if pressure.factor < 1 or pressure.good is not None:  # a rumour is trouble, whatever its factor
        return rules.outcomes[result]
    names = list(rules.outcomes)
    return rules.outcomes[names[-1 - names.index(result)]]


def dice(world: World) -> tuple[str, int, float, str] | None:
    """What chance brings today: pressure, days, strength and why. ``None`` on a quiet day. The
    budget isn't asked, so what comes up may turn out to be too dear to start."""
    steering, story = world.config.steering, world.config.story
    if steering is None or story is None or steering.chance is None:
        return None
    if not steering.chance.window.open(world.tick):
        return None
    rng = once(world.config.seed, f"chance:{world.tick}")
    if rng.random() >= steering.chance.a_day:
        return None
    pressure = rng.choice(sorted(story.pressures))
    days = rng.randint(*story.pressures[pressure].days)
    strength = round(rng.uniform(WEAKEST_ROLL, 1.0), 2)
    return pressure, days, strength, "Nobody chose this. The dice did."


# --- votes --------------------------------------------------------------------------------------


def propose(
    world: World, by: str, pressure: str, days: int, why: str, strength: float = 1.0
) -> Proposal:
    """Put a pressure to the vote. Raises ``ConfigError`` if it can't be, changing nothing."""
    from questless.story import check_request, cost

    rules = _voting(world)
    if not rules.window.open(world.tick):
        raise ConfigError(f"nothing can be put to a vote today. {_who_now(world)}")
    by = _voter(rules, by, "by")
    p, days, strength, why = check_request(world, pressure, days, strength, why)
    if any(q.by == by and world.tick < q.closes for q in world.proposals):
        raise ConfigError(f"{by} already has a proposal open")
    story = world.config.story
    assert story is not None
    if (points := cost(world, p, days, strength)) > story.most_saved:
        raise ConfigError(
            f"that costs {points:g} points and this world never has more than {story.most_saved:g}"
        )
    made = Proposal(
        id=f"P-{len(world.proposals) + 1:04d}",
        tick=world.tick,
        closes=world.tick + rules.voting_days,
        by=by,
        pressure=pressure,
        days=days,
        strength=strength,
        why=why,
    )
    world.proposals.append(made)
    return made


def vote(world: World, by: str, proposal: str, yes: bool) -> Proposal:
    """Vote, or change a vote, while a proposal is open."""
    rules = _voting(world)
    by = _voter(rules, by, "by")
    p = _proposal(world, proposal)
    if not isinstance(yes, bool):
        raise ConfigError("yes: expected true or false")
    if world.tick >= p.closes:
        raise ConfigError(f"voting on {p.id} is over")
    p.ballots[by] = yes
    return p


def passed(world: World, p: Proposal) -> bool:
    """Whether the votes so far carry it. With members it takes both majorities, as in the EU
    Council: enough members, speaking for enough people. Not voting counts as a no there."""
    rules = _voting(world)
    yes = [v for v, said in p.ballots.items() if said]
    if not rules.members:
        return len(p.ballots) >= rules.quorum and _reaches(len(yes), rules.majority, len(p.ballots))
    against = len(rules.members) - len(yes)
    people = sum(rules.members[m] for m in yes)
    return _reaches(len(yes), rules.majority, len(rules.members)) and (
        _reaches(people, rules.majority_of_people, sum(rules.members.values()))
        or against < rules.block_at_least
    )


def _reaches(part: int, share: float, whole: int) -> bool:
    # Exactly the share as written: 0.55 as a float is a little more than 55%.
    return whole > 0 and part >= Fraction(str(share)) * whole


def _voting(world: World) -> Vote:
    steering = world.config.steering
    if steering is None or steering.vote is None:
        raise ConfigError("this world isn't steered by votes (it has no [steering.vote] table)")
    return steering.vote


def _voter(rules: Vote, by: Any, where: str) -> str:
    by = _person(by, where)
    if rules.members and by not in rules.members:
        raise ConfigError(f"{by!r} is not one of: {', '.join(rules.members)}")
    return by


def _proposal(world: World, proposal: Any) -> Proposal:
    for p in world.proposals:
        if p.id == proposal:
            return p
    raise ConfigError(f"no proposal {proposal!r}")


# --- the world's own turn -----------------------------------------------------------------------


def due(world: World) -> list[dict[str, Any]]:
    """The presses today's counted votes and dice call for, as arguments for ``press``. Trying one
    again is harmless: it is refused once it has happened."""
    if world.config.steering is None or not world.steers_itself:
        return []
    out: list[dict[str, Any]] = []
    done = {p.proposal for p in world.pressures}
    for p in world.proposals:
        if p.closes == world.tick and p.id not in done and passed(world, p):
            out.append(_args(p.pressure, p.days, p.strength, p.why) | {"proposal": p.id})
    if rolled := dice(world):
        out.append(_args(*rolled) | {"by": CHANCE})
    return out


def _args(pressure: str, days: int, strength: float, why: str) -> dict[str, Any]:
    return {"pressure": pressure, "days": days, "strength": strength, "why": why}


def take_turn(world: World) -> None:
    """Start what votes and dice call for today, as far as the budget and limits allow. Each goes
    into the action log like any other press, so a replay finds it done already."""
    from questless.player import ActionError, apply_action

    for args in due(world):
        try:
            apply_action(world, "press", **args)
        except ActionError:
            continue  # carried or rolled, but the world can't afford it or has enough going on


# --- what everyone may read ---------------------------------------------------------------------


def describe(world: World) -> list[str]:
    """Who steers this world, one sentence each."""
    steering = world.config.steering
    if steering is None:
        return ["Whoever runs this world."] if world.config.story else []
    says: dict[str, Any] = {
        "studio": _say_studio,
        "campaign": _say_campaign,
        "vote": _say_vote,
        "anyone": lambda r: (
            f"Anyone may start a pressure, then waits {_days(r.wait_days)} for their next."
        ),
        "chance": lambda r: f"Chance: a {_percent(r.a_day)} chance of a pressure each day.",
    }
    return [says[way](rules) + _when(rules.window) for way, rules in _ways(world)]


def _say_studio(r: Studio) -> str:
    return f"The studio decides: {', '.join(r.who)}."


def _say_campaign(r: Campaign) -> str:
    kind = "pass or fail" if r.dice == PASS_OR_FAIL else "four degrees of success"
    return f"A campaign led by {', '.join(r.game_masters)}, with d20 checks ({kind})."


def _say_vote(r: Vote) -> str:
    if not r.members:
        text = (
            f"Players vote for {_days(r.voting_days)}. It takes {_percent(r.majority)} of the votes"
        )
        return text + (f", and at least {r.quorum} of them." if r.quorum > 1 else ".")
    text = (
        f"{len(r.members)} members vote for {_days(r.voting_days)}. "
        f"It takes {_percent(r.majority)} of them, "
        f"speaking for {_percent(r.majority_of_people)} of the people"
    )
    if r.block_at_least > 1:
        text += f", unless fewer than {r.block_at_least} hold out"
    return text + "."


def _when(window: Window) -> str:
    if window.last_day is not None:
        return f" Day {window.first_day} to {window.last_day}."
    return f" From day {window.first_day}." if window.first_day else ""


def _percent(share: float) -> str:
    return f"{share * 100:.12g}%"  # unrounded: 50.1% must not read as 50%


def _days(n: int) -> str:
    return "1 day" if n == 1 else f"{n} days"


def proposals(world: World) -> list[dict[str, Any]]:
    """Every proposal with its count. When people vote for themselves only the totals are given;
    members vote in the open, because they speak for others."""
    out = []
    for p in world.proposals:
        yes = sum(p.ballots.values())
        shown = {
            "id": p.id,
            "by": p.by,
            "pressure": p.pressure,
            "days": p.days,
            "strength": p.strength,
            "why": p.why,
            "proposed": p.tick,
            "closes": p.closes,
            "yes": yes,
            "no": len(p.ballots) - yes,
            "status": _status(world, p),
        }
        if _voting(world).members:
            shown["votes"] = dict(p.ballots)
        out.append(shown)
    return out


def _status(world: World, p: Proposal) -> str:
    if world.tick < p.closes:
        return "open"
    if any(used.proposal == p.id for used in world.pressures):
        return "started"
    if not passed(world, p):
        return "rejected"
    # It starts as its closing day runs. After that the budget or the limits must have stopped it.
    return "passed" if world.tick == p.closes else "passed_not_started"

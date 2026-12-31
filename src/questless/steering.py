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

``[steering.vote.rules]`` goes further: it lists the taxes and laws players may change by vote, and
how far. A rule that isn't on the list can't be voted on.

Each can have a ``first_day`` and a ``last_day``, so a studio can hand its world over to the players
on a date everyone knew from the start.

However it was decided, the result is one ``press`` in the action log, paid from the same public
budget. Whether a press was allowed, and what the dice said, depends only on the published rules,
the seed, the day and the votes, not on how the economy is doing. That is what lets a run be
replayed with one pressure taken out and the rest left as they were. (One exception: a rumour is
refused when nobody would want more of the good because of it.)

The engine doesn't know who anybody is. The game says who is calling, and has to make sure that one
person can't vote under two names.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field, replace
from fractions import Fraction
from typing import TYPE_CHECKING, Any

from questless.aims import Aim, aim_dict, in_words, parse_aim
from questless.config import (
    ConfigError,
    _fraction,
    _int,
    _keys,
    _name,
    _nonneg_int,
    _one_of,
    _pos_int,
    parse_town,
    town_dict,
)
from questless.sim import shocks
from questless.sim.rng import once

if TYPE_CHECKING:
    from questless.config import ScenarioConfig
    from questless.sim.world import World
    from questless.story import Pressure, StoryConfig

CHANCE = "chance"  # who started a pressure when nobody did; no person may use the name
LONGEST_NAME = 60  # characters
LONGEST_LAW = 3650  # days a law that ends may run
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

# The rules a world may put in its players' hands, with their names and what they count. Settings
# that keep the world sound (how skill grows, what makes a bank safe) are left out on purpose.
RULES: dict[str, tuple[str, str]] = {
    "town.market_tax": ("Tax on sales", "share"),
    "town.upkeep_rate": ("Daily levy", "share"),
    "town.upkeep_exempt": ("Coin free of the daily levy", "coin"),
    "town.guard_wage": ("Daily wage for {guards}", "coin"),
    "chartering.players_may_found": ("Players may start institutions and guilds", "yes or no"),
    "chartering.players_may_work": ("Players may take posts", "yes or no"),
    "chartering.max_per_player": ("Institutions and guilds one player may run", "number"),
    "chartering.min_treasury": ("Least coin to start an institution or guild", "coin"),
    "chartering.min_wage": ("Least daily wage at a new institution", "coin"),
    "chartering.max_loan_fee": ("Highest loan fee at a new bank", "share"),
    "chartering.max_dues": ("Highest dues at a player's guild", "share"),
    "chartering.max_court_fee": ("Highest fee at a new court", "coin"),
    "chartering.min_protected": ("Least coin a new court leaves a borrower", "coin"),
    "chartering.untaxed": ("Coin of an institution or player's guild free of the levy", "coin"),
}

# Rights no vote can remove. Every world whose rules can be voted on starts with all of them, and
# its creator can leave some out (``rights``). ``_right_limits`` says what each one holds back.
RIGHTS = {
    "keep_property": "Keep your property: no vote can push the daily levy past {levy}, counting "
    "any top-up while the town is short, or the tax on sales past {tax}.",
    "enough_to_live": "Keep enough to live on: no vote can lower the coin that is free of the "
    "daily levy, or that a new court must leave a borrower, below where it started.",
    "fair_pay": "Fair pay: no vote can cut the daily wage for {guards}, or the least wage at new "
    "institutions, below half of what it was at the start.",
    "take_part": "Take part: where players could start institutions and guilds or take posts from "
    "the start, no vote can stop them. Nor can one ask for more coin to start one than a new "
    "player begins with, or set wages there above what {guards} began with, unless the "
    "world began with more.",
}
MOST_LEVY, MOST_TAX = 0.05, 0.25  # a day, and of each sale; unless the world starts higher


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
    pressures: bool = True  # whether pressures can be put to the vote, or only rules
    rules: Mapping[str, tuple[Any, Any]] = field(default_factory=dict)  # rule -> lowest, highest
    rights: tuple[str, ...] = ()  # which of RIGHTS hold; only means something with rules
    # If set, a change must say what it aims at, and ends by itself within this many days.
    laws_end_within: int | None = None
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


@dataclass(kw_only=True)
class Proposal:
    id: str
    tick: int
    closes: int  # the day it is counted; votes are taken until the day before
    by: str
    why: str
    ballots: dict[str, bool] = field(default_factory=dict)  # voter -> yes


@dataclass(kw_only=True)
class PressureProposal(Proposal):
    pressure: str
    days: int
    strength: float


@dataclass(kw_only=True)
class RuleProposal(Proposal):
    rule: str
    value: Any  # what it would become
    aim: Aim | None = None  # what it should achieve...
    days: int | None = None  # ...and for how long it holds. Both or neither.


@dataclass(frozen=True)
class RuleChange:
    """A rule the players changed. It holds from when day ``tick`` runs, for good or until day
    ``until`` runs. A later change to the same rule replaces it."""

    tick: int
    rule: str
    before: Any
    after: Any
    proposal: str
    until: int | None = None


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
    if not table:
        raise ConfigError(f"steering: say who steers, with at least one of: {', '.join(ways)}")
    steering = SteeringConfig(
        **{way: read(table[way], f"steering.{way}") for way, read in ways.items() if way in table}
    )
    if story is None:  # then the only thing left to decide is the rules
        if set(table) != {"vote"} or not (steering.vote and steering.vote.rules):
            raise ConfigError(
                "steering: this world has no [story] table, so there is nothing to steer except "
                "rules, by vote ([steering.vote.rules])"
            )
        if table["vote"].get("pressures"):
            raise ConfigError("steering.vote.pressures: this world has no [story] table")
        return SteeringConfig(vote=replace(steering.vote, pressures=False))
    return steering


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
            "pressures",
            "rules",
            "rights",
            "laws_end_within",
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
    pressures = table.get("pressures", True)
    if not isinstance(pressures, bool):
        raise ConfigError(f"{where}.pressures: expected true or false")
    rules = _rules(table.get("rules", {}), f"{where}.rules")
    if not pressures and not rules:
        raise ConfigError(
            f"{where}: with pressures = false and no rules, there is nothing to vote on"
        )
    if "rights" in table and not rules:
        raise ConfigError(f"{where}.rights: only mean something with {where}.rules")
    ends = table.get("laws_end_within")
    if ends is not None and not rules:
        raise ConfigError(f"{where}.laws_end_within: only means something with {where}.rules")
    if ends is not None and _pos_int(ends, f"{where}.laws_end_within") > LONGEST_LAW:
        raise ConfigError(f"{where}.laws_end_within: at most {LONGEST_LAW}")
    return Vote(
        voting_days=_pos_int(table["voting_days"], f"{where}.voting_days"),
        majority=_majority(table.get("majority", 0.55), f"{where}.majority"),
        quorum=_pos_int(table.get("quorum", 1), f"{where}.quorum"),
        members=members,
        majority_of_people=_majority(
            table.get("majority_of_people", 0.65), f"{where}.majority_of_people"
        ),
        block_at_least=block,
        pressures=pressures,
        rules=rules,
        rights=_rights(table.get("rights", list(RIGHTS)), f"{where}.rights") if rules else (),
        laws_end_within=ends,
        window=_window(table, where),
    )


def _rules(table: Any, where: str) -> dict[str, tuple[Any, Any]]:
    if not isinstance(table, Mapping):
        raise ConfigError(f"{where}: expected a table")
    out = {}
    for rule, limits in table.items():
        if rule not in RULES:
            raise ConfigError(f"{where}: {rule!r} is not one of: {', '.join(RULES)}")
        if not isinstance(limits, list | tuple) or len(limits) != 2:
            raise ConfigError(f"{where}.{rule!r}: expected [lowest, highest]")
        out[rule] = (limits[0], limits[1])
    return out


def _rights(value: Any, where: str) -> tuple[str, ...]:
    if not isinstance(value, list | tuple):
        raise ConfigError(f"{where}: expected a list of rights")
    for right in value:
        if not isinstance(right, str) or right not in RIGHTS:
            raise ConfigError(f"{where}: {right!r} is not one of: {', '.join(RIGHTS)}")
    return tuple(right for right in RIGHTS if right in value)


def _right_limits(cfg: ScenarioConfig) -> dict[str, dict[str, tuple[Any, Any]]]:
    """For each right, how low and how high a vote may take the rules it covers. ``cfg`` is the
    world as it began. A right never forbids what the world started with."""
    town, law = cfg.town, cfg.law
    most_coin = max(cfg.player_wallet, law.min_treasury)
    return {
        "keep_property": {
            "town.upkeep_rate": (0.0, round(_most_levy(cfg) - _top_up(cfg), 9)),
            "town.market_tax": (0.0, max(MOST_TAX, town.market_tax)),
        },
        "enough_to_live": {
            "town.upkeep_exempt": (town.upkeep_exempt, math.inf),
            "chartering.min_protected": (law.min_protected, math.inf),
        },
        "fair_pay": {
            "town.guard_wage": (math.ceil(town.guard_wage / 2), math.inf),
            "chartering.min_wage": (math.ceil(law.min_wage / 2), math.inf),
        },
        "take_part": {
            "chartering.players_may_found": (law.players_may_found, True),
            "chartering.players_may_work": (law.players_may_work, True),
            "chartering.max_per_player": (min(1, law.max_per_player), math.inf),
            # Or a vote could ask so much that nobody could start one at all.
            "chartering.min_treasury": (0, most_coin),
            "chartering.min_wage": (0, max(town.guard_wage, law.min_wage)),
            "chartering.min_protected": (0, max(cfg.player_wallet, law.min_protected)),
        },
    }


def _top_up(cfg: ScenarioConfig) -> float:
    """What the town adds to the levy while its reserve is low. Votes on wages can keep it low."""
    return cfg.town.reserve_rate if cfg.town.reserve_days else 0.0


def _most_levy(cfg: ScenarioConfig) -> float:
    return max(MOST_LEVY, round(cfg.town.upkeep_rate + _top_up(cfg), 9))


def check_rules(cfg: ScenarioConfig) -> None:
    """Every rule players may change must work at both of its limits, start between them, and stay
    within the rights the world protects. Votes keep to the limits, so they keep to the rights."""
    if cfg.steering is None or cfg.steering.vote is None:
        return
    for rule, limits in cfg.steering.vote.rules.items():
        where = f"steering.vote.rules.{rule!r}"
        low, high = (_with_rule(cfg, rule, v, where)[1] for v in limits)
        if not low < high:
            raise ConfigError(f"{where}: the lowest must be below the highest")
        if not low <= (now := rule_now(cfg, rule)) <= high:
            raise ConfigError(f"{where}: it starts at {now}, outside its own limits")
        for right in cfg.steering.vote.rights:
            least, most = _right_limits(cfg)[right].get(rule, (low, high))
            if low < least or high > most:
                bound = f"below {least}" if low < least else f"above {most}"
                raise ConfigError(
                    f"{where}: the right {right!r} lets no vote take it {bound}. Change the "
                    "limits, or leave that right out of the list in steering.vote.rights"
                )


def rule_now(cfg: ScenarioConfig, rule: str) -> Any:
    section, key = rule.split(".")
    return getattr(cfg.town if section == "town" else cfg.law, key)


def _with_rule(
    cfg: ScenarioConfig, rule: str, value: Any, where: str
) -> tuple[ScenarioConfig, Any]:
    """``cfg`` with one rule changed, and the value as the engine keeps it. The loader's own checks
    on that value apply. Institutions already open aren't held to a new law, so the result may not
    load as a file: a world is always rebuilt from its original rules."""
    from questless.charter import parse_chartering

    section, key = rule.split(".")
    try:
        if section == "town":
            cfg = replace(cfg, town=parse_town(town_dict(cfg.town) | {key: value}))
        else:
            cfg = replace(cfg, chartering=parse_chartering(asdict(cfg.law) | {key: value}))
    except ConfigError as exc:
        raise ConfigError(f"{where}: {exc}") from None
    return cfg, rule_now(cfg, rule)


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
            if rules.pressures:
                del table["pressures"]
            table["rules"] = {rule: list(limits) for rule, limits in rules.rules.items()}
            if not table["rules"]:
                del table["rules"], table["rights"]
            if rules.laws_end_within is None:
                del table["laws_end_within"]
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
        if not isinstance(p, PressureProposal) or wanted != (p.pressure, p.days, p.strength, p.why):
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
    now = [
        way
        for way, rules in _ways(world)
        if rules.window.open(world.tick) and (way != "vote" or rules.pressures)
    ]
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
    if not rules.pressures:
        raise ConfigError("in this world only rules can be put to a vote (propose_rule)")
    if not rules.window.open(world.tick):
        raise ConfigError(f"nothing can be put to a vote today. {_who_now(world)}")
    by = _voter(rules, by, "by")
    p, days, strength, why = check_request(world, pressure, days, strength, why)
    _one_at_a_time(world, by)
    story = world.config.story
    assert story is not None
    if (points := cost(world, p, days, strength)) > story.most_saved:
        raise ConfigError(
            f"that costs {points:g} points and this world never has more than {story.most_saved:g}"
        )
    made = PressureProposal(
        id=_next_id(world),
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


def propose_rule(
    world: World,
    by: str,
    rule: str,
    value: Any,
    why: str,
    aim: Mapping[str, Any] | None = None,
    days: int | None = None,
) -> RuleProposal:
    """Put a change to one of the world's rules to the vote, within the limits it publishes. With an
    ``aim`` and ``days`` it is a law that says what it's for and ends by itself (questless.laws).
    Proposing it again while it holds renews it."""
    from questless.story import LONGEST_REASON, _text

    rules = _voting(world)
    if not rules.rules:
        raise ConfigError("this world doesn't let its rules be changed by vote")
    if not rules.window.open(world.tick):
        raise ConfigError("nothing can be put to a vote today")
    by = _voter(rules, by, "by")
    if not isinstance(rule, str) or rule not in rules.rules:
        raise ConfigError(f"{rule!r} is not one of: {', '.join(rules.rules)}")
    _, value = _with_rule(world.config, rule, value, "value")
    low, high = rules.rules[rule]
    if not low <= value <= high:
        raise ConfigError(
            f"{rule_name(world, rule)}: this world allows {_said(rule, low)} to {_said(rule, high)}"
        )
    if (aim is None) != (days is None):
        raise ConfigError("a law that ends needs both an aim and days")
    goal = None if aim is None else parse_aim(world, aim)
    if days is not None and _pos_int(days, "days") > LONGEST_LAW:
        raise ConfigError(f"days: a law can run for at most {LONGEST_LAW} days")
    now, lasting = published_value(world, rule), lasting_value(world, rule)
    longest = rules.laws_end_within
    puts_back = days is None and value == lasting
    if longest is not None and not puts_back and (days is None or days > longest):
        raise ConfigError(
            f"here a law must have an aim and end within {_days(longest)}, unless it only puts "
            "back the lasting rule"
        )
    if value == now and not _temporary(world, rule):
        raise ConfigError(f"{rule_name(world, rule)}: it is {_said(rule, value)} already")
    why = _text(why, "why", LONGEST_REASON)
    _one_at_a_time(world, by)
    made = RuleProposal(
        id=_next_id(world),
        tick=world.tick,
        closes=world.tick + rules.voting_days,
        by=by,
        rule=rule,
        value=value,
        why=why,
        aim=goal,
        days=days,
    )
    world.proposals.append(made)
    return made


def _one_at_a_time(world: World, by: str) -> None:
    if any(q.by == by and world.tick < q.closes for q in world.proposals):
        raise ConfigError(f"{by} already has a proposal open")


def _next_id(world: World) -> str:
    return f"P-{len(world.proposals) + 1:04d}"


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


def change_rule(world: World, proposal: str) -> RuleChange:
    """Put a carried proposal into force. Only on the day it is counted, only once, and in the
    order they were proposed, so nobody can choose which of two votes stands."""
    p = _proposal(world, proposal)
    done = {c.proposal for c in world.rule_changes}
    waiting = [
        q
        for q in world.proposals
        if isinstance(q, RuleProposal)
        and q.closes == world.tick
        and q.id not in done
        and passed(world, q)
    ]
    if not isinstance(p, RuleProposal) or p not in waiting:
        raise ConfigError(f"{p.id} has no rule change to carry out today")
    if p is not waiting[0]:
        raise ConfigError(f"{waiting[0].id} was proposed first, so it goes first")
    until = None if p.days is None else world.tick + p.days
    before = published_value(world, p.rule)
    change = RuleChange(world.tick, p.rule, before, p.value, p.id, until)
    enact(world, change)
    return change


def enact(world: World, change: RuleChange) -> None:
    """Make a decided change. ``world.config`` holds the rules in force; ``world.original`` keeps
    the ones the world began with, which is what a save or a replay starts from."""
    world.rule_changes.append(change)
    _apply(world, change.rule, world.tick)


def lapse(world: World) -> None:
    """As a day runs, put back every rule whose law is up. Not an action: when a law ends was
    settled by the vote, so any replay does the same."""
    for rule in sorted({c.rule for c in world.rule_changes if c.until == world.tick}):
        _apply(world, rule, world.tick + 1)


def _apply(world: World, rule: str, day: int) -> None:
    value = _standing(world, rule, day, world.ignored_laws)
    world.config, _ = _with_rule(world.config, rule, value, rule)


def _standing(world: World, rule: str, day: int, ignored: frozenset[str] = frozenset()) -> Any:
    """What the votes make of a rule. The latest change decides; once its days are up, the rule goes
    back to the last change that was for good, or to how the world began. ``day`` is today until
    the day has run, and then the next one."""
    changes = [c for c in world.rule_changes if c.rule == rule and c.proposal not in ignored]
    if changes and (changes[-1].until is None or day <= changes[-1].until):
        return changes[-1].after
    lasting = [c.after for c in changes if c.until is None]
    return lasting[-1] if lasting else rule_now(world.original, rule)


def published_value(world: World, rule: str) -> Any:
    """The rule in force as everybody knows it. A replay that leaves a law out still publishes it,
    so what people propose and vote on afterwards stays the same."""
    return _standing(world, rule, world.tick)


def lasting_value(world: World, rule: str) -> Any:
    """What a rule goes back to when no law with an end holds."""
    ending = frozenset(c.proposal for c in world.rule_changes if c.until is not None)
    return _standing(world, rule, world.tick, ending)


def _temporary(world: World, rule: str) -> bool:
    last = next((c for c in reversed(world.rule_changes) if c.rule == rule), None)
    return last is not None and last.until is not None and world.tick <= last.until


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


def due(world: World) -> list[tuple[str, dict[str, Any]]]:
    """The actions today's counted votes and dice call for, with their arguments. Trying one again
    is harmless: it is refused once it has happened. If two votes on the same rule end on one day,
    the later proposal is carried out last and stands."""
    if world.config.steering is None or not world.steers_itself:
        return []
    out: list[tuple[str, dict[str, Any]]] = []
    done = {p.proposal for p in world.pressures} | {c.proposal for c in world.rule_changes}
    for p in world.proposals:
        if p.closes != world.tick or p.id in done or not passed(world, p):
            continue
        if isinstance(p, PressureProposal):
            out.append(("press", _args(p.pressure, p.days, p.strength, p.why) | {"proposal": p.id}))
        else:
            out.append(("change_rule", {"proposal": p.id}))
    if rolled := dice(world):
        out.append(("press", _args(*rolled) | {"by": CHANCE}))
    return out


def _args(pressure: str, days: int, strength: float, why: str) -> dict[str, Any]:
    return {"pressure": pressure, "days": days, "strength": strength, "why": why}


def take_turn(world: World) -> None:
    """Do what votes and dice call for today, as far as the budget and limits allow. Each goes into
    the action log like anything a player does, so a replay finds it done already."""
    from questless.player import ActionError, apply_action

    for action, args in due(world):
        try:
            apply_action(world, action, **args)
        except ActionError:
            continue  # carried or rolled, but the world can't afford it or has enough going on
    lapse(world)  # after the votes, so a law renewed on its last day carries on


# --- what everyone may read ---------------------------------------------------------------------


def named(steering: SteeringConfig | None) -> set[str]:
    """Everybody ``[steering]`` gives a part to by name."""
    if steering is None:
        return set()
    out = set(steering.studio.who if steering.studio else ())
    out |= set(steering.campaign.game_masters if steering.campaign else ())
    return out | set(steering.vote.members if steering.vote else ())


def describe(world: World) -> list[str]:
    """Who steers this world, one sentence each."""
    steering = world.config.steering
    if steering is None:
        return ["Whoever runs this world."] if world.config.story else []
    says: dict[str, Any] = {
        "studio": _say_studio,
        "campaign": _say_campaign,
        "vote": lambda r: _say_vote(r) + _say_rules(world, r),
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


def _say_rules(world: World, r: Vote) -> str:
    if not r.rules:
        return ""
    names = ", ".join(rule_name(world, rule).lower() for rule in r.rules)
    text = f" They {'can also change' if r.pressures else 'vote only on'} these rules: {names}."
    if r.laws_end_within is not None:
        text += f" A law must say what it aims at, and ends within {_days(r.laws_end_within)}."
    return text


def _when(window: Window) -> str:
    if window.last_day is not None:
        return f" Day {window.first_day} to {window.last_day}."
    return f" From day {window.first_day}." if window.first_day else ""


def _percent(share: float) -> str:
    return f"{share * 100:.12g}%"  # unrounded: 50.1% must not read as 50%


def rule_name(world: World, rule: str) -> str:
    return RULES[rule][0].format(guards=world.config.labels.guards)


def _said(rule: str, value: Any) -> str:
    kind = RULES[rule][1]
    if kind == "yes or no":
        return "yes" if value else "no"
    return _percent(value) if kind == "share" else f"{value} coin" if kind == "coin" else str(value)


def rights(world: World) -> list[dict[str, str]]:
    """The rights no vote can remove here, in words."""
    vote = world.config.steering.vote if world.config.steering else None
    most = _right_limits(world.original)["keep_property"]
    # Votes can't touch the higher bands, but the top-up is added to those too.
    town, top_up = world.original.town, _top_up(world.original)
    highest = max((rate for _, rate in (*town.levy_brackets, *town.levy_percentiles)), default=0.0)
    words = {
        "levy": _percent(max(_most_levy(world.original), round(highest + top_up, 9))),
        "tax": _percent(most["town.market_tax"][1]),
        "guards": world.config.labels.guards,
    }
    return [{"right": r, "text": RIGHTS[r].format(**words)} for r in (vote.rights if vote else ())]


def rules_by_vote(world: World) -> list[dict[str, Any]]:
    """Each rule players may change, what it is today and how far it can go."""
    steering = world.config.steering
    votable = steering.vote.rules if steering and steering.vote else {}
    return [
        {
            "rule": rule,
            "name": rule_name(world, rule),
            "counts": RULES[rule][1],
            "now": rule_now(world.config, rule),
            "at_the_start": rule_now(world.original, rule),
            "lowest": low,
            "highest": high,
        }
        for rule, (low, high) in votable.items()
    ]


def rule_record(world: World) -> list[dict[str, Any]]:
    """Every rule change so far, in order, with who asked for it and why."""
    out = []
    for c in world.rule_changes:
        p = _proposal(world, c.proposal)
        out.append(
            {
                "day": c.tick,
                "rule": c.rule,
                "before": c.before,
                "after": c.after,
                "text": rule_text(world, c),
                "until": c.until,
                "proposal": c.proposal,
                "by": p.by,
                "why": p.why,
            }
        )
    return out


def rule_text(world: World, c: RuleChange) -> str:
    after = _said(c.rule, c.after)
    change = f"stays {after}" if c.before == c.after else f"{_said(c.rule, c.before)} to {after}"
    until = "" if c.until is None else f", until day {c.until}"
    return f"{rule_name(world, c.rule)}: {change}{until}."


def _days(n: int) -> str:
    return "1 day" if n == 1 else f"{n} days"


def proposals(world: World) -> list[dict[str, Any]]:
    """Every proposal with its count: a ``pressure`` and its ``days``, or a ``rule`` and its new
    ``value``. When people vote for themselves only the totals are given; members vote in the open,
    because they speak for others."""
    out = []
    for p in world.proposals:
        yes = sum(p.ballots.values())
        if isinstance(p, PressureProposal):
            asks = {"pressure": p.pressure, "days": p.days, "strength": p.strength}
        else:
            assert isinstance(p, RuleProposal)
            text = f"{rule_name(world, p.rule)}: {_said(p.rule, p.value)}"
            asks = {"rule": p.rule, "value": p.value}
            if p.aim is not None and p.days is not None:
                text += f", for {_days(p.days)}. Aim: {in_words(world, p.aim)}"
                asks |= {"aim": aim_dict(p.aim), "days": p.days}
            asks["text"] = f"{text}."
        shown = {
            "id": p.id,
            "by": p.by,
            **asks,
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
    if any(c.proposal == p.id for c in world.rule_changes):
        return "changed"
    if not passed(world, p):
        return "rejected"
    # It starts as its closing day runs. After that the budget or the limits must have stopped it.
    return "passed" if world.tick == p.closes else "passed_not_started"

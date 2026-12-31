# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""Charters: what an institution is, as data.

A bank, a court and a university are the same shape: a treasury, staff, one or more *duties* and a
rule for what happens to people's money if it fails. A charter picks the parts. The same table
works in a scenario file (``[institutions.<id>]``) and in the player's ``found`` action.

The engine (``questless.sim.institutions``) enforces the charter, and ``[chartering]`` holds the
world's own limits on what any charter may say.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass
from typing import Any

from questless.config import (
    ConfigError,
    _at_least,
    _fraction,
    _keys,
    _name,
    _nonneg_int,
    _one_of,
    _pos_int,
)

SAVERS = "savers"
STUDENTS = "students"
MEMBERS = "members"
TOWN_GETS = "town"
LARGEST = 10**9  # no number in a charter may be larger
FOUNDER_GETS = "founder"


@dataclass(frozen=True)
class Staff:
    """People who do the institution's work, on top of their usual job."""

    title: str  # "teller", "judge", "lecturer": words only
    seats: int
    wage: int  # coin per person per day, paid before the day's work


@dataclass(frozen=True)
class Deposits:
    """Duty: look after people's savings."""

    fee_share: float = 0.0  # share of the institution's loan fees passed on to savers


@dataclass(frozen=True)
class Loans:
    """Duty: lend to people who can't afford to work."""

    limit: int  # most one person may borrow
    fee: float  # one-off charge, as a share of the loan
    days: int  # until it is due
    repay_share: float  # share of each day's gain the borrower pays back
    keep_share: float  # share of savings that must stay in the vault, never lent
    write_off_days: int  # days overdue before giving up on a loan no court has ruled on


@dataclass(frozen=True)
class Hearings:
    """Duty: rule on overdue loans."""

    per_day: int  # cases one member of staff hears a day
    fee: int  # court costs, paid by the borrower only if coin is left after the debt
    protects: int  # coin a ruling always leaves the borrower
    order_days: int  # days to pay the rest from earnings; whatever is left then is forgiven


@dataclass(frozen=True)
class Courses:
    """Duty: teach, so people get better at the job they do."""

    tuition: int
    days: int
    skill_gain: float
    places: int  # students each member of staff can teach at once
    study_share: float  # share of the working day a student spends studying


@dataclass(frozen=True)
class Cover:
    """Duty: insure people against losing their work."""

    premium: int  # coin a member pays each week
    pays: int  # coin for each day a member's work has dried up
    most_days: int  # longest it pays for in one bad spell
    wait_days: int  # days after joining before a member can claim


@dataclass(frozen=True)
class News:
    """Duty: check rumours and sell what was found."""

    price: int  # coin for one report
    check_days: int  # days of one reporter's work to check a rumour


@dataclass(frozen=True)
class Raids:
    """Duty: rob goods on their way to market."""

    reach: int  # units one member of the crew can stop a day
    ransom: float  # share of what goods are worth that buys them back


@dataclass(frozen=True)
class IfItFails:
    """What happens to people's money when the institution collapses. Every charter must say."""

    grace_days: int  # days in a row it may miss what it owes before it fails
    pay_first: tuple[str, ...]  # who is paid from what is left, in order
    remainder: str  # who gets anything left after that: "town" or "founder"


DUTIES = ("deposits", "loans", "hearings", "courses", "cover", "news", "raids")


@dataclass(frozen=True)
class Charter:
    name: str
    treasury: int  # the founder's money, moved in on the first day
    staff: Staff
    if_it_fails: IfItFails
    town_grant: int = 0  # coin a day from public money, while the town can afford it
    deposits: Deposits | None = None
    loans: Loans | None = None
    hearings: Hearings | None = None
    courses: Courses | None = None
    cover: Cover | None = None
    news: News | None = None
    raids: Raids | None = None

    @property
    def duties(self) -> tuple[str, ...]:
        return tuple(d for d in DUTIES if getattr(self, d) is not None)


@dataclass(frozen=True)
class CharteringConfig:
    """The world's law on institutions, and how careful its people are with their own money."""

    players_may_found: bool = True
    players_may_work: bool = True  # hold a post, such as judge
    players_may_raid: bool = False  # found a pirate crew, or work in one
    max_reach: int = 60  # most units a day that crews can stop, all together
    watch: float = 0.5  # units a day one fit, armed guard keeps safe from raids
    max_per_player: int = 3  # institutions one player may have running at once
    min_treasury: int = 100  # least coin a player must put in
    min_wage: int = 1  # least any institution may pay its staff a day
    max_loan_fee: float = 0.25
    max_court_fee: int = 20
    max_days: int = 365  # longest any term in a charter may run
    max_learning: float = 0.02  # most skill a full day of study can add
    max_class: int = 10  # most students one member of staff can teach at once
    min_protected: int = 20  # least coin any court must leave a borrower
    max_skill: float = 1.5  # teaching never takes anyone past this
    rescue_premium: float = 0.2  # thanks a rescuer gets on top, if the institution recovers
    rescue_days: int = 30  # soonest a rescuer is paid back
    rescued_keep: float = 0.8  # least share of savings a bank keeps until its rescuers are paid
    untaxed: int = 1000  # an institution's own money above this pays the town's upkeep_rate
    save_above: int = 150  # people put coin above this into savings...
    save_share: float = 0.1  # ...this share of it a day...
    withdraw_below: int = 60  # ...and take it out again when they hold less than this
    feared_risk: float = 0.05  # least share of days people expect to be out of work
    max_dues: float = 0.2  # largest share of a day's gain a player's guild may take
    news_share: float = 0.05  # share of the coin a rumour ties up that people pay to check it
    payback_days: int = 120  # a course must earn back its tuition within this many days


def parse_charter(table: Any, where: str, law: CharteringConfig) -> Charter:
    _keys(
        table,
        where,
        required={"name", "treasury", "staff", "if_it_fails"},
        optional={"town_grant", *DUTIES},
    )
    _limit(table, where, law)
    name = _text(table["name"], f"{where}.name")
    duties = [d for d in DUTIES if d in table]
    if not duties:
        raise ConfigError(f"{where}: give it at least one duty: {', '.join(DUTIES)}")

    at = f"{where}.staff"
    s = table["staff"]
    _keys(s, at, required={"title", "seats", "wage"})
    staff = Staff(
        title=_text(s["title"], f"{at}.title"),
        seats=_pos_int(s["seats"], f"{at}.seats"),
        wage=_nonneg_int(s["wage"], f"{at}.wage"),
    )
    if staff.wage < law.min_wage:
        raise ConfigError(f"{at}.wage: this world requires at least {law.min_wage}")

    deposits = loans = hearings = courses = cover = news = raids = None
    if "deposits" in table:
        at, d = f"{where}.deposits", table["deposits"]
        _keys(d, at, required=set(), optional={"fee_share"})
        deposits = Deposits(_fraction(d.get("fee_share", 0.0), f"{at}.fee_share"))
    if "loans" in table:
        at, d = f"{where}.loans", table["loans"]
        _keys(
            d,
            at,
            required={"limit", "fee", "days", "repay_share", "keep_share"},
            optional={"write_off_days"},
        )
        fee = _fraction(d["fee"], f"{at}.fee")
        if fee > law.max_loan_fee:
            raise ConfigError(f"{at}.fee: this world allows at most {law.max_loan_fee}")
        loans = Loans(
            limit=_pos_int(d["limit"], f"{at}.limit"),
            fee=fee,
            days=_pos_int(d["days"], f"{at}.days"),
            repay_share=_fraction(d["repay_share"], f"{at}.repay_share"),
            keep_share=_fraction(d["keep_share"], f"{at}.keep_share"),
            write_off_days=_nonneg_int(d.get("write_off_days", 30), f"{at}.write_off_days"),
        )
    if "hearings" in table:
        at, d = f"{where}.hearings", table["hearings"]
        _keys(d, at, required={"per_day", "fee", "protects", "order_days"})
        hearings = Hearings(
            per_day=_pos_int(d["per_day"], f"{at}.per_day"),
            fee=_nonneg_int(d["fee"], f"{at}.fee"),
            protects=_nonneg_int(d["protects"], f"{at}.protects"),
            order_days=_pos_int(d["order_days"], f"{at}.order_days"),
        )
        if hearings.fee > law.max_court_fee:
            raise ConfigError(f"{at}.fee: this world allows at most {law.max_court_fee}")
        if hearings.protects < law.min_protected:
            raise ConfigError(f"{at}.protects: this world requires at least {law.min_protected}")
    if "courses" in table:
        at, d = f"{where}.courses", table["courses"]
        _keys(d, at, required={"tuition", "days", "skill_gain", "places", "study_share"})
        courses = Courses(
            tuition=_nonneg_int(d["tuition"], f"{at}.tuition"),
            days=_pos_int(d["days"], f"{at}.days"),
            skill_gain=_at_least(d["skill_gain"], 0.0, f"{at}.skill_gain"),
            places=_pos_int(d["places"], f"{at}.places"),
            study_share=_fraction(d["study_share"], f"{at}.study_share"),
        )
        most = law.max_learning * courses.days * courses.study_share
        if courses.skill_gain > most + 1e-9:
            raise ConfigError(
                f"{at}.skill_gain: {courses.days} days at {courses.study_share} of the day can "
                f"teach at most {most:.3g} in this world"
            )
        if courses.places > law.max_class:
            raise ConfigError(f"{at}.places: this world allows at most {law.max_class}")
    if "cover" in table:
        at, d = f"{where}.cover", table["cover"]
        _keys(d, at, required={"premium", "pays", "most_days"}, optional={"wait_days"})
        cover = Cover(
            premium=_pos_int(d["premium"], f"{at}.premium"),
            pays=_pos_int(d["pays"], f"{at}.pays"),
            most_days=_pos_int(d["most_days"], f"{at}.most_days"),
            wait_days=_nonneg_int(d.get("wait_days", 14), f"{at}.wait_days"),
        )
    if "news" in table:
        at, d = f"{where}.news", table["news"]
        _keys(d, at, required={"price", "check_days"})
        news = News(
            price=_pos_int(d["price"], f"{at}.price"),
            check_days=_pos_int(d["check_days"], f"{at}.check_days"),
        )
    if "raids" in table:
        at, d = f"{where}.raids", table["raids"]
        _keys(d, at, required={"reach", "ransom"})
        raids = Raids(
            reach=_pos_int(d["reach"], f"{at}.reach"),
            ransom=_fraction(d["ransom"], f"{at}.ransom"),
        )
        if len(duties) > 1:
            raise ConfigError(f"{where}: raids can't be combined with other duties")
        if raids.reach * staff.seats > law.max_reach:
            raise ConfigError(f"{at}.reach: a crew may stop at most {law.max_reach} in all here")

    return Charter(
        name=name,
        treasury=_nonneg_int(table["treasury"], f"{where}.treasury"),
        staff=staff,
        if_it_fails=_if_it_fails(table["if_it_fails"], f"{where}.if_it_fails", duties),
        town_grant=_nonneg_int(table.get("town_grant", 0), f"{where}.town_grant"),
        deposits=deposits,
        loans=loans,
        hearings=hearings,
        courses=courses,
        cover=cover,
        news=news,
        raids=raids,
    )


# What a player's guild offers members, as a scenario's ``[guilds.x.policy]`` spells it.
GUILD_TERMS = {
    "relief_days": 2,
    "max_daily_relief_share": 0.05,
    "reserve": 0,
    "loan_limit": 0,
    "loan_repay_share": 0.5,
}


def parse_guild(table: Any, where: str, law: CharteringConfig) -> dict[str, Any]:
    """Check the table for a player's guild and fill in the defaults. How guilds pay for quests
    isn't the founder's to choose, because the founder may be the one taking them."""
    required = {"name", "professions", "treasury", "dues_rate"}
    _keys(table, where, required=required, optional=set(GUILD_TERMS))
    _limit({"treasury": table["treasury"]}, where, law)
    trades = table["professions"]
    if not isinstance(trades, list | tuple) or not trades:
        raise ConfigError(f"{where}.professions: name at least one trade")
    return {
        "name": _text(table["name"], f"{where}.name"),
        "professions": [str(t) for t in trades],
        "treasury": _nonneg_int(table["treasury"], f"{where}.treasury"),
        **parse_terms(
            {**GUILD_TERMS, **{k: table[k] for k in table if k in GUILD_TERMS}}, where, law
        ),
        "dues_rate": parse_dues(table["dues_rate"], where, law),
    }


def parse_dues(value: Any, where: str, law: CharteringConfig) -> float:
    dues = _fraction(value, f"{where}.dues_rate")
    if dues > law.max_dues:
        raise ConfigError(f"{where}.dues_rate: this world allows at most {law.max_dues}")
    return dues


def parse_terms(terms: Mapping[str, Any], where: str, law: CharteringConfig) -> dict[str, Any]:
    _limit(terms, where, law)
    shares = ("max_daily_relief_share", "loan_repay_share")
    return {
        k: (_fraction if k in shares else _nonneg_int)(v, f"{where}.{k}") for k, v in terms.items()
    }


def _if_it_fails(table: Any, where: str, duties: Iterable[str]) -> IfItFails:
    _keys(table, where, required={"grace_days", "remainder"}, optional={"pay_first"})
    holds = (("deposits", SAVERS), ("courses", STUDENTS), ("cover", MEMBERS))
    owed = [who for duty, who in holds if duty in duties]
    order = table.get("pay_first", [])
    if not isinstance(order, list | tuple) or sorted(map(str, order)) != sorted(owed):
        raise ConfigError(
            f"{where}.pay_first: must list, in order, everyone whose money it holds: {owed}"
        )
    return IfItFails(
        grace_days=_pos_int(table["grace_days"], f"{where}.grace_days"),
        pay_first=tuple(order),
        remainder=_one_of(table["remainder"], (TOWN_GETS, FOUNDER_GETS), f"{where}.remainder"),
    )


def parse_charters(table: Any, law: CharteringConfig, town_treasury: int) -> dict[str, Charter]:
    """``[institutions]``: the ones the town founds on day 0, out of its own treasury, so adding
    one never adds coin to the world."""
    if not isinstance(table, Mapping):
        raise ConfigError("institutions: expected a table")
    charters = {
        _name(cid, "institutions"): parse_charter(c, f"institutions.{cid}", law)
        for cid, c in table.items()
    }
    cost = sum(c.treasury for c in charters.values())
    if cost > town_treasury:
        raise ConfigError(
            f"institutions: founding them costs {cost} coin, but town.treasury is {town_treasury}"
        )
    return charters


def parse_chartering(table: Any) -> CharteringConfig:
    default = asdict(CharteringConfig())
    _keys(table, "chartering", required=set(), optional=set(default))
    v = {**default, **table}
    for k in ("players_may_found", "players_may_work", "players_may_raid"):
        if not isinstance(v[k], bool):
            raise ConfigError(f"chartering.{k}: expected true or false")
    law = CharteringConfig(
        players_may_found=v["players_may_found"],
        players_may_work=v["players_may_work"],
        players_may_raid=v["players_may_raid"],
        watch=_at_least(v["watch"], 0.0, "chartering.watch"),
        max_loan_fee=_fraction(v["max_loan_fee"], "chartering.max_loan_fee"),
        max_learning=_at_least(v["max_learning"], 0.0, "chartering.max_learning"),
        rescue_premium=_fraction(v["rescue_premium"], "chartering.rescue_premium"),
        rescued_keep=_fraction(v["rescued_keep"], "chartering.rescued_keep"),
        max_skill=_at_least(v["max_skill"], 0.0, "chartering.max_skill"),
        feared_risk=_fraction(v["feared_risk"], "chartering.feared_risk"),
        max_dues=_fraction(v["max_dues"], "chartering.max_dues"),
        news_share=_fraction(v["news_share"], "chartering.news_share"),
        save_share=_fraction(v["save_share"], "chartering.save_share"),
        **{
            k: _nonneg_int(v[k], f"chartering.{k}")
            for k in (
                "max_court_fee",
                "max_days",
                "max_per_player",
                "max_reach",
                "min_treasury",
                "min_protected",
                "min_wage",
                "max_class",
                "untaxed",
                "rescue_days",
                "save_above",
                "withdraw_below",
                "payback_days",
            )
        },
    )
    if law.withdraw_below > law.save_above:
        raise ConfigError("chartering.withdraw_below: must not be above chartering.save_above")
    return law


def charter_dict(charter: Charter) -> dict[str, Any]:
    """The TOML-shaped table for ``charter``; ``parse_charter`` reads it back unchanged."""
    d = {k: v for k, v in asdict(charter).items() if v is not None}
    d["if_it_fails"]["pay_first"] = list(charter.if_it_fails.pay_first)
    return d


def _limit(table: Mapping[str, Any], where: str, law: CharteringConfig) -> None:
    """Cap every number, so a charter can't run forever or hold one too big to work with."""
    for key, value in table.items():
        if isinstance(value, Mapping):
            _limit(value, f"{where}.{key}", law)
        elif isinstance(value, int | float):
            days = key == "days" or str(key).endswith("_days")
            most = law.max_days if days else LARGEST
            if value > most:
                raise ConfigError(f"{where}.{key}: at most {most}")


def _text(value: Any, where: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ConfigError(f"{where}: expected some text, got {value!r}")
    if len(value) > 80:
        raise ConfigError(f"{where}: keep it to 80 characters")
    if not value.isprintable():
        raise ConfigError(f"{where}: use one line of ordinary characters")
    return value.strip()

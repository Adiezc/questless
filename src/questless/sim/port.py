# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""``[port]``: where a world trades with worlds that other people run (docs/LINKED_WORLDS.md).

A partner is never trusted. It runs its own server and can claim anything, so nothing here asks
whether a letter is true. What keeps a world safe is what it does itself:

- it takes in only goods it asked for, in amounts it chose, and only from partners its owner let in;
- by its own prices, it never gives away more than ``trust`` beyond what it got, and never takes in
  more than ``GENEROUS`` times what it gave plus ``trust``, over all partners together;
- it trades at most ``share`` of a good's usual daily use, over all partners together;
- the price brake: the further trade has helped move a price from normal, the less of that trade is
  let through, and ``brake`` away from normal there is none. Coin never crosses at all.

Two ports take turns to write (``Link``). A letter says what goods come with it, what this world
would like next and what things cost here. Writing one also means that the letter before it came
and its goods were taken, so until an answer comes the goods sent wait in ``HOLD`` and can still go
back.

Letters come in through the action log (``hear_link``) and go out from the state, so a world replays
without its partners.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field, fields
from typing import TYPE_CHECKING, Any

from questless.config import ConfigError, _fraction, _keys, _name, _pos_int, one_line
from questless.sim import roads
from questless.sim.ledger import Asset
from questless.sim.market import asks

if TYPE_CHECKING:
    from questless.sim.world import World

PORT = "port"  # goods from abroad that wait to be sold, and the coin the port trades with
HOLD = "port_hold"  # sent, and not answered yet, so still ours

WEEK = 7
NORMAL_DAYS = 60  # most days that what is normal is read from
LEAST_DAYS = 30  # and the fewest
GENEROUS = 2  # most that a world takes in for each coin's worth it gives
MARGIN = 0.1  # least gain worth a voyage
SPARE = 0.5  # most of what people can spare that the port buys for one letter
MOST_LINKS = 20  # partners a world ever knows
MOST_GOODS = 50  # in one letter
MOST = 1_000_000  # units, or coin for one unit
CHEAPEST = 0.01  # what a letter can say a unit costs
LONGEST_WHY = 300
PAST = re.compile("([0-9]{1,9}):[0-9a-f]{40}")  # a seal (questless.promise)

OPEN, PAUSED, FROZEN, CLOSED = "open", "paused", "frozen", "closed"
ACTIONS = frozenset(
    {
        "open_link",
        "pause_link",
        "resume_link",
        "close_link",
        "trust_link",
        "settle_link",
        "take_stock",
        "hear_link",
    }
)
LETTERS = frozenset({"hear_link"})  # what only a letter that was checked may do (questless.link)


@dataclass(frozen=True)
class PortConfig:
    """Limits are for all partners together. Each works for the world that sets it, and nothing a
    partner sends can change one."""

    name: str  # what partners call this world
    coin: int = 400  # what the port starts with
    share: float = 0.1  # most of a good's usual daily use that may come in or go out in a day
    brake: float = 0.15  # how far from normal a price may be before trade stops pushing it further
    trust: int = 300  # coin's worth that may be out, or ahead, at any time
    trial_days: int = 30  # before a new partner can have the full limits
    trial_share: float = 0.25  # of the limits, until then


@dataclass(slots=True)
class Link:
    """What this world knows of one partner."""

    partner: str
    goods: dict[str, str]  # the partner's name for a good -> ours. Nothing else crosses
    opened: int
    series: int = 1  # both sides' owners agree on it, so an old letter can't be used again
    status: str = OPEN
    why: str = ""
    trial: bool = True
    number: int = 0  # of the last letter, whoever wrote it
    my_turn: bool = False
    since: int = 0  # the day it became somebody's turn
    letter: dict[str, Any] | None = None  # the last one written here, sent until it's answered
    held: Counter[str] = field(default_factory=Counter)  # goods sent with it
    asked: Counter[str] = field(default_factory=Counter)  # and asked for in it
    wanted: dict[str, int] = field(default_factory=dict)  # what the partner asked for
    prices: dict[str, float] = field(default_factory=dict)  # and says things cost there
    gave: int = 0  # coin's worth at normal prices, since the link was last settled
    got: int = 0
    sent: Counter[str] = field(default_factory=Counter)  # units, ever
    taken: Counter[str] = field(default_factory=Counter)
    # A seal of everything that had happened in the partner's world, as it came with its last
    # letter. Whoever gets a copy of that world can check it (``questless.ark.vouch``).
    past: str | None = None


@dataclass(slots=True)
class Port:
    normal: dict[str, float] = field(default_factory=dict)  # prices without trade
    usual: dict[str, float] = field(default_factory=dict)  # units made or used in a day
    measured: int | None = None  # the day both were
    links: dict[str, Link] = field(default_factory=dict)
    lately: list[tuple[int, str, str, int]] = field(default_factory=list)  # day, in/out, good, qty
    last: int | None = None  # the day goods last crossed or were sold here
    news: list[dict[str, Any]] = field(default_factory=list)


def parse_port(table: Any) -> PortConfig:
    default = PortConfig("x")
    known = set(asdict(default))
    _keys(table, "port", required={"name"}, optional=known - {"name"})
    v = {**asdict(default), **table}
    numbers: dict[str, Any] = {
        **{k: _pos_int(v[k], f"port.{k}") for k in ("coin", "trust", "trial_days")},
        **{k: _fraction(v[k], f"port.{k}") for k in ("share", "brake", "trial_share")},
    }
    out = PortConfig(name=_name(v["name"], "port.name"), **numbers)
    for key in ("share", "brake", "trial_share"):
        if not getattr(out, key):
            raise ConfigError(f"port.{key}: must be above 0")
    for key in ("coin", "trust", "trial_days"):
        if getattr(out, key) > MOST:
            raise ConfigError(f"port.{key}: must be at most {MOST:,}")
    return out


# --- what whoever runs the world decides --------------------------------------------------------


def _ours(world: World) -> tuple[PortConfig, Port]:
    if world.config.port is None or world.port is None:
        raise ConfigError("this world has no [port], so it can't link to another")
    return world.config.port, world.port


def _link(world: World, partner: Any, *statuses: str) -> Link:
    _, port = _ours(world)
    link = port.links.get(partner) if isinstance(partner, str) else None
    if link is None:
        raise ConfigError(f"no link to {partner!r}")
    if statuses and link.status not in statuses:
        raise ConfigError(f"the link to {partner} is {link.status}")
    return link


def _why(text: Any) -> str:
    if not isinstance(text, str) or not text.strip() or one_line(text) != text:
        raise ConfigError("why: say why, in one line")
    if len(text) > LONGEST_WHY:
        raise ConfigError(f"why: at most {LONGEST_WHY} characters")
    return text


def open_link(world: World, partner: Any, goods: Any, series: Any = None) -> Link:
    """Let a partner in, or back in. ``goods`` lists what may cross, or maps the partner's name for
    each good to ours. Every link starts on trial. The first one measures what is normal here."""
    cfg, port = _ours(world)
    _name(partner, "partner")
    if partner == cfg.name:
        raise ConfigError(f"{partner!r} is this world's own name")
    names = _goods(world, goods)
    old = port.links.get(partner)
    if old is not None and old.status != CLOSED:
        raise ConfigError(f"the link to {partner} is {old.status}; close it first")
    if old is None and len(port.links) >= MOST_LINKS:
        raise ConfigError(f"a world can know at most {MOST_LINKS} partners")
    least = old.series + 1 if old else 1
    series = least if series is None else _pos_int(series, "series")
    if not least <= series <= MOST:
        raise ConfigError(f"series: must be from {least} to {MOST:,}")
    if port.measured is None:
        _measure(world, port)
    link = Link(partner, names, world.tick, series, my_turn=cfg.name < partner, since=world.tick)
    if old is not None:  # what it owes isn't forgotten by closing and opening again
        link.gave, link.got, link.sent, link.taken = old.gave, old.got, old.sent, old.taken
        link.past = old.past
    port.links[partner] = link
    _tell(world, link, "opened", f"The port opened to {partner}, on trial.")
    return link


def _goods(world: World, goods: Any) -> dict[str, str]:
    if isinstance(goods, list | tuple) and all(isinstance(g, str) for g in goods):
        goods = {g: g for g in goods}
    if not isinstance(goods, Mapping) or not goods:
        raise ConfigError("goods: list what may cross, such as ['food', 'tools']")
    if len(goods) > MOST_GOODS:
        raise ConfigError(f"goods: at most {MOST_GOODS}")
    for theirs, ours in goods.items():
        _name(theirs, "goods")
        if theirs == Asset.COIN or ours == Asset.COIN:
            raise ConfigError("goods: coin never crosses between worlds")
        if not isinstance(ours, str) or ours not in world.config.goods:
            raise ConfigError(f"goods: this world has no {ours!r}")
        good = world.config.goods[Asset(ours)]
        if good.base_price * good.price_ceiling > MOST:
            raise ConfigError(f"goods: {ours} can cost over {MOST:,} coin, too much for a letter")
    if len(set(goods.values())) < len(goods):
        raise ConfigError("goods: each of ours can stand for only one of theirs")
    return dict(sorted(goods.items()))


def pause_link(world: World, partner: Any, why: Any) -> Link:
    """Nothing is heard or sent until ``resume_link``. Goods already sent stay in the hold."""
    link, why = _link(world, partner, OPEN), _why(why)
    link.status, link.why = PAUSED, why
    _tell(world, link, "paused", f"The port stopped dealing with {partner} for now: {why}")
    return link


def resume_link(world: World, partner: Any) -> Link:
    link = _link(world, partner, PAUSED)
    link.status, link.why = OPEN, ""
    _tell(world, link, "resumed", f"The port deals with {partner} again.")
    return link


def close_link(world: World, partner: Any, why: Any) -> Link:
    """End it. Whatever was sent and not answered comes back."""
    link, why = _link(world, partner, OPEN, PAUSED, FROZEN), _why(why)
    for good, qty in sorted(link.held.items()):
        _move(world, HOLD, PORT, good, qty, "link closed, sent back")
    link.status, link.why, link.letter = CLOSED, why, None
    link.held, link.asked, link.wanted = Counter(), Counter(), {}
    _tell(world, link, "closed", f"The port closed to {partner}: {why}")
    return link


def trust_link(world: World, partner: Any) -> Link:
    """End a partner's trial: from now on the full limits apply."""
    cfg, _ = _ours(world)
    link = _link(world, partner, OPEN)
    if not link.trial:
        raise ConfigError(f"{partner} isn't on trial any more")
    if (left := link.opened + cfg.trial_days - world.tick) > 0:
        raise ConfigError(f"{partner} is on trial for {left} more days")
    if not (link.gave and link.got):
        raise ConfigError(f"goods haven't gone both ways with {partner} yet, so there is no record")
    link.trial = False
    _tell(world, link, "trusted", f"{partner} is no longer on trial at the port.")
    return link


def settle_link(world: World, partner: Any, why: Any) -> Link:
    """Forget what one side is ahead. What was lost to a partner counts against the limits for all
    of them until whoever runs the world decides this."""
    link, why = _link(world, partner), _why(why)
    if link.held or link.asked:
        raise ConfigError(f"a letter to {partner} isn't answered yet: wait, or close the link")
    link.gave = link.got = 0
    _tell(world, link, "settled", f"The port and {partner} start again from even: {why}")
    return link


def take_stock(world: World) -> None:
    """Measure again what is normal. Only after a while without trade, or trade could move a price
    a little further each time."""
    _, port = _ours(world)
    if port.last is not None and world.tick - port.last < LEAST_DAYS:
        raise ConfigError(
            f"what is normal can only be measured after {LEAST_DAYS} days of no trade"
        )
    for link in port.links.values():  # what it's worth must not change on the way
        if link.held or link.asked:
            raise ConfigError(
                f"a letter to {link.partner} isn't answered yet: wait, or close the link"
            )
    _measure(world, port)


def _measure(world: World, port: Port) -> None:
    since = -1 if port.last is None else port.last
    days = [s for s in world.stats[-NORMAL_DAYS:] if s.tick > since]
    if len(days) < LEAST_DAYS:
        raise ConfigError(
            f"a world needs {LEAST_DAYS} days of its own before it can link, to know what is normal"
        )
    n = len(days)
    for g in world.goods:
        port.normal[str(g)] = max(round(sum(s.prices[g] for s in days) / n, 6), 1e-6)
        made, used = sum(s.produced[g] for s in days), sum(s.consumed[g] for s in days)
        port.usual[str(g)] = round(max(made, used) / n, 6)
    port.measured = world.tick


# --- letters ------------------------------------------------------------------------------------


def check_letter(letter: Any) -> dict[str, Any]:
    """A letter in the right form, as a copy, or ``ConfigError``. It says nothing about whether the
    letter is true, or wanted."""
    _keys(letter, "letter", required={"series", "number", "goods", "asks", "prices"})
    for key in ("series", "number"):
        if _pos_int(letter[key], f"letter.{key}") > 10 * MOST:
            raise ConfigError(f"letter.{key}: too large")
    out: dict[str, Any] = {k: letter[k] for k in ("series", "number")}
    for key in ("goods", "asks", "prices"):
        table = letter[key]
        if not isinstance(table, Mapping) or len(table) > MOST_GOODS:
            raise ConfigError(f"letter.{key}: expected a table of at most {MOST_GOODS} goods")
        for good, value in table.items():
            _name(good, f"letter.{key}")
            if len(good) > 100:
                raise ConfigError(f"letter.{key}: a name is too long")
            if key != "prices":
                _pos_int(value, f"letter.{key}.{good}")
            elif isinstance(value, bool) or not isinstance(value, int | float):
                raise ConfigError(f"letter.prices.{good}: expected a number")
            least = CHEAPEST if key == "prices" else 1
            if not least <= value <= MOST:  # also refuses nan
                raise ConfigError(f"letter.{key}.{good}: must be from {least} to {MOST:,}")
        out[key] = dict(sorted(table.items()))
    return out


def heard_already(link: Link, letter: Mapping[str, Any]) -> bool:
    """Whether this is a copy of one that came before, which changes nothing."""
    return letter["series"] == link.series and letter["number"] <= link.number


def hear_link(world: World, partner: Any, letter: Any, past: Any = None) -> str:
    """A partner's letter, which ``questless.link`` has checked is really from them. Returns the
    link's status. A letter that brings what wasn't asked for freezes the link, and nothing in it
    is taken. One that is out of turn is refused, and changes nothing. ``past`` is the
    partner's seal of its own history."""
    _, port = _ours(world)
    link = _link(world, partner, OPEN)
    letter = check_letter(letter)
    if past is not None and not (isinstance(past, str) and PAST.fullmatch(past)):
        raise ConfigError("past: expected a seal")
    if letter["series"] != link.series:
        raise ConfigError(f"{partner} wrote in series {letter['series']}, not {link.series}")
    if heard_already(link, letter):
        raise ConfigError(f"letter {letter['number']} from {partner} has been heard already")
    if link.my_turn or letter["number"] != link.number + 1:
        raise ConfigError(
            f"letter {letter['number']} from {partner} is out of step, after {link.number}. If "
            "either world was restored from a copy, both must close the link and open a new series"
        )
    if past is not None:
        _remember(world, link, past)
    wrong = [
        f"{qty} {good}"
        for good, qty in letter["goods"].items()
        if qty > link.asked[link.goods.get(good, "")]
    ]
    if wrong:
        link.status = FROZEN
        more = f" and {len(wrong) - 1} more goods" if wrong[1:] else ""
        link.why = f"letter {letter['number']} brought what wasn't asked for: {wrong[0][:60]}{more}"
        _tell(world, link, "frozen", f"The port froze its link to {partner}: {link.why}")
        return link.status
    # An answer means that the letter before it came.
    for good, qty in sorted(link.held.items()):
        world.ledger.leave(HOLD, Asset(good), qty, tick=world.tick, reason=f"to {partner}")
        link.sent[good] += qty
        link.gave += _worth(port, good) * qty
    came = {link.goods[good]: qty for good, qty in letter["goods"].items()}
    for good, qty in sorted(came.items()):
        world.ledger.arrive(PORT, Asset(good), qty, tick=world.tick, reason=f"from {partner}")
        world.landed[Asset(good)] += qty
        link.taken[good] += qty
        link.got += _worth(port, good) * qty
        _crossed(world, port, "in", good, qty)
    if came:
        _tell(world, link, "arrived", f"{_list(came)} came from {partner}.", goods=came)
    link.held, link.asked = Counter(), Counter()
    link.wanted = _in_ours(link, letter["asks"])
    link.prices = _in_ours(link, letter["prices"])
    link.number, link.my_turn, link.since = letter["number"], True, world.tick
    return link.status


def _remember(world: World, link: Link, past: str) -> None:
    """Keep what a partner says of its own history. It can't be checked here, but one that goes
    back, or says something else of the same day, isn't the same history any more."""
    day = int(past.partition(":")[0])
    was = None if link.past is None else int(link.past.partition(":")[0])
    if was is not None and (day < was or (day == was and past != link.past)):
        text = (
            f"{link.partner} was on day {was} and now says it is on day {day}, so it was started "
            "again or put back to an older copy."
            if day < was
            else f"{link.partner} now has another seal for day {day}, so its past was changed, or "
            "the key that seals it."
        )
        _tell(world, link, "retold", text, was=link.past, now=past)
    link.past = past


def _in_ours(link: Link, table: Mapping[str, Any]) -> dict[str, Any]:
    return {link.goods[g]: v for g, v in table.items() if g in link.goods}


# --- a day at the port --------------------------------------------------------------------------


def morning(world: World) -> None:
    """Sell what came to people who are short of it, then answer partners whose turn it isn't."""
    cfg, port = world.config.port, world.port
    if cfg is None or port is None or port.measured is None:
        return
    port.lately = [e for e in port.lately if e[0] > world.tick - WEEK]
    for good in world.goods:
        _sell(world, cfg, port, str(good))
    if (over := world.ledger.balance(PORT, Asset.COIN) - cfg.coin) > 0:
        roads._pay_haulers(world, PORT, over)
    turns = [link for link in port.links.values() if link.status == OPEN and link.my_turn]
    for i in range(len(turns)):  # so nobody always has first pick
        _write(world, cfg, port, turns[(world.tick + i) % len(turns)])


def _sell(world: World, cfg: PortConfig, port: Port, good: str) -> None:
    held = world.ledger.balance(PORT, Asset(good))
    if not held:
        return
    a_day = math.ceil(port.usual[good] * cfg.share)
    units = min(held, math.ceil(a_day * _brake(world, cfg, port, good, "in")))
    if units and roads._sell(world, PORT, Asset(good), units):
        port.last = world.tick


def _write(world: World, cfg: PortConfig, port: Port, link: Link) -> None:
    goods = _give(world, cfg, port, link)
    asked = _ask(world, cfg, port, link)
    theirs = {ours: name for name, ours in link.goods.items()}
    ours = [str(g) for g in world.goods if str(g) in theirs]  # a letter uses our own names
    link.number += 1
    link.my_turn, link.since = False, world.tick
    link.held, link.asked = Counter(goods), Counter(asked)
    link.letter = {
        "series": link.series,
        "number": link.number,
        "goods": dict(sorted(goods.items())),
        "asks": dict(sorted(asked.items())),
        "prices": {g: max(round(world.prices[Asset(g)], 2), CHEAPEST) for g in sorted(ours)},
    }
    if goods:
        _tell(world, link, "sent", f"{_list(goods)} set off for {link.partner}.", goods=goods)


def _give(world: World, cfg: PortConfig, port: Port, link: Link) -> dict[str, int]:
    """What of the partner's wishes goes with the next letter, bought from people with plenty."""
    dear = _dearness(world, link)
    given: dict[str, int] = {}
    room = _may_be_out(cfg, port, link)
    for good in sorted(link.wanted, key=lambda g: (dear.get(g, 1.0), g)):
        asset = Asset(good)
        if dear.get(good, 1.0) >= 1:
            continue  # it costs more here than there, so this is no bargain
        report = world.stats[-1].market.get(asset)
        if report is None or report.unfilled:
            continue  # somebody here would have paid for it today and went without
        spare = sum(units for _, units in asks(world, asset))
        units = min(
            link.wanted[good],
            _quota(world, cfg, port, link, good, "out"),
            math.ceil(spare * SPARE),
            room // _worth(port, good),
        )
        if units > 0 and (bought := roads._buy(world, PORT, asset, units)):
            _move(world, PORT, HOLD, good, bought, f"for {link.partner}")
            _crossed(world, port, "out", good, bought)
            given[good] = bought
            room -= bought * _worth(port, good)
    return given


def _ask(world: World, cfg: PortConfig, port: Port, link: Link) -> dict[str, int]:
    """What to ask the partner for: goods that cost less there, to have in store for when people
    here are short of them, and no more than the world can pay back."""
    dear = _dearness(world, link)
    asked: dict[str, int] = {}
    room = _may_be_ahead(cfg, port, link)
    for good in sorted(dear, key=lambda g: (-dear[g], g)):
        if dear[good] < 1 + MARGIN:
            continue
        coming = sum(x.asked[good] for x in port.links.values() if x is not link)
        waiting = world.ledger.balance(PORT, Asset(good)) + coming
        units = min(
            math.ceil(port.usual[good] * cfg.share * WEEK) - waiting,  # a week's worth in store
            _quota(world, cfg, port, link, good, "in"),
            room // _worth(port, good),
        )
        if units > 0:
            asked[good] = units
            room -= units * _worth(port, good)
    return asked


def _dearness(world: World, link: Link) -> dict[str, float]:
    """How dear each good is here against there. Coins can't be compared, so this compares goods
    with each other: 1 is as dear as goods usually are here. With one good there is nothing to
    compare, and so nothing to trade."""
    ratio = {
        g: math.log(world.prices[Asset(g)] / link.prices[g])
        for g in sorted(link.goods.values())
        if g in link.prices
    }
    if len(ratio) < 2:
        return {}
    usual = sum(ratio.values()) / len(ratio)
    return {g: math.exp(r - usual) for g, r in ratio.items()}


# --- limits -------------------------------------------------------------------------------------


def _brake(world: World, cfg: PortConfig, port: Port, good: str, way: str) -> float:
    """The share of usual trade let through. Goods coming in push a price down, so they slow as it
    falls below normal. Goods going out push it up, so they slow as it rises above."""
    off = world.prices[Asset(good)] / port.normal[good] - 1
    if way == "in":
        off = -off
    return min(max(1 - off / cfg.brake, 0.0), 1.0)


def _quota(world: World, cfg: PortConfig, port: Port, link: Link, good: str, way: str) -> int:
    """Units that may still cross now: what is left of a week's, and at most two days' at once."""
    a_week = port.usual[good] * cfg.share * WEEK * _part(cfg, link)
    used = sum(qty for _, w, g, qty in port.lately if (w, g) == (way, good))
    if way == "in":
        used += sum(x.asked[good] for x in port.links.values() if x is not link)
    at_once = math.ceil(2 * a_week / WEEK)
    return max(int(min(a_week - used, at_once) * _brake(world, cfg, port, good, way)), 0)


def _part(cfg: PortConfig, link: Link) -> float:
    return cfg.trial_share if link.trial else 1.0


def _out(port: Port, link: Link) -> int:
    """Coin's worth this partner has had from us and not given back."""
    held = sum(_worth(port, g) * qty for g, qty in link.held.items())
    return link.gave + held - link.got


def _ahead(port: Port, link: Link) -> int:
    """Coin's worth we have had, or asked for, beyond a fair return for what we gave."""
    asked = sum(_worth(port, g) * qty for g, qty in link.asked.items())
    return link.got + asked - GENEROUS * link.gave


def _may_be_out(cfg: PortConfig, port: Port, link: Link) -> int:
    others = sum(max(_out(port, x), 0) for x in port.links.values() if x is not link)
    return max(min(int(cfg.trust * _part(cfg, link)), cfg.trust - others) - _out(port, link), 0)


def _may_be_ahead(cfg: PortConfig, port: Port, link: Link) -> int:
    others = sum(max(_ahead(port, x), 0) for x in port.links.values() if x is not link)
    return max(min(int(cfg.trust * _part(cfg, link)), cfg.trust - others) - _ahead(port, link), 0)


def _worth(port: Port, good: str) -> int:
    return max(round(port.normal[good]), 1)


# --- small things -------------------------------------------------------------------------------


def _move(world: World, src: str, dst: str, good: str, qty: int, reason: str) -> None:
    world.ledger.transfer(src, dst, Asset(good), qty, tick=world.tick, reason=reason)


def _crossed(world: World, port: Port, way: str, good: str, qty: int) -> None:
    port.lately.append((world.tick, way, good, qty))
    port.last = world.tick


def _list(goods: Mapping[str, int]) -> str:
    return ", ".join(f"{qty} {good.replace('_', ' ')}" for good, qty in sorted(goods.items()))


def _tell(world: World, link: Link, what: str, text: str, **data: Any) -> None:
    assert world.port is not None
    news = {"day": world.tick, "type": f"link.{what}", "partner": link.partner, "text": text}
    world.port.news.append({**news, "data": data})


def status(world: World) -> dict[str, Any]:
    """The port as anybody may see it."""
    cfg, port = _ours(world)
    return {
        "name": cfg.name,
        "rules": asdict(cfg),
        "measured": port.measured,
        "goods": {
            str(g): {
                "normal": port.normal[str(g)],
                "price": round(world.prices[g], 2),
                "may_come_in": round(_brake(world, cfg, port, str(g), "in"), 2),
                "may_go_out": round(_brake(world, cfg, port, str(g), "out"), 2),
                "waiting": world.ledger.balance(PORT, g),
                # A world that leans on a partner for something vital should know before it stops.
                "from_abroad": _leaning(world, g),
            }
            for g in (world.goods if port.measured is not None else ())
        },
        "links": {
            p: {
                "status": x.status,
                "why": x.why,
                "trial": x.trial,
                "series": x.series,
                "goods": dict(x.goods),
                "opened": x.opened,
                "letter": x.number,
                "waiting_for": cfg.name if x.my_turn else p,
                "since": x.since,
                "sent": dict(sorted(x.sent.items())),
                "taken": dict(sorted(x.taken.items())),
                "on_the_way": dict(sorted(x.held.items())),
                "gave": x.gave,
                "got": x.got,
                "past": x.past,
            }
            for p, x in sorted(port.links.items())
        },
    }


def _leaning(world: World, good: Asset) -> float:
    """The share of what people got of a good in the last 30 days that came through the port."""
    days = world.stats[-30:]
    abroad = sum(s.came_in[good] for s in days)
    return round(abroad / max(abroad + sum(s.produced[good] for s in days), 1), 3)


def state(world: World) -> dict[str, Any]:
    """For the state hash."""
    assert world.port is not None
    crossed = world.ledger.crossings()
    return {
        **{k: {str(a): q for a, q in sorted(v.items())} for k, v in crossed.items()},
        "came_in": {str(a): q for a, q in sorted(world.came_in.items()) if q},
        "went_out": {str(a): q for a, q in sorted(world.went_out.items()) if q},
        "port": _plain(world.port),
    }


def _plain(thing: Port | Link) -> dict[str, Any]:
    out = {f.name: getattr(thing, f.name) for f in fields(thing) if f.name != "news"}
    if out.get("past", "") is None:  # as it was before partners sent one
        del out["past"]
    if isinstance(thing, Port):
        out["links"] = {p: _plain(link) for p, link in sorted(thing.links.items())}
    return out

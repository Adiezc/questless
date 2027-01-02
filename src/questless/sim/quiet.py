# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""A quiet town: one nobody plays in or near, which runs by habit (docs/REALMS.md).

A town in full works out what each person makes, eats, buys and sells. A quiet one holds what
people own in one account and repeats what the town did on an average day of its last ``DAYS``
days in full, as far as its stocks allow:

- output follows prices and what happens to its sites (not roads inside the town, nor rumours),
  as people's effort does, and stops when stocks pile up;
- crafters need their inputs, and people eat only what there is;
- trading houses buy from and sell to the common stock, and prices move by the usual rule;
- the town takes and spends about as much as it did.

Nobody's own story goes on meanwhile: there are no quests, and no one changes trade. When the town
wakes, everybody gets back the share of each thing they had, so no unit is gained or lost.

Falling asleep and waking are actions in the town's log, so it still replays from its own log.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from questless.sim.alloc import split
from questless.sim.entities import TOWN, Profession, Site
from questless.sim.institutions import Standing
from questless.sim.ledger import Asset
from questless.sim.market import MarketReport, in_yards, price_signal
from questless.sim.shocks import ShockEffect

if TYPE_CHECKING:
    from questless.config import ScenarioConfig
    from questless.sim.world import TickStats, World

DAYS = 30  # days in full a town needs before it can fall quiet
MOST = 120  # and the most that habits are read from
# What can still be done to a quiet town: trade, trouble, waking it, and
# joining, which the realm follows by waking it.
ALLOWED = frozenset({"join", "wagon_in", "wagon_out", "fund", "shock", "press", "wake"})
FOLK = "townsfolk"  # holds everybody's things while the town is quiet


@dataclass
class Habits:
    """An average day of the town."""

    makes: dict[Site, dict[Asset, float]]  # with no shock on
    uses: dict[Asset, float]  # besides crafting inputs, and with enough of it to go round
    offered: dict[Asset, float]  # units a day on the market, and wanted there
    wanted: dict[Asset, float]
    unsold: dict[Asset, float]
    unfilled: dict[Asset, float]
    effort: dict[Asset, float]
    price: dict[Asset, float]
    stock: dict[Asset, int]  # what people held when the town fell quiet
    spare_coin: float  # what the town took in more than it spent; below 0 if less
    upkeep: float
    wages: float
    unpaid: float
    hungry: float
    idle: float
    went_hungry: float  # units of food a day that people lacked
    trades: dict[Profession, dict[str, float]]


@dataclass
class Quiet:
    since: int
    habits: Habits
    owned: dict[str, dict[Asset, int]]  # by account, when the town fell quiet
    carry: dict[str, float] = field(default_factory=dict)  # parts of a unit, for the next day


def never(cfg: ScenarioConfig) -> str | None:
    """What in a world's rules keeps a town from ever running by habit, or ``None``."""
    if cfg.institutions or cfg.claims.enabled or cfg.legitimacy.enabled or cfg.steering:
        return "it has institutions, claims, legitimacy or votes, which need every person"
    return None


def why_not(world: World) -> str | None:
    """What keeps this town from running by habit, or ``None``."""
    cfg = world.config
    if cfg.traders is None:
        return "it isn't a town in a realm"
    if why := never(cfg):
        return why
    if any(g.founder for g in world.guilds.values()):
        return "a player runs a guild there"
    if any(i.standing is not Standing.CLOSED for i in world.institutions.values()):
        return "an institution is open there, or still paying what it owes"
    if any(c.accepted_by for c in world.contracts.live()):
        return "somebody is doing a job for it"
    done = world.contracts.contracts.values()
    if any(c.outcome.get("before") and c.outcome.get("after") is None for c in done):
        return "what a finished job changed there is still being measured"
    if len(world.stats) < DAYS or any(s.quiet for s in world.stats[-DAYS:]):
        return f"it needs {DAYS} days in full first"
    since = world.tick - DAYS
    if any(
        s.effect is ShockEffect.SITE_OUTPUT and s.start <= world.tick and s.end > since
        for s in world.modifiers.shocks
    ):
        return f"trouble hit one of its sites in the last {DAYS} days"
    return None


def fall_quiet(world: World) -> None:
    from questless.contracts.engine import ContractTickReport
    from questless.contracts.model import Status

    for c in world.contracts.live():  # nobody is near enough to take them
        world.contracts._close(world, c, Status.CANCELLED, ContractTickReport())
    world.needs.states.clear()
    owned: dict[str, dict[Asset, int]] = {}
    if not world.ledger.has_account(FOLK):
        world.ledger.add_empty_account(FOLK)
    for npc in world.npcs_in_order():
        npc.unmet_streak.clear()
        for account in dict.fromkeys((npc.account, npc.site_account)):
            if held := world.ledger.holdings(account):
                owned[account] = held
                for asset, qty in held.items():
                    _move(world, account, FOLK, asset, qty, "falls quiet")
    world.quiet = Quiet(world.tick, _habits(world), owned)


def wake(world: World) -> None:
    assert world.quiet is not None
    owned, world.quiet = world.quiet.owned, None
    everyone = [(npc.account, 1) for npc in world.npcs_in_order()]
    for asset, qty in world.ledger.holdings(FOLK).items():
        had = [(a, held[asset]) for a, held in sorted(owned.items()) if held.get(asset)]
        for account, share in sorted(split(qty, had or everyone).items()):
            _move(world, FOLK, account, asset, share, "wakes")


def _last_full(world: World) -> list[TickStats]:
    """The days in full since the town last woke, at most ``MOST``."""
    days: list[TickStats] = []
    for d in reversed(world.stats[-MOST:]):
        if d.quiet:
            break
        days.append(d)
    return days[::-1]


def _habits(world: World) -> Habits:
    days = _last_full(world)
    n = len(days)

    def mean(values: Any) -> float:
        return sum(values) / n

    makes: dict[Site, dict[Asset, float]] = {}
    for site in sorted({s for d in days for s in d.produced_by_site}):
        working = sum(world.modifiers.site_output(site, d.tick) for d in days)
        made: Counter[Asset] = Counter()
        for d in days:
            made.update(d.produced_by_site.get(site, {}))
        if working:
            makes[site] = {good: qty / working for good, qty in sorted(made.items())}
    staple = world.config.needs.staple
    uses = {}
    recipes = _recipes(world)
    for good in world.goods:
        used = sum(d.consumed[good] for d in days)
        used -= sum(
            d.produced[g] * needs.get(good, 0) for g, needs in recipes.items() for d in days
        )
        uses[good] = max(used, 0) / n
    lo, hi = world.config.market.effort
    base = {good: gc.base_price for good, gc in world.config.goods.items()}
    trades: dict[Profession, dict[str, float]] = {}
    for d in days:
        for profession, counts in d.by_profession.items():
            total = trades.setdefault(
                profession, dict.fromkeys(("count", "idle", "hungry", "broken"), 0.0)
            )
            for key, value in counts.items():
                total[key] = total.get(key, 0.0) + value / n
    market = {g: [d.market[g] for d in days] for g in world.goods}
    return Habits(
        makes=makes,
        uses=uses,
        offered={g: mean(r.supply for r in rs) for g, rs in market.items()},
        wanted={g: mean(r.demand for r in rs) for g, rs in market.items()},
        unsold={g: mean(r.supply - r.traded for r in rs) for g, rs in market.items()},
        unfilled={g: mean(r.unfilled for r in rs) for g, rs in market.items()},
        effort={
            g: mean(min(max(d.prices[g] / base[g], lo), hi) for d in days) for g in world.goods
        },
        price={g: mean(d.prices[g] for d in days) for g in world.goods},
        stock={g: world.ledger.balance(FOLK, g) for g in world.goods},
        spare_coin=mean(
            d.upkeep - d.wages_paid + sum(r.tax for r in d.market.values()) for d in days
        ),
        upkeep=mean(d.upkeep for d in days),
        wages=mean(d.wages_paid for d in days),
        unpaid=mean(d.wages_unpaid for d in days),
        hungry=mean(d.hungry_npcs for d in days),
        idle=mean(d.idle_npcs for d in days),
        went_hungry=mean(d.unmet[staple] for d in days),
        trades=trades,
    )


def _recipes(world: World) -> dict[Asset, dict[Asset, int]]:
    """What one unit of each crafted good takes. The first trade that makes it decides."""
    out: dict[Asset, dict[Asset, int]] = {}
    for _, pc in sorted(world.config.professions.items()):
        for good, inputs in pc.recipes.items():
            out.setdefault(good, dict(inputs))
    return out


def day(world: World, stats: TickStats) -> None:
    """One day by habit. Fills in ``stats``, so trade and evidence read it like any other day."""
    quiet = world.quiet
    assert quiet is not None
    habits, ledger, tick = quiet.habits, world.ledger, world.tick
    stats.quiet = True
    recipes, staple = _recipes(world), world.config.needs.staple
    lo, hi = world.config.market.effort
    # What is gathered comes first, so that crafters can use it.
    for crafted in (False, True):
        for site, goods in habits.makes.items():
            factor = world.modifiers.site_output(site, tick)
            for good, usual in goods.items():
                if (good in recipes) is not crafted:
                    continue
                keen = min(max(world.prices[good] / world.config.goods[good].base_price, lo), hi)
                rate = usual * factor * keen / habits.effort[good]
                room = habits.stock[good] + world.config.needs.max_unsold_days * usual
                rate = min(rate, max(room - ledger.balance(FOLK, good), 0))
                units = _whole(quiet, f"makes:{site}:{good}", rate)
                for needed, each in recipes.get(good, {}).items() if crafted else ():
                    units = min(units, ledger.balance(FOLK, needed) // each)
                for needed, each in recipes.get(good, {}).items() if crafted else ():
                    ledger.consume(FOLK, needed, units * each, tick=tick, reason=f"craft {good}")
                    stats.consumed[needed] += units * each
                ledger.produce(FOLK, good, units, tick=tick, reason="usual output")
                stats.produced[good] += units
                stats.produced_by_site.setdefault(site, Counter())[good] += units
    for good, usual in habits.uses.items():
        thrift = 1 if good is staple else _thrift(world, habits, good)
        want = _whole(quiet, f"uses:{good}", usual * thrift)
        used = min(want, ledger.balance(FOLK, good))
        ledger.consume(FOLK, good, used, tick=tick, reason="usual use")
        stats.consumed[good] += used
        stats.unmet[good] += want - used
    stats.unmet[staple] += _whole(quiet, "went hungry", habits.went_hungry)
    _people(world, stats, habits, staple)
    _town(world, stats, quiet)
    _market(world, stats, habits)


def _people(world: World, stats: TickStats, habits: Habits, staple: Asset) -> None:
    lacked = (stats.unmet[staple] - habits.went_hungry) / world.config.needs.food_per_day
    people = len(world.npcs)
    stats.hungry_npcs = round(min(max(habits.hungry + lacked, 0), people))
    stats.idle_npcs = round(habits.idle)
    for profession, usual in habits.trades.items():
        counts = Counter({key: round(value) for key, value in usual.items()})
        counts["hungry"] = round(stats.hungry_npcs * usual["count"] / people)
        stats.by_profession[profession] = counts


def _town(world: World, stats: TickStats, quiet: Quiet) -> None:
    habits = quiet.habits
    coin = _whole(quiet, "coin", abs(habits.spare_coin))
    payer, payee = (FOLK, TOWN) if habits.spare_coin > 0 else (TOWN, FOLK)
    coin = min(coin, world.ledger.balance(payer, Asset.COIN))
    _move(world, payer, payee, Asset.COIN, coin, "usual taxes and wages")
    stats.upkeep, stats.wages_paid = round(habits.upkeep), round(habits.wages)
    stats.wages_unpaid = round(habits.unpaid)


def _market(world: World, stats: TickStats, habits: Habits) -> None:
    mc = world.config.market
    for good in world.goods:
        more = world.ledger.balance(FOLK, good) - habits.stock[good]
        supply = max(round(habits.offered[good] + more), 0)
        demand = max(round(habits.wanted[good] * _thrift(world, habits, good) - min(more, 0)), 0)
        traded = min(supply, demand)
        stats.market[good] = MarketReport(
            good, world.unit_price(good), supply, demand, traded, demand - traded, 0, 0
        )
        signal = price_signal(
            supply + in_yards(world, good),
            demand,
            stats.produced[good] + world.came_in[good],
            stats.consumed[good] + world.went_out[good],
            mc.target_cover_days,
            mc.stock_weight,
        )
        gc = world.config.goods[good]
        new = world.prices[good] * (1 + mc.price_adjustment * signal)
        world.prices[good] = round(
            min(max(new, gc.base_price * gc.price_floor), gc.base_price * gc.price_ceiling), 9
        )


def _thrift(world: World, habits: Habits, good: Asset) -> float:
    """People spend about as much coin on a thing as they did, so they want less when it is dear."""
    return min(max(habits.price[good] / world.prices[good], 0.5), 2.0)


def _spare(world: World, habits: Habits, good: Asset) -> float:
    """Units the town could do without; below 0, units it lacks."""
    usual = habits.unsold[good] - habits.unfilled[good]
    return usual + world.ledger.balance(FOLK, good) - habits.stock[good]


def asks(world: World, good: Asset) -> list[tuple[str, int]]:
    """What the town would sell a trading house: what usually goes unsold, and stock above usual."""
    assert world.quiet is not None
    held = world.ledger.balance(FOLK, good)
    units = min(int(_spare(world, world.quiet.habits, good)), held)
    return [(FOLK, units)] if units > 0 else []


def bids(world: World, good: Asset, price: int) -> list[tuple[str, int]]:
    """What it would buy from one: what people usually go without, and stock below usual."""
    assert world.quiet is not None
    units = int(-_spare(world, world.quiet.habits, good))
    units = min(units, world.ledger.balance(FOLK, Asset.COIN) // price)
    return [(FOLK, units)] if units > 0 else []


def state(world: World) -> dict[str, Any]:
    """For the state hash. The rest follows from the log."""
    assert world.quiet is not None
    return {"since": world.quiet.since, "carry": dict(sorted(world.quiet.carry.items()))}


def _whole(quiet: Quiet, key: str, amount: float) -> int:
    total = amount + quiet.carry.get(key, 0.0)
    whole = int(total)
    quiet.carry[key] = round(total - whole, 9)
    return whole


def _move(world: World, payer: str, payee: str, asset: Asset, qty: int, why: str) -> None:
    if qty:
        world.ledger.transfer(payer, payee, asset, qty, tick=world.tick, reason=why)

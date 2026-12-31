# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""Player actions. Every action goes through ``apply_action``, which validates it, applies it
through the ledger, and appends it to the world's action log. Replaying the scenario with the same
log reproduces the world exactly.

The player has no goods of their own: to deliver, they must *source* them.
- ``buy``: from NPC sellers at today's market price. Real trades, so buying up scarce goods leaves
  less for everyone else and pushes the price up.
- ``caravan``: import goods from outside the map (the next town) at a markup; arrives after
  ``caravan_days``. Imports come out of the finite ``outside`` stock and the coin goes there, so
  nothing is created.
- ``sell``: sell goods the player holds to NPCs who want them and can pay, at today's price.
  Without it, goods bought or imported for a contract that then lapses are dead stock.
"""

from __future__ import annotations

import copy
import dataclasses
import math
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from questless import steering, story
from questless.charter import GUILD_TERMS, parse_charter, parse_dues, parse_guild, parse_terms
from questless.config import ConfigError, ShockEffect, _check_hoarding, _name
from questless.contracts.engine import adjust_reputation
from questless.contracts.model import Contract, ContractKind, Status
from questless.sim import appeals, founded, institutions, posts
from questless.sim.alloc import allocate, ration
from questless.sim.entities import IN_TRANSIT, OUTSIDE, PLAYER, TOWN, Guild, Site
from questless.sim.institutions import Decision
from questless.sim.ledger import Asset
from questless.sim.market import _worth_buying, budget, stock_target
from questless.sim.shocks import Shock

if TYPE_CHECKING:
    from questless.sim.world import World


MAX_FACTOR = 1_000_000  # a shock's; output beyond what numbers can hold would stop the world


class ActionError(ValueError):
    """The action is not allowed in the current state. Nothing was changed."""


def apply_action(world: World, action: str, **args: Any) -> Any:
    handler = ACTIONS.get(action)
    if handler is None:
        raise ActionError(f"unknown action {action!r}; known: {', '.join(sorted(ACTIONS))}")
    args = copy.deepcopy(args)  # the log must not change if the caller reuses a table
    result = handler(world, **copy.deepcopy(args))
    world.actions.append({"tick": world.tick, "action": action, "args": args})
    return result


def accept(world: World, contract_id: str) -> str:
    c = _contract(world, contract_id)
    if c.status is not Status.OPEN:
        raise ActionError(f"{contract_id} is {c.status}, not open")
    world.contracts.accept(world, contract_id, PLAYER)
    return contract_id


def buy(world: World, good: str, qty: int) -> int:
    """Buy up to ``qty`` from NPCs holding more than they need. Returns units bought. A player may
    buy at most ``max_buy_share`` of the day's sellable stock (#93), so one buyer can't corner a
    good the moment a shock is announced."""
    asset = _good(world, good)
    qty = _positive(qty)
    price = world.unit_price(asset)
    affordable = world.ledger.balance(PLAYER, Asset.COIN) // price
    asks = _asks(world, asset)
    want = min(qty, affordable, _buy_allowance(world, asset, asks))
    if not asks or want <= 0:
        raise ActionError(
            f"nobody is selling {good} (or you cannot afford it at {price}, "
            "or you've bought today's share)"
        )
    sold = allocate(want, asks, world.rng.stream("player"))
    tax_rate = world.config.town.market_tax
    for seller, units in sorted(sold.items()):
        if not units:
            continue
        value = units * price
        world.ledger.transfer(
            seller, PLAYER, asset, units, tick=world.tick, reason="sale to player"
        )
        world.ledger.transfer(
            PLAYER, seller, Asset.COIN, value, tick=world.tick, reason="player pays"
        )
        world.ledger.transfer(
            seller, TOWN, Asset.COIN, int(value * tax_rate), tick=world.tick, reason="market tax"
        )
    return sum(sold.values())


def sell(world: World, good: str, qty: int) -> int:
    """Sell up to ``qty`` of the player's ``good`` to NPCs below their stock target, at today's
    price. Each buyer bids what it would bid in the market (same budget and food reserve), and a
    short supply is shared out equally, as in the market. The player pays the market tax like any
    seller. Returns units sold."""
    asset = _good(world, good)
    qty = _positive(qty)
    held = world.ledger.balance(PLAYER, asset)
    if held <= 0:
        raise ActionError(f"you hold no {good}")
    price = world.unit_price(asset)
    bids = _bids(world, asset, price)
    units = min(qty, held, sum(q for _, q in bids))
    if units <= 0:
        raise ActionError(f"nobody wants to buy {good} at {price}, or can afford to")
    bought = ration(units, bids, world.rng.stream("player"))
    tax_rate = world.config.town.market_tax
    for buyer, n in sorted(bought.items()):
        if not n:
            continue
        value = n * price
        world.ledger.transfer(PLAYER, buyer, asset, n, tick=world.tick, reason="player sale")
        world.ledger.transfer(
            buyer, PLAYER, Asset.COIN, value, tick=world.tick, reason="pays player"
        )
        world.ledger.transfer(
            PLAYER, TOWN, Asset.COIN, int(value * tax_rate), tick=world.tick, reason="market tax"
        )
    return sum(bought.values())


def caravan(world: World, good: str, qty: int) -> int:
    """Order goods from outside. Returns the arrival tick."""
    asset = _good(world, good)
    qty = _positive(qty)
    if world.ledger.balance(OUTSIDE, asset) < qty:
        raise ActionError(f"no caravan carries {good} (outside stock too low)")
    cost = _caravan_cost(world, asset, qty)
    if world.ledger.balance(PLAYER, Asset.COIN) < cost:
        raise ActionError(f"a caravan of {qty} {good} costs {cost} coin")
    world.ledger.transfer(PLAYER, OUTSIDE, Asset.COIN, cost, tick=world.tick, reason="caravan")
    # Reserve the goods now so two caravans cannot sell the same stock.
    world.ledger.transfer(OUTSIDE, IN_TRANSIT, asset, qty, tick=world.tick, reason="caravan")
    arrival = world.tick + world.config.contracts.caravan_days
    world.pending_caravans.append((arrival, str(asset), qty))
    return arrival


def deliver(world: World, contract_id: str) -> str:
    c = _contract(world, contract_id)
    if c.status is not Status.ACCEPTED:
        raise ActionError(f"accept {contract_id} before delivering it")
    if c.kind.value != "transport" and world.ledger.balance(PLAYER, c.good) < c.qty:
        have = world.ledger.balance(PLAYER, c.good)
        raise ActionError(f"{contract_id} needs {c.qty} {c.good}; you have {have}")
    try:
        world.contracts.fulfil(world, contract_id, PLAYER)
    except ValueError as exc:
        raise ActionError(str(exc)) from exc
    hauled = c.outcome.get("hauled", c.qty)
    rep_earned = (c.rep_reward * hauled) // c.qty if c.qty > 0 else c.rep_reward
    adjust_reputation(world, c, +rep_earned)
    return contract_id


def abandon(world: World, contract_id: str) -> str:
    """Give an accepted contract back. It reopens for the rest of its time; reputation suffers."""
    c = _contract(world, contract_id)
    if c.status is not Status.ACCEPTED:
        raise ActionError(f"{contract_id} is not accepted")
    adjust_reputation(world, c, -c.rep_reward)  # needs accepted_by, so before clearing it
    c.status = Status.OPEN
    c.accepted_by = None
    return contract_id


def shock(
    world: World,
    effect: str,
    factor: float,
    duration: int,
    name: str,
    site: str | None = None,
    good: str | None = None,
) -> str:
    """Introduce an economic shock starting today. Not in a world with a story desk: there, every
    pressure from outside comes out of the published budget (``press``)."""
    if world.config.story is not None:
        raise ActionError("this world has a story desk, so use its pressures instead (press)")
    try:
        eff = ShockEffect(effect)
    except ValueError as exc:
        raise ActionError(str(exc)) from None
    if site and site not in world.config.sites:
        raise ActionError(f"{site!r} is not one of: {', '.join(world.config.sites)}")
    where = Site(site) if site else None
    if eff is ShockEffect.SITE_OUTPUT and where is None:
        raise ActionError("site_output shocks need a site")
    _positive(duration)
    if not isinstance(name, str) or not name.strip():
        raise ActionError("a shock needs a name")
    if isinstance(factor, bool) or not isinstance(factor, int | float):
        raise ActionError("factor must be a number")
    if isinstance(factor, float) and not math.isfinite(factor):
        raise ActionError("factor must be a finite number")
    if factor > MAX_FACTOR:
        raise ActionError(f"factor must be at most {MAX_FACTOR:,}")
    if factor < 0:
        raise ActionError("factor must be >= 0")
    start = world.tick
    try:
        asset = None if good is None else _good(world, good)
        new = Shock(name, eff, start, start + duration, factor, where, "user", asset)
        cfg = world.config
        _check_hoarding(new, "shock", cfg.professions, cfg.needs, cfg.traits)
    except ConfigError as exc:
        raise ActionError(str(exc)) from None
    world.modifiers.add(new)
    return name


def press(
    world: World,
    pressure: str,
    days: int,
    why: str,
    strength: float = 1.0,
    by: str | None = None,
    proposal: str | None = None,
    check: dict[str, Any] | None = None,
) -> str:
    """As the storyteller, start one of the world's published pressures today (docs/STORY_DESK.md).
    It costs points from the world's budget and can't be changed or withdrawn afterwards. In a
    world with ``[steering]``, ``by`` says who is asking (docs/STEERING.md)."""
    try:
        story.press(world, pressure, days, why, strength, by=by, proposal=proposal, check=check)
    except ConfigError as exc:
        raise ActionError(str(exc)) from exc
    return pressure


def propose(
    world: World, by: str, pressure: str, days: int, why: str, strength: float = 1.0
) -> str:
    """In a world steered by votes, put a pressure to the vote. Returns the proposal's id."""
    try:
        return steering.propose(world, by, pressure, days, why, strength).id
    except ConfigError as exc:
        raise ActionError(str(exc)) from exc


def propose_rule(
    world: World,
    by: str,
    rule: str,
    value: Any,
    why: str,
    aim: dict[str, Any] | None = None,
    days: int | None = None,
) -> str:
    """In a world whose rules can be voted on, ask for one to change. Returns the proposal's id."""
    try:
        return steering.propose_rule(world, by, rule, value, why, aim, days).id
    except ConfigError as exc:
        raise ActionError(str(exc)) from exc


def change_rule(world: World, proposal: str) -> str:
    """Carry out a vote to change a rule. The world does it by itself on the closing day."""
    try:
        return steering.change_rule(world, proposal).rule
    except ConfigError as exc:
        raise ActionError(str(exc)) from exc


def vote(world: World, by: str, proposal: str, yes: bool) -> str:
    """Vote on an open proposal, or change a vote already cast."""
    try:
        return steering.vote(world, by, proposal, yes).id
    except ConfigError as exc:
        raise ActionError(str(exc)) from exc


def found(world: World, institution_id: str, charter: dict[str, Any]) -> str:
    """Start an institution with the player's own coin. ``charter`` is the same table a scenario
    uses (docs/INSTITUTIONS.md). The world's ``[chartering]`` law applies, and a player can't
    grant themselves public money."""
    law = world.config.law
    if not law.players_may_found:
        raise ActionError("this world doesn't let players found institutions")
    if not isinstance(charter, dict):
        raise ActionError("charter: expected a table")
    try:
        inst_id = _name(institution_id, "institution_id")
        parsed = parse_charter(charter, "charter", law)
    except ConfigError as exc:
        raise ActionError(str(exc)) from exc
    if inst_id in world.institutions:
        raise ActionError(f"{inst_id!r} is taken")
    if parsed.town_grant:
        raise ActionError("charter.town_grant: only the town can give public money")
    if parsed.raids and not law.players_may_raid:
        raise ActionError("this world doesn't let players found pirate crews")
    if parsed.treasury < law.min_treasury:
        raise ActionError(f"charter.treasury: put in at least {law.min_treasury} coin")
    if world.ledger.balance(PLAYER, Asset.COIN) < parsed.treasury:
        raise ActionError(f"founding it costs {parsed.treasury} coin")
    _check_running(world)
    institutions.found(world, inst_id, parsed, PLAYER)
    return inst_id


def _check_running(world: World) -> None:
    """Guilds and institutions count alike."""
    running = sum(i.founder == PLAYER and i.is_open for i in world.institutions.values())
    running += sum(g.founder == PLAYER and g.is_open for g in world.guilds.values())
    if running >= world.config.law.max_per_player:
        raise ActionError(f"you already run {running}, the most this world allows")


def found_guild(world: World, guild_id: str, charter: dict[str, Any]) -> str:
    """Start a guild with the player's own coin, for trades that already have one. People decide
    for themselves whether to switch to it (sim/founded.py)."""
    law = world.config.law
    if not law.players_may_found or not world.config.guilds_enabled:
        raise ActionError("this world doesn't let players found guilds")
    if not isinstance(charter, dict):
        raise ActionError("charter: expected a table")
    try:
        gid = _name(guild_id, "guild_id")
        terms = parse_guild(charter, "charter", law)
    except ConfigError as exc:
        raise ActionError(str(exc)) from exc
    if gid in world.guilds:
        raise ActionError(f"{gid!r} is taken")
    if terms["name"].casefold() in {g.name.casefold() for g in world.guilds.values()}:
        raise ActionError(f"there is already a guild called {terms['name']!r}")
    trades = sorted({str(p) for g in world.config.guilds.values() for p in g.professions})
    for trade in terms["professions"]:
        if trade not in trades:
            raise ActionError(f"no guild takes {trade!r}; choose from: {', '.join(trades)}")
    if terms["treasury"] < law.min_treasury:
        raise ActionError(f"charter.treasury: put in at least {law.min_treasury} coin")
    if world.ledger.balance(PLAYER, Asset.COIN) < terms["treasury"]:
        raise ActionError(f"founding it costs {terms['treasury']} coin")
    _check_running(world)
    founded.found(world, gid, terms, PLAYER)
    return gid


def run_guild(world: World, guild_id: str, **terms: Any) -> str:
    """Change what your guild charges or offers, from today: ``dues_rate`` or any of
    ``GUILD_TERMS``. Members who don't like it can leave when they next think it over."""
    guild = _own_guild(world, guild_id)
    unknown = sorted(set(terms) - {"dues_rate", *GUILD_TERMS})
    if unknown or not terms:
        raise ActionError(f"choose from: dues_rate, {', '.join(GUILD_TERMS)}")
    try:
        dues = terms.pop("dues_rate", None)
        rate = guild.dues_rate if dues is None else parse_dues(dues, "guild", world.config.law)
        policy = dataclasses.replace(guild.policy, **parse_terms(terms, "guild", world.config.law))
    except ConfigError as exc:
        raise ActionError(str(exc)) from exc
    guild.dues_rate, guild.policy = rate, policy
    return guild_id


def close_guild(world: World, guild_id: str) -> str:
    """Close your guild. Its members go back to their trades' own guilds."""
    founded.close(world, _own_guild(world, guild_id))
    return guild_id


def _own_guild(world: World, guild_id: str) -> Guild:
    guild = world.guilds.get(guild_id) if isinstance(guild_id, str) else None
    if guild is None or guild.founder != PLAYER or not guild.is_open:
        raise ActionError(f"you don't run a guild called {guild_id!r}")
    return guild


def support(world: World, institution_id: str, coin: int) -> str:
    """Give an open institution coin, such as a bank facing a run. It's a gift, not a loan."""
    inst = _institution(world, institution_id)
    coin = _positive(coin)
    if world.ledger.balance(PLAYER, Asset.COIN) < coin:
        raise ActionError(f"you don't have {coin} coin")
    institutions.support(world, inst, PLAYER, coin)
    return institution_id


def rescue(world: World, appeal_id: str, coin: int) -> int:
    """Answer an institution's appeal, in full or in part. Paid back with a bonus if it recovers,
    and only after its customers if it fails. Returns the coin it still needs."""
    appeal = world.appeals.get(appeal_id) if isinstance(appeal_id, str) else None
    if appeal is None:
        raise ActionError(f"no appeal {appeal_id!r}")
    if appeal.status is not appeals.AppealStatus.OPEN:
        raise ActionError(f"{appeal_id} is {appeal.status}, not open")
    _institution(world, appeal.institution)
    coin = _positive(coin)
    if coin > appeal.left:
        raise ActionError(f"{appeal_id} needs only {appeal.left} more")
    if world.ledger.balance(PLAYER, Asset.COIN) < coin:
        raise ActionError(f"you don't have {coin} coin")
    appeals.rescue(world, appeal, PLAYER, coin)
    return appeal.left


def close(world: World, institution_id: str) -> str:
    """Close an institution the player founded. Customers are paid first, then the charter's
    ``remainder``, once its loans are in."""
    inst = _institution(world, institution_id)
    if inst.founder != PLAYER:
        raise ActionError(f"you didn't found {institution_id!r}")
    institutions.wind_up(world, inst, "closing")
    if (appeal := appeals.live_for(world, institution_id)) is not None:
        appeals.withdraw(world, appeal)
    return institution_id


def take_post(world: World, institution_id: str) -> str:
    """Take a seat at an institution, to make its decisions (``questless.sim.posts``). One post at
    a time."""
    if not world.config.law.players_may_work:
        raise ActionError("this world doesn't let players hold posts")
    inst = _institution(world, institution_id)
    if (at := posts.held_by(world, PLAYER)) is not None:
        raise ActionError(f"you already hold a post at {at.id!r}")
    if inst.charter.raids and not world.config.law.players_may_raid:
        raise ActionError("this world doesn't let players join pirate crews")
    if not inst.staff:
        raise ActionError(f"{institution_id!r} has no seat to take")
    posts.take(world, inst, PLAYER)
    return inst.charter.staff.title


def leave_post(world: World) -> str:
    inst = _post(world)
    posts.leave(world, inst)
    return inst.id


def decide(
    world: World,
    question: str,
    choice: str,
    pay_now: int | None = None,
    days: int | None = None,
) -> str:
    """Decide something on today's agenda. For a case, ``pay_now`` is the most to take today and
    ``days`` how long the borrower has before the rest is written off. Both default to the usual
    rule and can't go beyond it. Deciding again replaces the decision."""
    inst = _post(world)
    q = next((q for q in posts.agenda(world, inst) if q.id == question), None)
    if q is None:
        raise ActionError(f"{question!r} isn't waiting at {inst.id!r} today")
    if q.barred:
        raise ActionError(f"you can't decide this one: {q.barred}")
    if choice not in q.choices:
        raise ActionError(f"choice must be one of: {', '.join(q.choices)}")
    decision = Decision(choice)
    if q.kind == "case":
        pay_now = q.usual["pay_now"] if pay_now is None else pay_now
        days = q.usual["days"] if days is None else days
        for name, value, least in (("pay_now", pay_now, 0), ("days", days, 1)):
            most = q.usual[name]
            if isinstance(value, bool) or not isinstance(value, int) or not least <= value <= most:
                raise ActionError(f"{name} must be a whole number from {least} to {most}")
        decision = Decision(choice, pay_now, days)
    elif pay_now is not None or days is not None:
        raise ActionError("pay_now and days are only for cases")
    posts.decide(inst, q, decision)
    return choice


def _post(world: World) -> institutions.Institution:
    inst = posts.held_by(world, PLAYER)
    if inst is None:
        raise ActionError("you don't hold a post")
    return inst


def _institution(world: World, institution_id: str) -> institutions.Institution:
    known = isinstance(institution_id, str)
    inst = world.institutions.get(institution_id) if known else None
    if inst is None:
        raise ActionError(f"no institution {institution_id!r}")
    if not inst.is_open:
        raise ActionError(f"{institution_id!r} is no longer open")
    return inst


ACTIONS: dict[str, Callable[..., Any]] = {
    "accept": accept,
    "buy": buy,
    "sell": sell,
    "caravan": caravan,
    "deliver": deliver,
    "abandon": abandon,
    "shock": shock,
    "press": press,
    "propose": propose,
    "propose_rule": propose_rule,
    "change_rule": change_rule,
    "vote": vote,
    "found": found,
    "found_guild": found_guild,
    "run_guild": run_guild,
    "close_guild": close_guild,
    "support": support,
    "rescue": rescue,
    "close": close,
    "take_post": take_post,
    "leave_post": leave_post,
    "decide": decide,
}


@dataclass(frozen=True, slots=True)
class Quote:
    """What a contract would earn the player if sourced the cheapest feasible way today."""

    source: str  # "market", "caravan", "in hand" (already holding enough) or "haul" (transport)
    cost: int
    profit: int  # reward - cost; can be negative


def quote_buy(world: World, asset: Asset, qty: int) -> int | None:
    """Coin to buy ``qty`` at today's price, or ``None`` if sellers hold fewer than that.
    Pure: reads the same surplus ``buy`` would, changes nothing."""
    if sum(units for _, units in _asks(world, asset)) < qty:
        return None
    return qty * world.unit_price(asset)


def quote_caravan(world: World, asset: Asset, qty: int) -> int | None:
    """Coin for a caravan of ``qty``, or ``None`` if the outside stock is too low. Pure."""
    if world.ledger.balance(OUTSIDE, asset) < qty:
        return None
    return _caravan_cost(world, asset, qty)


def quote_contract(world: World, contract: Contract) -> Quote | None:
    """Estimated profit for ``contract``: reward minus the cheaper of buying the missing units at
    market or importing them by caravan in time. ``None`` if neither can source them. Only an
    estimate: buying moves the price, and other buyers may get there first."""
    if contract.kind is ContractKind.TRANSPORT:  # the player hauls what is already there
        current_backlog = sum(
            min(qty, world.ledger.balance(world.npcs[nid].site_account, contract.good))
            for nid, qty in contract.beneficiaries.items()
            if nid in world.npcs
        )
        if current_backlog <= 0:
            return None
        est_reward = (contract.reward * current_backlog) // contract.qty
        return Quote("haul", 0, est_reward)
    missing = max(contract.qty - world.ledger.balance(PLAYER, contract.good), 0)
    if not missing:
        return Quote("in hand", 0, contract.reward)
    options = [("market", quote_buy(world, contract.good, missing))]
    if world.tick + world.config.contracts.caravan_days < contract.deadline_tick:
        options.append(("caravan", quote_caravan(world, contract.good, missing)))
    feasible = [(cost, source) for source, cost in options if cost is not None]
    if not feasible:
        return None
    cost, source = min(feasible)
    return Quote(source, cost, contract.reward - cost)


def receive_caravans(world: World) -> None:
    """Called at the start of each tick: caravans due today unload into the player's stock."""
    due = [c for c in world.pending_caravans if c[0] <= world.tick]
    world.pending_caravans = [c for c in world.pending_caravans if c[0] > world.tick]
    for _, good, qty in sorted(due):
        world.ledger.transfer(
            IN_TRANSIT, PLAYER, Asset(good), qty, tick=world.tick, reason="caravan"
        )


def _contract(world: World, contract_id: str):
    c = world.contracts.contracts.get(contract_id)
    if c is None:
        raise ActionError(f"no contract {contract_id}")
    if world.tick >= c.deadline_tick:
        raise ActionError(f"{contract_id} has passed its deadline")
    return c


def _asks(world: World, asset: Asset) -> list[tuple[str, int]]:
    """NPCs holding more ``asset`` than they want, with how many they would sell."""
    asks = []
    for npc in world.npcs_in_order():
        surplus = world.ledger.balance(npc.account, asset) - stock_target(world, npc, asset)
        if surplus > 0:
            asks.append((npc.id, surplus))
    return asks


def _bids(world: World, asset: Asset, price: int) -> list[tuple[str, int]]:
    """NPCs below their stock target who would buy ``asset`` at ``price`` in today's market, with
    how many units they can afford. Mirrors the market's bids, so the player can't sell anyone
    something they wouldn't buy from another NPC."""
    bids = []
    for npc in world.npcs_in_order():
        want = stock_target(world, npc, asset) - world.ledger.balance(npc.account, asset)
        if want > 0 and _worth_buying(world, npc, asset):
            bid = min(want, budget(world, npc, asset) // price)
            if bid > 0:
                bids.append((npc.id, bid))
    return bids


def _buy_allowance(world: World, asset: Asset, asks: list[tuple[str, int]]) -> int:
    """Units the player may still buy today: ``max_buy_share`` of the day's sellable stock (what
    is on offer now plus what the player already bought today), at least 1 while any is on offer."""
    share = world.config.max_buy_share
    on_offer = sum(units for _, units in asks)
    if share >= 1:
        return on_offer
    bought = 0
    for e in reversed(world.ledger.journal):
        if e.tick < world.tick:
            break
        if e.asset is asset and e.dst == PLAYER and e.reason == "sale to player":
            bought += e.qty
    cap = max(int(share * (on_offer + bought)), 1)
    return max(cap - bought, 0)


def _caravan_cost(world: World, asset: Asset, qty: int) -> int:
    return math.ceil(qty * world.config.goods[asset].base_price * world.config.caravan_markup)


def _good(world: World, name: str) -> Asset:
    if name == Asset.COIN:
        raise ActionError("coin is not a good")
    if not isinstance(name, str) or name not in world.config.goods:
        raise ActionError(f"unknown good {name!r}")
    return Asset(name)


def _positive(qty: int) -> int:
    if not isinstance(qty, int) or isinstance(qty, bool) or qty <= 0:
        raise ActionError(f"quantity must be a positive integer, got {qty!r}")
    return qty

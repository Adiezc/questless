# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""Posted-price market, cleared once per tick per good, then prices adjust to excess demand.

1. Asks: every NPC offers what it holds above its stock target.
2. Bids: every NPC asks for what it lacks below its target, capped by its budget for that good
   (see ``budget``). Crafters only buy inputs while crafting with them is profitable.
3. The short side is filled in full. Excess supply is split across sellers pro rata; excess
   demand is *rationed* equally across buyers (see ``alloc.ration``).
4. Trades settle at today's integer unit price via a clearing account; sellers pay market tax
   to the town.
5. Prices adjust to two signals: a *flow* term (today's consumption vs today's production) and a
   damping *stock* term (days of cover offered vs ``target_cover_days``):
   ``signal = clamp((C - P) / max(C, P) + w * (T - S/D) / T, -1, 1)``,
   ``p' = clamp(p * (1 + alpha * signal))``. Gatherers' effort rises and falls with price (see
   ``behaviour.effort``), so the flow term has a real equilibrium where output meets demand;
   the stock term stops inventories from drifting while the flow is balanced.

Unfilled demand (wanted, could pay, no supply) is the scarcity signal for contracts. Demand that
failed only for lack of money is recorded separately as ``unaffordable``: poverty is not scarcity.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from questless.config import hoarded
from questless.sim import press
from questless.sim.alloc import allocate, ration
from questless.sim.entities import MARKET, NPC, OUTSIDE, TOWN, trader_account
from questless.sim.ledger import Asset

if TYPE_CHECKING:
    from questless.sim.world import World


@dataclass(frozen=True, slots=True)
class MarketReport:
    good: Asset
    price: int  # unit price trades settled at
    supply: int  # units offered
    demand: int  # units wanted and affordable
    traded: int
    unfilled: int  # affordable demand left unmet: scarcity
    unaffordable: int  # wanted but not affordable: poverty
    tax: int
    exported: int = 0  # bought by outside traders after the market cleared
    put_by: int = 0  # units of ``demand`` nobody would have asked for if they weren't hoarding
    heeded: tuple[int, ...] = ()  # rumours behind ``put_by``, by place in the list of shocks


def stock_target(world: World, npc: NPC, good: Asset) -> int:
    """How many units of ``good`` this NPC wants on hand: food and inputs for ``stock_days``,
    plus one spare of its equipment. More while word of a shortage has people hoarding it."""
    target = usual_target(world, npc, good)
    if target and world.modifiers.shocks:
        target = hoarded(target, press.hoarding(world, npc, good))
    return target


def anyone_wants_more(world: World, good: Asset, factor: float, than: float = 1.0) -> bool:
    """Whether hoarding at ``factor`` makes anybody want even one more unit than at ``than``."""
    usual = {usual_target(world, npc, good) for npc in world.npcs_in_order()}
    return any(hoarded(units, factor) > hoarded(units, than) for units in usual)


def usual_target(world: World, npc: NPC, good: Asset) -> int:
    """``stock_target`` when nobody is hoarding."""
    pc = world.config.professions[npc.profession]
    days = npc.traits.stock_days
    target = 0
    if good is world.config.needs.staple:
        target += world.config.needs.food_per_day * days
    if good == pc.equipment:
        target += 1
    if pc.crafts_per_day:
        per_craft = max((inputs.get(good, 0) for inputs in pc.recipes.values()), default=0)
        target += per_craft * pc.crafts_per_day * days
    return target


def budget(world: World, npc: NPC, good: Asset) -> int:
    """Coin the NPC will spend on ``good`` today. Food may take the whole wallet; anything else
    must leave a reserve of the larger of ``thrift`` x wallet and the cost of its food target,
    so buying inputs or tools never starves the buyer."""
    wallet = world.ledger.balance(npc.account, Asset.COIN)
    if good is world.config.needs.staple:
        return wallet
    staple = world.config.needs.staple
    food_reserve = stock_target(world, npc, staple) * world.unit_price(staple)
    return max(wallet - max(int(wallet * npc.traits.thrift), food_reserve), 0)


def _worth_buying(world: World, npc: NPC, good: Asset) -> bool:
    """Consumables (food, own equipment) are always worth buying. Crafting inputs only while some
    recipe that uses them sells for more than its inputs cost."""
    pc = world.config.professions[npc.profession]
    if good is world.config.needs.staple or good == pc.equipment:
        return True
    return any(
        world.unit_price(out) > sum(world.unit_price(a) * q for a, q in inputs.items())
        for out, inputs in pc.recipes.items()
        if good in inputs
    )


def asks(world: World, asset: Asset) -> list[tuple[str, int]]:
    """NPCs holding more ``asset`` than they want, with how many they would sell."""
    if world.quiet is not None:
        from questless.sim import quiet  # it needs this module

        return quiet.asks(world, asset)
    offers = []
    for npc in world.npcs_in_order():
        surplus = world.ledger.balance(npc.account, asset) - stock_target(world, npc, asset)
        if surplus > 0:
            offers.append((npc.id, surplus))
    return offers


def bids(world: World, asset: Asset, price: int) -> list[tuple[str, int]]:
    """NPCs below their stock target who would buy ``asset`` at ``price`` in today's market, with
    how many units they can afford. Mirrors the market's bids, so the player can't sell anyone
    something they wouldn't buy from another NPC."""
    if world.quiet is not None:
        from questless.sim import quiet  # it needs this module

        return quiet.bids(world, asset, price)
    wants = []
    for npc in world.npcs_in_order():
        want = stock_target(world, npc, asset) - world.ledger.balance(npc.account, asset)
        if want > 0 and _worth_buying(world, npc, asset):
            bid = min(want, budget(world, npc, asset) // price)
            if bid > 0:
                wants.append((npc.id, bid))
    return wants


def clear(
    world: World, produced: Mapping[Asset, int], consumed: Mapping[Asset, int]
) -> dict[Asset, MarketReport]:
    """Clear every market, then move prices using today's production and consumption flows."""
    reports = {good: _clear_good(world, good) for good in world.goods}
    _update_prices(world, reports, produced, consumed)
    exported = _export(world)
    return {g: replace(r, exported=exported.get(g, 0)) for g, r in reports.items()}


def _export(world: World) -> dict[Asset, int]:
    """Traders from outside spend part of the coin they hold (from caravan sales) on the town's
    unsold surplus. Imports are thus paid for by exports instead of draining the town's money."""
    budget = int(world.ledger.balance(OUTSIDE, Asset.COIN) * world.config.market.export_share)
    exported: dict[Asset, int] = {}
    rng = world.rng.stream("export")
    for good in world.goods:
        price = world.unit_price(good)
        if budget < price:
            continue  # a cheaper good later in the list may still be affordable
        asks = []
        for npc in world.npcs_in_order():
            surplus = world.ledger.balance(npc.account, good) - stock_target(world, npc, good)
            if surplus > 0:
                asks.append((npc.id, surplus))
        units = min(sum(q for _, q in asks), budget // price)
        for seller, qty in sorted(allocate(units, asks, rng).items()):
            if not qty:
                continue
            value = qty * price
            world.ledger.transfer(seller, OUTSIDE, good, qty, tick=world.tick, reason="export")
            world.ledger.transfer(
                OUTSIDE, seller, Asset.COIN, value, tick=world.tick, reason="export"
            )
            tax = int(value * world.config.town.market_tax)
            world.ledger.transfer(
                seller, TOWN, Asset.COIN, tax, tick=world.tick, reason="market tax"
            )
            budget -= value
            exported[good] = exported.get(good, 0) + qty
    return exported


def _clear_good(world: World, good: Asset) -> MarketReport:
    price = world.unit_price(good)
    ledger = world.ledger
    asks: list[tuple[str, int]] = []
    bids: list[tuple[str, int]] = []
    unaffordable = put_by = 0
    hoarding = world.modifiers.hoarding(good, world.tick) > 1
    heeded: set[int] = set()
    for npc in world.npcs_in_order():
        held = ledger.balance(npc.account, good)
        target = stock_target(world, npc, good)
        if held > target:
            asks.append((npc.id, held - target))
        elif held < target and _worth_buying(world, npc, good):
            want = target - held
            bid = min(want, budget(world, npc, good) // price)
            unaffordable += want - bid
            if want > bid:
                _add(_rec(npc).unaffordable, good, want - bid)
            if bid:
                bids.append((npc.id, bid))
                if hoarding:  # the same purse, but wanting only the usual stock
                    extra = bid - min(bid, max(usual_target(world, npc, good) - held, 0))
                    put_by += extra
                    if extra:
                        heeded.update(press.heeded(world, npc, good))

    supply = sum(q for _, q in asks)
    demand = sum(q for _, q in bids)
    rng = world.rng.stream("market")
    sold = allocate(demand, asks, rng)
    bought = ration(supply, bids, rng)  # equal shares in a shortage, not wealth-weighted
    traded = sum(sold.values())
    assert traded == sum(bought.values())

    tax_total = 0
    for seller, qty in sorted(sold.items()):
        if qty:
            ledger.transfer(seller, MARKET, good, qty, tick=world.tick, reason="market sale")
    for buyer, qty in sorted(bought.items()):
        if qty:
            ledger.transfer(MARKET, buyer, good, qty, tick=world.tick, reason="market purchase")
            ledger.transfer(buyer, MARKET, Asset.COIN, qty * price, tick=world.tick, reason="pay")
            _add(_rec(world.npcs[buyer]).bought, good, qty)
    for seller, qty in sorted(sold.items()):
        if qty:
            value = qty * price
            tax = int(value * world.config.town.market_tax)
            ledger.transfer(MARKET, seller, Asset.COIN, value, tick=world.tick, reason="proceeds")
            ledger.transfer(seller, TOWN, Asset.COIN, tax, tick=world.tick, reason="market tax")
            tax_total += tax
            _add(_rec(world.npcs[seller]).sold, good, qty)
    for buyer, bid in bids:
        short = bid - bought.get(buyer, 0)
        if short:
            _add(_rec(world.npcs[buyer]).unfilled, good, short)

    return MarketReport(
        good=good,
        price=price,
        supply=supply,
        demand=demand,
        traded=traded,
        unfilled=demand - traded,
        unaffordable=unaffordable,
        tax=tax_total,
        put_by=put_by,
        heeded=tuple(sorted(heeded)),
    )


def price_signal(
    supply: int,
    demand: int,
    produced: int,
    consumed: int,
    target_cover: float,
    stock_weight: float,
) -> float:
    """-1 (glut) .. +1 (scarcity). Zero when production matches consumption and the stock on
    offer covers ``target_cover`` days of demand."""
    flow = (consumed - produced) / max(consumed, produced, 1)
    if demand:
        stock = max(-1.0, (target_cover - supply / demand) / target_cover)
    else:
        stock = -1.0 if supply else 0.0
    return max(-1.0, min(1.0, flow + stock_weight * stock))


def in_yards(world: World, good: Asset) -> int:
    """Units that trading houses hold here. 0 outside a realm."""
    houses = world.config.traders or ()
    return sum(world.ledger.balance(trader_account(h), good) for h in houses)


def _update_prices(
    world: World,
    reports: dict[Asset, MarketReport],
    produced: Mapping[Asset, int],
    consumed: Mapping[Asset, int],
) -> None:
    mc = world.config.market
    alpha = mc.price_adjustment
    for good, r in reports.items():
        signal = price_signal(
            # What trading houses have waiting is on offer too.
            r.supply + in_yards(world, good),
            r.demand,
            # What came or went by road counts like making or using it, so a town fed by its
            # neighbours isn't priced as if it were starving.
            produced.get(good, 0) + world.came_in[good],
            consumed.get(good, 0) + world.went_out[good],
            mc.target_cover_days,
            mc.stock_weight,
        )
        if not signal:
            continue
        gc = world.config.goods[good]
        new = world.prices[good] * (1 + alpha * signal)
        world.prices[good] = round(
            min(max(new, gc.base_price * gc.price_floor), gc.base_price * gc.price_ceiling), 9
        )


def _rec(npc: NPC):
    """Today's record for the NPC (appended earlier in the tick by its daily rules)."""
    return npc.history[-1]


def _add(counter: dict[Asset, int], good: Asset, qty: int) -> None:
    counter[good] = counter.get(good, 0) + qty

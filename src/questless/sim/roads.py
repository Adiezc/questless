# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""One town's side of trade with other towns.

A trading house runs one road (``questless.realm``) and has a wagon yard at each end, with an
account in each town's ledger. In the morning its wagons unload and it offers the goods to
townsfolk who are short; then it buys what people have to spare and sends it off. It trades at the
day's market price and pays the market tax, like a player.

Both steps are actions in the town's log, so a town can be replayed and its quests checked from its
own log. Only the realm takes them, because it makes sure that what arrives has left another town.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING

from questless.sim.alloc import allocate, ration, split
from questless.sim.entities import TOWN, Role, trader_account
from questless.sim.ledger import Asset
from questless.sim.market import asks, bids
from questless.sim.quiet import FOLK

if TYPE_CHECKING:
    from questless.sim.world import World

ROAD_ACTIONS = frozenset(
    {
        "wagon_in",
        "wagon_out",
        "fund",
        "set_off",
        "arrive",
        "job_news",
        "fall_quiet",
        "wake",
        "pass_power",
    }
)


def unload(world: World, house: str, load: Mapping[str, int]) -> dict[Asset, int]:
    """Take in ``load`` and sell townsfolk what they're short of. Returns the units sold."""
    me = trader_account(house)
    for name, qty in sorted(load.items()):
        world.ledger.arrive(me, Asset(name), qty, tick=world.tick, reason="by road")
        if name != Asset.COIN:
            world.landed[Asset(name)] += qty
    sold: dict[Asset, int] = {}
    for good in world.goods:
        if held := world.ledger.balance(me, good):
            sold[good] = _sell(world, me, good, held)
    return sold


def load_up(
    world: World, house: str, buy: Mapping[str, int], coin: int, pay: int
) -> dict[str, int]:
    """Buy, pay the town's haulers, and send off what was bought with up to ``coin`` coin."""
    me = trader_account(house)
    load = {}
    for name, qty in sorted(buy.items()):
        if bought := _buy(world, me, Asset(name), qty):
            load[name] = bought
    _pay_haulers(world, me, pay)
    if coin := min(coin, world.ledger.balance(me, Asset.COIN)):
        load[str(Asset.COIN)] = coin
    for name, qty in load.items():
        world.ledger.leave(me, Asset(name), qty, tick=world.tick, reason="by road")
    return load


def settle_fund(world: World, coin: int) -> None:
    """Coin from the realm's common fund to the town's treasury, or to the fund if below 0."""
    if coin > 0:
        world.ledger.arrive(TOWN, Asset.COIN, coin, tick=world.tick, reason="common fund")
    else:
        world.ledger.leave(TOWN, Asset.COIN, -coin, tick=world.tick, reason="common fund")


def set_off(world: World, who: str, load: Mapping[str, int]) -> None:
    """A traveller leaves town with ``load`` of what they hold."""
    for name, qty in sorted(load.items()):
        world.ledger.leave(who, Asset(name), qty, tick=world.tick, reason="travel")


def arrive(world: World, who: str, load: Mapping[str, int]) -> None:
    for name, qty in sorted(load.items()):
        world.ledger.arrive(who, Asset(name), qty, tick=world.tick, reason="travel")


def _sell(world: World, me: str, good: Asset, held: int) -> int:
    price = world.unit_price(good)
    wanted = bids(world, good, price)
    units = min(held, sum(q for _, q in wanted))
    for buyer, qty in sorted(ration(units, wanted, world.rng.stream(me)).items()):
        _trade(world, me, buyer, good, qty, price)
    world.came_in[good] += units
    return units


def _buy(world: World, me: str, good: Asset, qty: int) -> int:
    price = world.unit_price(good)
    offers = asks(world, good)
    units = min(
        qty, world.ledger.balance(me, Asset.COIN) // price, sum(units for _, units in offers)
    )
    for seller, n in sorted(allocate(units, offers, world.rng.stream(me)).items()):
        _trade(world, seller, me, good, n, price)
        if n and seller in world.npcs and (days := world.npcs[seller].history):
            # Producers pace themselves by recent sales, and this is one.
            days[-1].sold[good] = days[-1].sold.get(good, 0) + n
    world.went_out[good] += units
    return units


def _trade(world: World, seller: str, buyer: str, good: Asset, qty: int, price: int) -> None:
    move, value = world.ledger.transfer, qty * price
    move(seller, buyer, good, qty, tick=world.tick, reason="road trade")
    move(buyer, seller, Asset.COIN, value, tick=world.tick, reason="road trade")
    tax = int(value * world.config.town.market_tax)
    move(seller, TOWN, Asset.COIN, tax, tick=world.tick, reason="market tax")


def _pay_haulers(world: World, me: str, pay: int) -> None:
    """The house's profit goes to the people who haul, or the town where nobody does."""
    pay = min(pay, world.ledger.balance(me, Asset.COIN))
    if world.quiet is not None:
        haulers = [(FOLK, 1)]
    else:
        haulers = [(n.account, 1) for n in world.npcs_by_role(Role.HAULER)] or [(TOWN, 1)]
    for account, coin in sorted(split(pay, haulers, world.rng.stream(me)).items()):
        world.ledger.transfer(me, account, Asset.COIN, coin, tick=world.tick, reason="road wages")

# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""Pirate crews: an institution whose duty, ``raids``, is to rob goods on their way to market.

Each member of the crew who was paid last night can stop ``reach`` units a day, spread over whatever
is on the road. The town's guards save some of that: less when they're hungry, and none if they have
no usable weapon. Owners may buy their goods back for ``ransom`` of what they're worth, but keep
their usual reserve (``thrift``) whatever happens. What they can't afford is sold outside the town,
for as much as traders there can pay, which is often nothing.

A crew keeps its founder's stake and shares out everything it takes beyond that every night. If the
road is too well guarded to cover its wages it fails like any other institution. Nobody is asked to
rescue it.
"""

from __future__ import annotations

import math
from collections import Counter
from typing import TYPE_CHECKING

from questless.sim import institutions as kit
from questless.sim.alloc import allocate, split
from questless.sim.behaviour import productivity
from questless.sim.entities import OUTSIDE, Role
from questless.sim.ledger import Asset

if TYPE_CHECKING:
    from questless.sim.institutions import Institution
    from questless.sim.world import World

ROB, SPARE = "rob", "spare"


def crews(world: World) -> list[Institution]:
    """Crews that will be out today."""
    insts = sorted(world.institutions.items())
    return [i for _, i in insts if i.charter.raids and i.is_open and i.working]


def guarded(world: World) -> int:
    """Units a day the guards keep safe between them. One with no usable weapon saves none."""
    usable = world.config.needs.equipment_threshold
    armed = [
        guard
        for guard in world.npcs_by_role(Role.GUARD)
        if world.config.professions[guard.profession].equipment is None
        or guard.tool_condition >= usable
    ]
    return int(world.config.law.watch * sum(productivity(world, guard) for guard in armed))


def raid(world: World, arrived: dict[tuple[str, Asset], int]) -> dict[Asset, int]:
    """Rob what came down the road today: ``arrived`` is units by owner and good. Returns the units
    that never reached the market."""
    lost: Counter[Asset] = Counter()
    out = crews(world)
    if not out:
        return {}
    watch = guarded(world)
    left = dict(arrived)
    for crew in out:
        terms = crew.charter.raids
        assert terms is not None
        reach = terms.reach * crew.working
        stopped = min(watch, reach)
        watch -= stopped
        crew.today["raids_stopped"] += stopped
        if reach == stopped:
            _tell(world, crew)
            continue
        spared = _spared(crew, {good for (_, good), qty in left.items() if qty})
        # Nobody robs their own shipmates.
        marks = [
            (f"{owner}|{good}", qty)
            for (owner, good), qty in left.items()
            if qty and owner not in crew.staff and good not in spared
        ]
        taken = allocate(reach - stopped, marks, world.rng.stream("raids"))
        for key, qty in sorted(taken.items()):
            if qty:
                owner, name = key.split("|")
                left[owner, Asset(name)] -= qty
                lost[Asset(name)] += _settle(world, crew, owner, Asset(name), qty, terms.ransom)
        _tell(world, crew)
    return {good: qty for good, qty in sorted(lost.items()) if qty}


def _spared(crew: Institution, goods: set[Asset]) -> set[Asset]:
    """Goods the player told the crew to leave alone. Robbing on their word counts as work too."""
    spared = set()
    for good in sorted(goods):
        decision = kit.decision_on(crew, f"raid:{good}")
        if crew.desk and decision:
            crew.desk.done += 1
            if decision.choice == SPARE:
                spared.add(good)
    return spared


def _settle(
    world: World, crew: Institution, owner: str, good: Asset, qty: int, ransom: float
) -> int:
    """The owner buys back what they can, and the rest goes. Returns the units lost."""
    price = world.unit_price(good)
    each = price * ransom
    held = kit.coin_of(world, owner)
    purse = held - math.ceil(world.npcs[owner].traits.thrift * held)  # they keep a reserve
    freed = min(qty, int(purse / each)) if each else 0
    paid = min(math.ceil(freed * each), purse)
    kit.pay(world, owner, crew.account, paid, "ransom")
    gone = qty - freed
    world.ledger.transfer(owner, OUTSIDE, good, gone, tick=world.tick, reason="robbed")
    sold = min(gone * price, kit.coin_of(world, OUTSIDE))
    kit.pay(world, OUTSIDE, crew.account, sold, "loot sold")
    crew.today["ransoms"] += paid
    crew.today["loot"] += gone
    crew.today["income"] += paid + sold
    return gone


def share_out(world: World, crew: Institution) -> None:
    """At night: everything beyond the founder's stake, in equal shares, to those who were paid."""
    if crew.charter.raids is None or not crew.working:
        return
    spare = min(kit.own_money(world, crew) - crew.doubtful, kit.free_cash(world, crew))
    hands = [(npc_id, 1) for npc_id in crew.staff[: crew.working]]
    coin = max(spare - crew.charter.treasury, 0)
    for npc_id, share in sorted(split(coin, hands, world.rng.stream("raids")).items()):
        kit.pay(world, crew.account, npc_id, share, "share of the spoils")


def _tell(world: World, crew: Institution) -> None:
    """News when raids start or stop working, not every day."""
    recent = [b for s in world.stats[-kit.WEEK :] if (b := s.institutions.get(crew.id))]
    took = crew.today["loot"] or crew.today["ransoms"]
    before = any(b.loot or b.ransoms for b in recent)
    if took and not before:
        facts = {"units": crew.today["loot"], "coin": crew.today["ransoms"]}
        kit.tell(world, crew, "raided", **facts)
    elif crew.today["raids_stopped"] and not took and recent:
        last = recent[-1]
        if last.loot or last.ransoms:
            kit.tell(world, crew, "raid_stopped", units=crew.today["raids_stopped"])

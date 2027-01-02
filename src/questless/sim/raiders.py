# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""Pirate crews: an institution whose duty, ``raids``, is to rob goods on their way to market.

Each member of the crew who was paid last night can stop ``reach`` units a day, spread over whatever
is on the road. The town's guards save some of that: less when they're hungry, and none if they have
no usable weapon. Owners may buy their goods back for ``ransom`` of what they're worth, but keep
their usual reserve (``thrift``) whatever happens. What they can't afford is sold outside the town,
for as much as traders there can pay, which is often nothing.

A crew has no other duties: people's savings, premiums or loans would end up among the spoils. It
keeps its founder's stake and shares out everything it takes beyond that every night. If the
road is too well guarded to cover its wages it fails like any other institution. Nobody is asked to
rescue it.
"""

from __future__ import annotations

import math
from collections import Counter
from typing import TYPE_CHECKING

from questless.contracts import truces
from questless.sim import institutions as kit
from questless.sim.alloc import allocate, split
from questless.sim.behaviour import productivity
from questless.sim.entities import OUTSIDE, TOWN, Role
from questless.sim.ledger import Asset

if TYPE_CHECKING:
    from questless.contracts.guarding import Escort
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


def raid(
    world: World, arrived: dict[tuple[str, Asset], int], escort: Escort | None = None
) -> tuple[dict[Asset, int], dict[str, dict[Asset, int]]]:
    """Rob what came down the road today: ``arrived`` is units by owner and good, and ``escort``
    the players on guard. Returns the units that never reached the market, and
    what each crew got hold of, bought back or not. A crew at peace takes its toll instead."""
    peace = truces.at_peace(world) if world.talks else {}
    for crew_id, talks in sorted(peace.items()):
        if world.institutions[crew_id].is_open:
            truces.keep(world, world.institutions[crew_id], talks, arrived)
    out = [c for c in crews(world) if c.id not in peace]
    if not out:
        return {}, {}
    rng = world.rng.stream("raids")
    strength = {c.id: c.charter.raids.reach * c.working for c in out if c.charter.raids}
    most = world.config.law.max_reach
    if sum(strength.values()) > most:  # the road has room for only so many raids
        strength = allocate(most, sorted(strength.items()), rng)
    watch = allocate(guarded(world), sorted(strength.items()), rng)  # guards face every crew
    keeps = {owner: reserve(world, owner) for owner in sorted({owner for owner, _ in arrived})}
    left = dict(arrived)
    lost: Counter[Asset] = Counter()
    held_up: dict[str, Counter[Asset]] = {}
    for crew in out:
        # Nobody robs their own shipmates.
        marks = {k: qty for k, qty in left.items() if qty and k[0] not in crew.staff}
        saved = min(strength[crew.id], sum(marks.values()), watch.get(crew.id, 0))
        spared: set[Asset] = set()
        if saved < min(strength[crew.id], sum(marks.values())):
            spared = _spared(crew, {good for _, good in marks})
            marks = {k: qty for k, qty in marks.items() if k[1] not in spared}
        tried = min(strength[crew.id], sum(marks.values()))
        saved = min(saved, tried)
        crew.today["raids_stopped"] += saved
        wanted = [(f"{owner}|{good}", qty) for (owner, good), qty in marks.items()]
        taken = allocate(tried - saved, wanted, rng)
        goods = {k: Asset(k.split("|")[1]) for k in taken}
        safe_now = escort.hold(crew, goods, taken) if escort else {}
        for key, qty in sorted(taken.items()):
            owner, name = key.split("|")
            left[owner, Asset(name)] -= safe_now.get(key, 0)  # nor can the next crew have these
            qty -= safe_now.get(key, 0)
            if qty:
                left[owner, Asset(name)] -= qty
                held_up.setdefault(crew.id, Counter())[Asset(name)] += qty
                lost[Asset(name)] += _settle(world, crew, owner, Asset(name), qty, keeps[owner])
        if saved and crew is not out[-1]:  # what the guards saved, the next crew can't have
            names = {f"{owner}|{good}": (owner, good) for owner, good in marks}
            safe = [(name, left[key]) for name, key in names.items() if left[key]]
            for name, qty in sorted(allocate(saved, safe, rng).items()):
                left[names[name]] -= qty
        _tell(world, crew, *((0, 0) if spared else (saved, sum(safe_now.values()))))
    robbed = {good: qty for good, qty in sorted(lost.items()) if qty}
    return robbed, {crew: dict(sorted(units.items())) for crew, units in held_up.items()}


def reserve(world: World, owner: str) -> int:
    """Coin an owner won't part with today, however many crews are about."""
    return math.ceil(world.npcs[owner].traits.thrift * kit.coin_of(world, owner))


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


def _settle(world: World, crew: Institution, owner: str, good: Asset, qty: int, keeps: int) -> int:
    """The owner buys back what they can, and the rest goes. Returns the units lost."""
    assert crew.charter.raids is not None
    price = world.unit_price(good)
    each = price * crew.charter.raids.ransom
    purse = max(kit.coin_of(world, owner) - keeps, 0)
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
    """At night: everything beyond the founder's stake, in equal shares, to those who were paid. If
    nobody was, the day's takings go to the town, or closing the crew would hand them to whoever
    founded it."""
    if crew.charter.raids is None:
        return
    if not crew.working:
        if crew.founder == TOWN:  # it isn't anybody's to profit from
            return
        spare = max(kit.cash(world, crew) - crew.charter.treasury, 0)
        kit.pay(world, crew.account, TOWN, min(spare, crew.today["income"]), "loot nobody shared")
        return
    hands = [(npc_id, 1) for npc_id in crew.staff[: crew.working]]
    coin = max(kit.cash(world, crew) - crew.charter.treasury, 0)
    for npc_id, share in sorted(split(coin, hands, world.rng.stream("raids")).items()):
        kit.pay(world, crew.account, npc_id, share, "share of the spoils")


def _tell(world: World, crew: Institution, saved: int, kept: int) -> None:
    """News when raids start or stop working, not every day. ``saved`` is what the town's guards
    kept from them today, and ``kept`` what players did."""
    recent = [b for s in world.stats[-kit.WEEK :] if (b := s.institutions.get(crew.id))]
    took = crew.today["loot"] or crew.today["ransoms"]
    if took and not any(b.loot or b.ransoms for b in recent):
        facts = {"units": crew.today["loot"], "coin": crew.today["ransoms"]}
        kit.tell(world, crew, "raided", **facts)
    elif (saved or kept) and not took and recent and (recent[-1].loot or recent[-1].ransoms):
        if kept:
            kit.tell(world, crew, "raid_beaten", units=saved, kept=kept)
        else:
            kit.tell(world, crew, "raid_stopped", units=saved)

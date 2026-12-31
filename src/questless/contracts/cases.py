# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""Investigation quests: find out who stole.

In a world with ``[theft]``, a guild whose members keep being robbed pays somebody to find who did
the latest. For people without a guild, the town pays. Everybody who went hungry that day is a
suspect, unless they are being watched. Whoever takes the job may follow one lead a day. Each gives
one true fact about the thief, and the facts about every suspect are known, so each lead rules
people out. Which lead rules out most depends on who the suspects are.

Every lead followed takes a share off the pay, and naming the wrong person ends the job without any.
So the question is how sure is sure enough. A job is posted only when all the leads together leave
one suspect, so it can always be settled.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from questless.contracts.causes import theft_chain
from questless.contracts.model import Contract, ContractKind, Offer, Status
from questless.contracts.paying import decision, pay_out, payer
from questless.contracts.provenance import measure
from questless.sim import players
from questless.sim.entities import NPC, TOWN, guild_account
from questless.sim.theft import Stolen, went_hungry

if TYPE_CHECKING:
    from questless.quests import InvestigateTerms
    from questless.sim.world import World

# What can be asked about, and what the answer means.
LEADS = {
    "trade": "their trade",
    "hunger": "days in a row without enough to eat, by that night",
    "market": "days of the last seven on which they bought food",
    "tools": "whether their working gear is good, worn out, or none",
    "name": "the first letter of their name",
}
MARKET_DAYS = 7


@dataclass(slots=True)
class Case:
    """What lies behind one job. Only ``people`` is for the player to see."""

    culprit: str
    people: dict[str, dict[str, Any]]  # the suspects, and what each lead would say of them
    asked_on: int = -1  # the last day a lead was followed


# --- posting --------------------------------------------------------------------------------------


def offers(world: World) -> list[Offer]:
    terms, crime = _terms(world), world.crime
    if terms is None or crime is None or not crime.tonight:
        return []
    # Whoever is being watched can't have done it.
    hungry = [
        n for n in world.npcs_in_order() if went_hungry(world, n) and n.id not in crime.caught
    ]
    people = {n.id: facts(world, n) for n in hungry}
    if len(people) < terms.suspects:
        return []
    out: dict[str, Offer] = {}  # one for each guild that was robbed, and for the town
    for theft, thief in crime.tonight:
        same = [p for p, known in people.items() if known == people[thief]]
        if theft.speaks_for in out or len(same) > 1:
            continue
        offer = _offer(world, theft, terms)
        if offer is not None:
            offer.case = Case(thief, people)
            offer.progress = {"leads": {}, "suspects": len(people)}
            out[theft.speaks_for] = offer
    return list(out.values())


def _terms(world: World) -> InvestigateTerms | None:
    quests = world.config.quests
    return quests.investigate if quests else None


def facts(world: World, npc: NPC) -> dict[str, Any]:
    pc = world.config.professions[npc.profession]
    staple = world.config.needs.staple
    worn = npc.tool_condition < world.config.needs.equipment_threshold
    return {
        "trade": str(npc.profession),
        "hunger": npc.hunger,
        "market": sum(1 for r in list(npc.history)[-MARKET_DAYS:] if r.bought.get(staple)),
        "tools": "none" if pc.equipment is None else "worn out" if worn else "good",
        "name": npc.name[:1],
    }


def _offer(world: World, theft: Stolen, terms: InvestigateTerms) -> Offer | None:
    times = int(measure(world, ("thefts", theft.speaks_for, terms.days), world.tick))
    if times < terms.thefts:
        return None
    guild = next((g for g in world.guilds.values() if g.account == theft.speaks_for), None)
    funder, cap = payer(world, guild, terms.coin)
    reward = min(terms.coin, cap)
    paid = decision(world, funder, cap, reward)
    victim, good = world.npcs[theft.victim], str(theft.good).replace("_", " ")
    who = world.config.labels.hungry
    whom = f"the {guild.name}'s people" if guild is not None else "people without a guild"
    again = f", the {_nth(times)} theft from {whom} in {terms.days} days"
    again = again if times > 1 else ""
    return Offer(
        kind=ContractKind.INVESTIGATE,
        requester=guild_account(guild.id) if guild is not None else TOWN,
        funder=funder,
        good=theft.good,
        qty=theft.qty,
        beneficiaries={theft.victim: theft.qty},
        reward=reward,
        rep_reward=10 if guild is not None else 5,
        chain=theft_chain(world, theft, terms.days, terms.thefts, paid),
        reason=(
            f"Somebody took {theft.qty} {good} from {victim.name} in the night"
            f"{again}. Find out which of those who went {who} did it."
        ),
    )


def _nth(n: int) -> str:
    ending = "th" if n % 100 in (11, 12, 13) else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{ending}"


# --- following leads ------------------------------------------------------------------------------


def look_into(world: World, c: Contract, lead: str) -> Any:
    """Follow one lead. Raises ``ValueError``, before anything changes, if that can't be done."""
    case = _case(world, c)
    if lead not in LEADS:
        raise ValueError(f"lead must be one of: {', '.join(LEADS)}")
    if lead in c.progress["leads"]:
        raise ValueError(f"you know that already: {c.progress['leads'][lead]}")
    if case.asked_on == world.tick:
        raise ValueError("one lead a day: try again tomorrow")
    case.asked_on = world.tick
    found = case.people[case.culprit][lead]
    c.progress["leads"][lead] = found
    c.progress["suspects"] = len(suspects(world, c))
    return found


def suspects(world: World, c: Contract) -> dict[str, dict[str, Any]]:
    """Everybody whom the leads followed so far haven't ruled out, and what is known of them."""
    known: Mapping[str, Any] = c.progress["leads"]
    people = _case(world, c).people
    return {p: f for p, f in people.items() if all(f[k] == v for k, v in known.items())}


def _case(world: World, c: Contract) -> Case:
    if world.crime is None or c.id not in world.crime.cases:
        raise ValueError(f"{c.id} is closed")
    return world.crime.cases[c.id]


def pay_now(world: World, c: Contract) -> int:
    """What naming the right person would pay today."""
    terms = _terms(world)
    assert terms is not None  # or there would be no such job
    return round(c.reward * (1 - terms.fade * len(c.progress["leads"])))


# --- how it ends ----------------------------------------------------------------------------------


def accuse(world: World, c: Contract, npc_id: str) -> bool:
    """Name somebody, once. Returns whether it was them."""
    from questless.contracts.engine import ContractTickReport, adjust_reputation, outcome_snapshot

    case = _case(world, c)
    if npc_id not in case.people:
        raise ValueError(f"{npc_id!r} isn't a suspect")
    assert world.crime is not None
    del world.crime.cases[c.id]
    if npc_id != case.culprit:
        c.outcome = {"accused": npc_id}
        world.contracts._close(world, c, Status.EXPIRED, ContractTickReport())
        return False
    pay = pay_now(world, c)
    pay_out(world, c, pay)
    c.status, c.closed_tick = Status.FULFILLED, world.tick
    c.outcome = {
        "before": outcome_snapshot(world, c),
        "after": None,
        "named": npc_id,
        "paid": pay,
    }
    world.crime.caught[npc_id] = world.tick
    adjust_reputation(world, c, c.rep_reward)
    players.delivered(world, c.accepted_by or "")
    return True

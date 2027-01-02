# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""Posts: a player holds a job at an institution and makes its decisions.

A judge rules on cases, a lender turns loans down, a teacher picks students, an insurer chooses
whom to cover, an editor decides what to print and a pirate what to leave alone. ``agenda`` lists
what is waiting today, with the facts and what the usual rule would do. The player's decisions stay
inside the charter, so holding a post gives no power the institution didn't already have.

The member of staff whose seat the player took stays on as a deputy. On a day when none of the
player's decisions was carried out, the deputy did the work by the usual rule and keeps the day's
wage. So a player who takes a seat and never turns up changes nothing, and can't be paid for being
away.

Nobody rules on a case they have a stake in: one brought by an institution they founded, or one
that owes them coin for a rescue. The deputy hears those.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from questless.contracts import truces
from questless.sim import institutions as kit
from questless.sim import press, raiders
from questless.sim.institutions import Decision, Desk, Institution, LoanStatus
from questless.sim.ledger import Asset

if TYPE_CHECKING:
    from questless.sim.world import World

LEND, REFUSE = "lend", "refuse"
COVER = "cover"
ADMIT, TURN_AWAY = "admit", "turn_away"
RULE = "rule"


@dataclass(frozen=True)
class Question:
    """Something waiting for whoever holds the post."""

    id: str  # "case:bank-0004", "loan:npc-0012", "loan:others" or "place:npc-0007"
    kind: str  # "case", "loan", "place", "cover", "story" or "raid"
    person: str | None  # NPC id; None for "loan:others" and stories
    choices: tuple[str, ...]
    usual: dict[str, Any]  # what happens if the player leaves it to the deputy
    facts: dict[str, Any]
    barred: str | None = None  # why this player may not decide it


def held_by(world: World, holder: str) -> Institution | None:
    """The institution where ``holder`` has a post, if any."""
    insts = world.institutions.values()
    return next((i for i in insts if i.desk is not None and i.desk.holder == holder), None)


def take(world: World, inst: Institution, holder: str) -> None:
    inst.desk = Desk(holder)
    kit.tell(world, inst, "post_taken", holder=holder, title=inst.charter.staff.title)


def leave(world: World, inst: Institution) -> None:
    if inst.desk is not None:
        holder = inst.desk.holder
        inst.desk = None
        kit.tell(world, inst, "post_left", holder=holder, title=inst.charter.staff.title)


def agenda(world: World, inst: Institution) -> list[Question]:
    """What is waiting at ``inst`` today: cases first, then loans, then places. It's read from the
    state of the world now, so someone may still change their mind before the day is over."""
    kinds = (_cases, _loans, _places, _cover, _stories, _raids)
    return [q for waiting in kinds for q in waiting(world, inst)]


def _cases(world: World, court: Institution) -> list[Question]:
    """Cases already waiting, then loans that will be overdue tonight unless they're paid first.
    Most cases are filed and heard the same evening, so without those a judge would miss them."""
    terms = court.charter.hearings
    if terms is None:
        return []
    waiting = [(lender, loan) for _, _, lender, loan in kit.docket(world, court)]
    coming = [
        (lender, loan)
        for lender in world.institutions.values()
        for loan in lender.loans.values()
        if lender is not court
        and world.tick >= loan.due
        and loan.status in (LoanStatus.RUNNING, LoanStatus.OVERDUE)
    ]
    coming.sort(key=lambda case: (case[1].due, case[1].id))
    out = []
    for filed, (lender, loan) in [*((True, c) for c in waiting), *((False, c) for c in coming)]:
        held = kit.coin_of(world, loan.borrower)
        out.append(
            Question(
                id=f"case:{loan.id}",
                kind="case",
                person=loan.borrower,
                choices=(RULE,),
                usual={"choice": RULE, "pay_now": loan.owed, "days": terms.order_days},
                facts={
                    "lender": lender.id,
                    "owed": loan.owed,
                    "held": held,
                    "protects": terms.protects,
                    "could_pay_now": min(max(held - terms.protects, 0), loan.owed),
                    "days_late": world.tick - loan.due,
                    "filed": filed,  # False: it may come here tonight if it isn't paid
                },
                barred=kit.stake(court, lender),
            )
        )
    return out


def _loans(world: World, inst: Institution) -> list[Question]:
    terms = inst.charter.loans
    if terms is None or not kit.may_lend(world, inst):
        return []
    in_debt = kit.debtors(world)
    promised = 0
    out = []
    for npc in world.npcs_in_order():
        if npc.id in in_debt or not (short := kit.short_of(world, npc.id)):
            continue
        if not kit.can_lend(world, inst, terms, npc.id, short, promised):
            continue
        promised += short
        out.append(
            Question(
                id=f"loan:{npc.id}",
                kind="loan",
                person=npc.id,
                choices=(LEND, REFUSE),
                usual={"choice": LEND},
                facts={
                    "asks_for": short,
                    "holds": kit.coin_of(world, npc.id),
                    "earns_a_day": round(kit.recent_income(world, npc), 2),
                    "job": str(npc.profession),
                },
            )
        )
    # Loans are made later in the day, when others may be short too.
    out.append(Question("loan:others", "loan", None, (LEND, REFUSE), {"choice": LEND}, {}))
    return out


def _places(world: World, inst: Institution) -> list[Question]:
    terms = inst.charter.courses
    if terms is None:
        return []
    staying = sum(s.days_left > 1 for s in inst.students.values())
    free = terms.places * len(inst.staff) - staying
    if free <= 0:
        return []
    wanting = kit.applicants(world, inst)
    return [
        Question(
            id=f"place:{npc_id}",
            kind="place",
            person=npc_id,
            choices=(ADMIT, TURN_AWAY),
            usual={"choice": ADMIT if rank < free else TURN_AWAY},
            facts={
                "skill": world.npcs[npc_id].traits.skill,
                "job": str(world.npcs[npc_id].profession),
                "expected_gain": int(worth),
                "holds": kit.coin_of(world, npc_id),
            },
        )
        for rank, (worth, npc_id) in enumerate(wanting[: 3 * free])
    ]


def _cover(world: World, inst: Institution) -> list[Question]:
    terms = inst.charter.cover
    if terms is None:
        return []
    return [
        Question(
            id=f"cover:{npc_id}",
            kind="cover",
            person=npc_id,
            choices=(COVER, REFUSE),
            usual={"choice": COVER},
            facts={
                "job": str(world.npcs[npc_id].profession),
                "idle_share": round(kit.risk(world.npcs[npc_id]), 2),
                "holds": kit.coin_of(world, npc_id),
                "premium": terms.premium,
                "pays": terms.pays,
            },
        )
        for npc_id in inst.applied
    ]


def _stories(world: World, inst: Institution) -> list[Question]:
    """Checked rumours that would be printed tonight. An editor can hold one back for a day at a
    time, but can't print anything the paper didn't find."""
    return [
        Question(
            id=f"story:{i}",
            kind="story",
            person=None,
            choices=(press.PRINT, press.HOLD),
            usual={"choice": press.PRINT},
            facts={
                "good": press.named(story),
                "rumour": rumour.name,
                "running_short": story.short,
                "made_a_day": story.made,
                "over_days": story.days,
                "usual_a_day": story.usual,
                "ends_in_days": rumour.end - world.tick,
            },
        )
        for i, rumour in press.rumours(world).items()
        if (story := inst.stories.get(i)) and story.short is not None and story.printed is None
    ]


def _raids(world: World, inst: Institution) -> list[Question]:
    """What is waiting to come down the road. The captain can have a good left alone for the day."""
    terms = inst.charter.raids
    if terms is None or not inst.working or inst.id in truces.at_peace(world):
        return []
    waiting: Counter[Asset] = Counter()
    for npc in world.npcs_in_order():
        if npc.site_account != npc.account:
            for good in world.config.professions[npc.profession].output:
                waiting[good] += world.ledger.balance(npc.site_account, good)
    return [
        Question(
            id=f"raid:{good}",
            kind="raid",
            person=None,
            choices=(raiders.ROB, raiders.SPARE),
            usual={"choice": raiders.ROB},
            facts={
                "waiting_now": units,
                "price": world.unit_price(good),
                "ransom": terms.ransom,
                "crew_can_stop": min(terms.reach * inst.working, world.config.law.max_reach),
                "guards_can_save": raiders.guarded(world),
            },
        )
        for good, units in sorted(waiting.items())
    ]


def decide(inst: Institution, question: Question, decision: Decision) -> None:
    """Record it. Callers check it's allowed; the day's work carries it out."""
    assert inst.desk is not None
    inst.desk.decisions[question.id] = decision

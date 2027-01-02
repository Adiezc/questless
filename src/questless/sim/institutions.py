# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""The institution kit: banks, courts, universities and mixtures of them, run from a charter
(``questless.charter``). Off unless a scenario has ``[institutions]`` or a player founds one.

Every institution has one ledger account and keeps books on what it owes. Its *own money* is
cash plus loans still owed to it (without their fees), minus savings and minus tuition for days
not yet taught. The charter is enforced here, not left to good behaviour:

- Wages and tax come only out of its own money, never out of savings or untaught tuition. Only
  loans that go bad can eat into what customers are owed (``check`` proves it every day).
- Lending stops at ``keep_share`` of savings and never touches untaught tuition.
- An institution that misses wages or a withdrawal, or owes more than it has, for
  ``grace_days`` in a row fails. What is left is paid out in the charter's order, and its loans
  are still collected for the people it owes.

The day, in order: people take savings out (before relief), borrowers borrow (before the market),
then after dues: grants, repayments, wages, rulings, teaching, saving, tax. An institution whose
staff weren't paid does no work that day.

They depend on each other. A bank without a court can only write off a borrower who holds back
coin; a court without a grant or enough costs awarded can't pay its judge; a graduate produces
more; and when savers see a bank in trouble they all want their money at once.
"""

from __future__ import annotations

import math
from collections import Counter
from dataclasses import asdict, dataclass, field, replace
from enum import StrEnum
from typing import TYPE_CHECKING, Any

from questless.charter import FOUNDER_GETS, MEMBERS, SAVERS, Charter, Cover, Loans
from questless.contracts.provenance import Evidence, measure
from questless.sim.alloc import allocate, split
from questless.sim.entities import NPC, TOWN, DailyRecord, Role, institution_account
from questless.sim.guilds import loan_target, working_capital
from questless.sim.ledger import Asset
from questless.sim.mobility import expected_income, realised_income

if TYPE_CHECKING:
    from questless.sim.press import Story
    from questless.sim.world import World

INCOME_WINDOW = 30  # days of income a would-be student looks back on
WHY_WINDOW = 60  # days before a failure that its explanation covers
WEEK = 7  # days a member's work is judged over, and between premiums
CLAIM_DAYS = 10  # days of claims at the recent rate an insurer should be able to cover
GRANT_WINDOW = 10  # days of grants that show what the town is really paying
MONTH = 30  # days of wages an institution on its feet should be able to cover


class Standing(StrEnum):
    OPEN = "open"
    WINDING_UP = "winding_up"  # failed or closed; still collecting loans to pay people back
    CLOSED = "closed"


class LoanStatus(StrEnum):
    RUNNING = "running"
    OVERDUE = "overdue"
    IN_COURT = "in_court"
    ORDERED = "ordered"  # a court set a last date to pay the rest from earnings


@dataclass
class Loan:
    id: str
    borrower: str
    principal: int  # coin lent and not yet repaid; repayments cover this before the fee
    fee: int
    due: int  # tick
    status: LoanStatus = LoanStatus.RUNNING
    court: str | None = None

    @property
    def owed(self) -> int:
        return self.principal + self.fee


@dataclass
class Student:
    tuition: int
    days: int
    days_left: int

    @property
    def untaught(self) -> int:
        """Tuition for days not yet taught: still the student's money."""
        return math.ceil(self.tuition * self.days_left / self.days)


@dataclass
class Member:
    """Someone an institution insures."""

    joined: int  # tick
    trade: str  # profession the usual amount is for
    usual: float = 0.0  # value made a day before this bad spell
    idle: bool = False  # in a bad spell now
    claimed: int = 0  # days claimed for in this bad spell
    paid_in: int = 0  # premiums
    received: int = 0  # claims paid


@dataclass
class Rescue:
    """Coin put in by someone who answered an appeal (``questless.sim.appeals``)."""

    giver: str  # ledger account
    given: int
    principal: int  # not yet paid back
    bonus: int  # thanks still to come on top, only if it recovers
    ready: int  # tick from which it may be paid back


@dataclass(frozen=True)
class Decision:
    """What a player holding a post chose (``questless.sim.posts``)."""

    choice: str
    pay_now: int = 0  # rulings only: the most to take today
    days: int = 0  # rulings only: to pay the rest before it's written off


@dataclass
class Desk:
    """A player's seat. Its decisions last one day."""

    holder: str  # ledger account
    decisions: dict[str, Decision] = field(default_factory=dict)  # by question id
    done: int = 0  # of today's decisions, how many were carried out


@dataclass(frozen=True)
class Event:
    """Something worth telling. The sentence is rendered from ``facts``, never stored."""

    tick: int
    institution: str
    kind: str
    facts: dict[str, Any]

    def render(self, names: dict[str, str]) -> str:
        facts = {k: names.get(v, v) if isinstance(v, str) else v for k, v in self.facts.items()}
        name = names.get(institution_account(self.institution), self.institution)
        return f"Day {self.tick}: " + EVENTS[self.kind].format(name=name, **facts)


EVENTS = {
    "opened": "{name} opened with {treasury} coin from {founder}.",
    "took_to_the_road": "{name} took to the road with {treasury} coin to live on.",
    "supported": "{founder} gave {name} {coin} coin.",
    "appeal": "{name} asked for {coin} coin. Without it, it expects to fail around day {by}.",
    "rescue": "{founder} put {coin} coin into {name}. It still needs {left}.",
    "repaid": "{name} paid {founder} back {coin} coin, {bonus} more than they put in.",
    "rescue_lost": "{founder} lost {coin} coin put into {name}.",
    "recovered": "{name} is back on its feet.",
    "run": "Savers lost faith in {name} and all asked for their money: {wanted} coin.",
    "refused": "{name} could pay savers only {paid} of the {wanted} coin they asked for.",
    "ruling": (
        "{name} ruled that {borrower}, who owed {lender} {owed} coin and held {held}, "
        "must pay {paid} now; {left} was left to pay from earnings."
    ),
    "ruling_by": (
        "{judge}, judging at {name}, ruled that {borrower}, who owed {lender} {owed} coin and held "
        "{held}, must pay {paid} now; {left} was left to pay, and whatever is unpaid on day "
        "{last_day} is written off."
    ),
    "post_taken": "{holder} took a seat as {title} at {name}.",
    "post_left": "{holder} gave up the seat as {title} at {name}.",
    "loan_refused": "{holder} refused {borrower} a loan of {coin} coin at {name}.",
    "turned_away": "{holder} turned {student} away from {name}.",
    "written_off": "{name} gave up on {coin} coin owed by {borrower}.",
    "joined": "{name} took on {count} new members.",
    "lapsed": "{count} members of {name} couldn't pay their premium and lost their cover.",
    "claims": "{name} owed {count} members {coin} coin for lost work, the first claims in a while.",
    "cover_refused": "{holder} refused to cover {person} at {name}.",
    "graduated": "{student} finished a course at {name}: skill {before} to {after}.",
    "failed": "{name} failed. It owed its customers {owed} coin and had {cash} in cash.",
    "closing": "{founder} closed {name}. It owed its customers {owed} coin and had {cash} in cash.",
    "printed_calm": "{name} printed that there's no shortage of {good}: {made} a day made over the "
    "last {days} days, against {usual} before the talk began.",
    "printed_short": "{name} printed that {good} really is running short: {made} a day made over "
    "the last {days} days, against {usual} before the talk began.",
    "held": "{holder} kept a story about {good} out of {name}.",
    "refunded": "{name} gave {count} members {coin} of the {due} coin in premiums it never needed.",
    "raided": "{name} began robbing the road: {units} units carried off and {coin} coin in ransom "
    "on the first day.",
    "raid_stopped": "The guards kept {name} from taking anything, and saved {units} units.",
    "raid_beaten": "{name} was kept from taking anything. The guards saved {units} units, and "
    "players on the road {kept}.",
    "truce": "{holder} brokered a truce: {name} leaves the road alone until day {until}, for a "
    "toll of {toll} coin a day.",
    "truce_over": "The truce with {name} ran its course after {days} days.",
    "truce_broken": "{name} broke the truce after {days} days: the last toll came to {paid} coin, "
    "and robbing the road would have made about {robbing}.",
    "closed": "{name} shut for good. Customers got back {repaid} coin and lost {lost}.",
}


@dataclass(frozen=True, slots=True)
class InstitutionReport:
    """One day of one institution's books, kept in ``TickStats.institutions``."""

    standing: str
    cash: int
    owed: int  # to customers: savings and untaught tuition
    lent_out: int
    own_money: int
    working: int  # staff paid, and so working, today
    wages_paid: int
    wages_unpaid: int
    grant_paid: int
    grant_missed: int
    income: int  # loan fees, tuition for days taught, court costs
    lost: int  # coin lent that will never come back
    refused: int  # coin savers asked for and didn't get
    savers: int
    borrowers: int
    students: int
    cases: int  # waiting for a ruling here
    members: int  # people insured
    copies: int  # newspapers sold today
    loot: int  # units robbed today and carried off
    ransoms: int  # coin paid today to get goods back
    raids_stopped: int  # units the guards saved today
    premiums: int
    claims_made: int  # coin claimed today
    claims_paid: int  # today, for claims made on any day
    claims_owed: int  # still owed to members tonight
    trouble_days: int  # in a row, up to and including today
    needed: int  # coin that would put it back on its feet; 0 if it's fine


@dataclass
class Institution:
    id: str
    charter: Charter
    founder: str  # ledger account
    opened: int
    standing: Standing = Standing.OPEN
    staff: list[str] = field(default_factory=list)  # NPC ids
    working: int = 0  # staff paid today, or yesterday until wages are paid
    savings: dict[str, int] = field(default_factory=dict)  # NPC id -> coin
    students: dict[str, Student] = field(default_factory=dict)
    members: dict[str, Member] = field(default_factory=dict)
    unpaid_claims: dict[str, int] = field(default_factory=dict)  # NPC id -> coin
    stories: dict[int, Story] = field(default_factory=dict)  # by rumour (press.rumours)
    refunds: dict[str, int] = field(default_factory=dict)  # winding up: premiums never needed
    applied: list[str] = field(default_factory=list)  # asked for cover, answered tonight
    turned_down: set[str] = field(default_factory=set)  # refused cover, so they don't ask again
    loans: dict[str, Loan] = field(default_factory=dict)
    refused_credit: set[str] = field(default_factory=set)  # people whose loan it lost coin on
    claims: dict[str, dict[str, int]] = field(default_factory=dict)  # winding up: who is owed
    repaid: int = 0  # winding up: coin paid to customers so far
    trouble_days: int = 0
    distrusted: bool = False  # savers are running, so it's told as news only once
    lent: int = 0  # loans made so far; numbers their ids
    lost: int = 0
    fee_carry: float = 0.0
    rescues: list[Rescue] = field(default_factory=list)  # oldest first
    careful: bool = False  # it asked for help, so no new loans until its books are sound
    appeals: int = 0  # posted so far; numbers their ids
    desk: Desk | None = None  # a player holds one of its seats
    player_decisions: int = 0  # carried out
    player_days: int = 0  # days a player has worked here
    player_pay: int = 0
    # In a shared world, the same three numbers for each player who has worked here.
    worked: dict[str, list[int]] = field(default_factory=dict)  # account -> [done, days, pay]
    gifts: int = 0  # shared worlds: coin from ``support`` by anyone but the founder
    why: tuple[Evidence, ...] = ()  # why it failed
    today: Counter[str] = field(default_factory=Counter)

    @property
    def account(self) -> str:
        return institution_account(self.id)

    @property
    def is_open(self) -> bool:
        return self.standing is Standing.OPEN

    @property
    def lent_out(self) -> int:
        return sum(loan.principal for loan in self.loans.values())

    @property
    def wage_bill(self) -> int:
        """Coin a day for a full staff."""
        return self.charter.staff.seats * self.charter.staff.wage

    @property
    def doubtful(self) -> int:
        """Coin lent that is past its due date or under a court order."""
        late = (b for b in self.loans.values() if b.status is not LoanStatus.RUNNING)
        return sum(b.principal for b in late)

    @property
    def untaught(self) -> int:
        return sum(s.untaught for s in self.students.values())

    @property
    def owed(self) -> int:
        """To customers. While winding up, what is still unpaid of it."""
        if not self.is_open:
            return sum(sum(c.values()) for c in self.claims.values())
        return sum(self.savings.values()) + self.untaught + sum(self.unpaid_claims.values())


def cash(world: World, inst: Institution) -> int:
    return world.ledger.balance(inst.account, Asset.COIN)


def own_money(world: World, inst: Institution) -> int:
    return cash(world, inst) + inst.lent_out - inst.owed


def not_for(inst: Institution, account: str) -> int:
    """Coin that ``account`` can't be paid from: a founder's own rescue isn't repaid out of gifts,
    or a friend could pass coin on that way."""
    return inst.gifts if account == inst.founder else 0


def month_of_wages(world: World, inst: Institution) -> int:
    """Less the grant, at the rate it has really come in lately."""
    grant: float = inst.charter.town_grant
    if grant:
        days = [s.institutions.get(inst.id) for s in world.stats[-GRANT_WINDOW:]]
        paid = [d.grant_paid for d in days if d is not None]
        grant = sum(paid) / len(paid) if paid else grant
    return math.ceil(MONTH * max(inst.wage_bill - grant, 0))


def claims_a_day(world: World, inst: Institution) -> float:
    """What new claims have been costing lately, beyond premiums."""
    if inst.charter.cover is None:
        return 0.0
    days = [s.institutions.get(inst.id) for s in world.stats[-GRANT_WINDOW:]]
    cost = [d.claims_made - d.premiums for d in days if d is not None]
    return max(sum(cost) / len(cost), 0.0) if cost else 0.0


def spare_money(world: World, inst: Institution) -> int:
    """Its own money beyond every doubtful loan, a month of wages and ten days of claims at the
    recent rate. Below zero, this is the hole it needs filled."""
    ahead = month_of_wages(world, inst) + math.ceil(CLAIM_DAYS * claims_a_day(world, inst))
    return own_money(world, inst) - inst.doubtful - ahead


def feared_claims(world: World, inst: Institution) -> int:
    """A month of claims if members are out of work as often as people fear."""
    terms = inst.charter.cover
    if terms is None:
        return 0
    return math.ceil(MONTH * len(inst.members) * terms.pays * world.config.law.feared_risk)


def free_cash(world: World, inst: Institution) -> int:
    """Cash not promised to savers (``keep_share``) or students."""
    keep = inst.charter.loans.keep_share if inst.charter.loans else 1.0
    kept = math.ceil(keep * sum(inst.savings.values()))
    return max(cash(world, inst) - inst.untaught - kept, 0)


def trusted(world: World, inst: Institution) -> bool:
    """What anyone can see from outside: it paid everything it owed yesterday, and its books
    cover its customers."""
    return inst.is_open and inst.trouble_days == 0 and own_money(world, inst) >= 0


def savings(world: World, npc_id: str) -> int:
    """Coin ``npc_id`` has in savings anywhere. It is still theirs, so it counts as wealth."""
    return sum(i.savings.get(npc_id, 0) for i in world.institutions.values() if i.is_open)


def study_share(world: World, npc_id: str) -> float:
    """Share of today ``npc_id`` spends studying instead of working."""
    for inst in world.institutions.values():
        if npc_id in inst.students and inst.charter.courses is not None:
            return inst.charter.courses.study_share
    return 0.0


# --- founding and closing ------------------------------------------------------------------------


def found(world: World, inst_id: str, charter: Charter, founder: str) -> Institution:
    """Open an institution with the founder's own coin. Callers check it's allowed."""
    inst = Institution(id=inst_id, charter=charter, founder=founder, opened=world.tick)
    world.ledger.add_empty_account(inst.account)
    pay(world, founder, inst.account, charter.treasury, "founds institution")
    world.institutions[inst_id] = inst
    _appoint(world, inst)
    inst.working = len(inst.staff)
    kind = "took_to_the_road" if charter.raids else "opened"
    tell(world, inst, kind, treasury=charter.treasury, founder=founder)
    return inst


def support(world: World, inst: Institution, giver: str, coin: int) -> None:
    """A gift: nobody is owed it back, and what's left of it at the end goes to the town. Otherwise
    a friend, or a second account, could pass coin to the founder through it."""
    if world.shared and giver != inst.founder:  # a solo world has no friends to pass coin on
        inst.gifts += coin
    add_money(world, inst, giver, coin, "supports institution")
    tell(world, inst, "supported", founder=giver, coin=coin)


def add_money(world: World, inst: Institution, giver: str, coin: int, reason: str) -> None:
    """Coin that becomes the institution's own money. Bringing its books back above water restores
    trust, so a run can be stopped without covering everyone's savings."""
    short = own_money(world, inst) < 0
    pay(world, giver, inst.account, coin, reason)
    if short and own_money(world, inst) >= 0:
        inst.trouble_days = 0


def wind_up(world: World, inst: Institution, kind: str) -> None:
    """Stop trading, turn what customers are owed into claims, and pay what can be paid now."""
    owed = {SAVERS: dict(sorted(inst.savings.items()))}
    owed["students"] = {n: s.untaught for n, s in sorted(inst.students.items()) if s.untaught}
    owed[MEMBERS] = dict(sorted(inst.unpaid_claims.items()))
    for npc_id, m in sorted(inst.members.items()):
        unused = m.paid_in - m.received - inst.unpaid_claims.get(npc_id, 0)
        if unused > 0:
            inst.refunds[npc_id] = unused
    total = sum(sum(owed[who].values()) for who in inst.charter.if_it_fails.pay_first)
    facts: dict[str, Any] = {"owed": total, "cash": cash(world, inst)}
    if kind == "closing":
        facts["founder"] = inst.founder
    inst.standing = Standing.WINDING_UP
    inst.claims = {who: owed[who] for who in inst.charter.if_it_fails.pay_first if owed[who]}
    inst.savings, inst.students, inst.staff, inst.desk = {}, {}, [], None
    inst.members, inst.unpaid_claims, inst.applied = {}, {}, []
    inst.working = 0
    tell(world, inst, kind, **facts)
    _pay_claims(world, inst)


def _pay_claims(world: World, inst: Institution) -> None:
    """Share out the cash in the charter's order, then shut once no more can come in."""
    for who, claims in inst.claims.items():
        paid = allocate(cash(world, inst), claims.items(), world.rng.stream("institutions"))
        for npc_id, coin in sorted(paid.items()):
            pay(world, inst.account, npc_id, coin, f"{who} paid back")
            claims[npc_id] -= coin
            inst.repaid += coin
        inst.claims[who] = {n: c for n, c in claims.items() if c}
    if inst.loans:
        return
    # After customers, before the founder, whose own rescues come after other people's.
    for r in sorted(inst.rescues, key=lambda r: r.giver == inst.founder):
        coin = min(max(cash(world, inst) - not_for(inst, r.giver), 0), r.principal)
        pay(world, inst.account, r.giver, coin, "rescue repaid")
        if coin < r.principal:
            tell(world, inst, "rescue_lost", founder=r.giver, coin=r.principal - coin)
    inst.rescues = []
    # Premiums nobody needed go back to members before the founder or town gets anything.
    due = sum(inst.refunds.values())
    back = allocate(cash(world, inst), inst.refunds.items(), world.rng.stream("institutions"))
    back = {npc_id: coin for npc_id, coin in back.items() if coin}
    for npc_id, coin in sorted(back.items()):
        pay(world, inst.account, npc_id, coin, "premium returned")
    if back:
        tell(world, inst, "refunded", count=len(back), coin=sum(back.values()), due=due)
    inst.refunds = {}
    to = inst.founder if inst.charter.if_it_fails.remainder == FOUNDER_GETS else TOWN
    if inst.gifts and to != TOWN:  # what it spent counts as the founder's own coin first
        given = min(inst.gifts, cash(world, inst))
        pay(world, inst.account, TOWN, given, "gifts left over")
    if inst.charter.raids and to != TOWN:  # loot its hands were never paid to share isn't profit
        loot = max(cash(world, inst) - inst.charter.treasury, 0)
        pay(world, inst.account, TOWN, loot, "loot left over")
    pay(world, inst.account, to, cash(world, inst), "institution remainder")
    tell(world, inst, "closed", repaid=inst.repaid, lost=inst.owed)
    inst.standing = Standing.CLOSED


# --- morning: before relief and the market -------------------------------------------------------


def withdraw(world: World) -> Counter[str]:
    """People short of coin take savings out, and everyone does once trust is gone. Returns coin
    received per NPC."""
    law = world.config.law
    got: Counter[str] = Counter()
    for inst in _open(world):
        if not inst.savings:
            continue
        running = not trusted(world, inst)
        wants = {}
        for npc_id, saved in sorted(inst.savings.items()):
            held = world.ledger.balance(npc_id, Asset.COIN)
            if running:
                wants[npc_id] = saved
            elif held < law.withdraw_below:
                wants[npc_id] = min(saved, law.save_above - held)
        wanted = sum(wants.values())
        if running and not inst.distrusted:
            tell(world, inst, "run", wanted=wanted)
        inst.distrusted = running
        vault = max(cash(world, inst) - inst.untaught, 0)
        paid = allocate(vault, wants.items(), world.rng.stream("institutions"))
        for npc_id, coin in sorted(paid.items()):
            pay(world, inst.account, npc_id, coin, "savings withdrawn")
            _reduce(inst.savings, npc_id, coin)
            got[npc_id] += coin
        refused = wanted - sum(paid.values())
        if refused:
            inst.today["refused"] += refused
            tell(world, inst, "refused", wanted=wanted, paid=wanted - refused)
    return got


def coin_of(world: World, npc_id: str) -> int:
    return world.ledger.balance(npc_id, Asset.COIN)


def recent_income(world: World, npc: NPC) -> float:
    return max(realised_income(world, npc, INCOME_WINDOW), 0.0)


def debtors(world: World) -> set[str]:
    return {loan.borrower for i in world.institutions.values() for loan in i.loans.values()}


def short_of(world: World, npc_id: str) -> int:
    """Coin ``npc_id`` would need to borrow to afford to work today; 0 if none."""
    if not working_capital(world, npc_id, 0):
        return 0
    return max(loan_target(world, npc_id) - coin_of(world, npc_id), 0)


def may_lend(world: World, inst: Institution) -> bool:
    return bool(inst.working and trusted(world, inst) and not inst.careful)


def can_lend(
    world: World, inst: Institution, terms: Loans, npc_id: str, coin: int, promised: int = 0
) -> bool:
    """Whether the charter lets it make this loan, and it has the cash beyond ``promised``."""
    if coin > terms.limit or npc_id in inst.refused_credit:
        return False
    keep = terms.keep_share
    if inst.rescues:  # careful with savings until its rescuers are paid
        keep = max(keep, world.config.law.rescued_keep)
    kept = math.ceil(keep * sum(inst.savings.values())) + inst.untaught
    return cash(world, inst) - kept - promised >= coin


def decision_on(inst: Institution, question: str) -> Decision | None:
    return inst.desk.decisions.get(question) if inst.desk else None


def lend(world: World) -> Counter[str]:
    """Lend to anyone who can't afford to work (the guilds' test, ``working_capital``), from the
    cheapest lender that will. Returns coin received per NPC."""
    got: Counter[str] = Counter()
    lenders = [
        (loans.fee, inst.id, inst, loans)
        for inst in _open(world)
        if (loans := inst.charter.loans) and may_lend(world, inst)
    ]
    if not lenders:
        return got
    lenders.sort(key=lambda entry: entry[:2])
    in_debt = debtors(world)
    for npc in world.npcs_in_order():
        if npc.id in in_debt or not (short := short_of(world, npc.id)):
            continue
        for _, _, inst, terms in lenders:
            if not can_lend(world, inst, terms, npc.id, short):
                continue
            decision = decision_on(inst, f"loan:{npc.id}") or decision_on(inst, "loan:others")
            if inst.desk and decision:
                inst.desk.done += 1
            if inst.desk and decision and decision.choice == "refuse":
                tell(
                    world,
                    inst,
                    "loan_refused",
                    holder=inst.desk.holder,
                    borrower=npc.id,
                    coin=short,
                )
                continue
            pay(world, inst.account, npc.id, short, "loan")
            inst.lent += 1
            loan_id = f"{inst.id}-{inst.lent:04d}"
            fee = math.ceil(short * terms.fee)
            inst.loans[loan_id] = Loan(loan_id, npc.id, short, fee, world.tick + terms.days)
            got[npc.id] += short
            break
    return got


# --- evening: after the market and guild dues ----------------------------------------------------


def evening(
    world: World, start_coin: dict[str, int], received: dict[str, dict[str, int]]
) -> dict[str, InstitutionReport]:
    """The rest of the institutions' day. ``received`` is relief, loans and savings paid out
    today, which don't count as earnings. Returns today's books."""
    from questless.sim import press, raiders  # they use this module

    if not world.institutions:
        return {}
    got: Counter[str] = Counter()
    for paid in received.values():
        got.update(paid)
    insts = [world.institutions[k] for k in sorted(world.institutions)]
    insts = [i for i in insts if i.standing is not Standing.CLOSED]
    for inst in insts:
        if inst.is_open:
            _grant(world, inst)
        _collect(world, inst, start_coin, got)
        if inst.is_open:
            _collect_premiums(world, inst)
            _pay_staff(world, inst)
    _file_cases(world)
    for inst in _open(world):
        _hear(world, inst)
        _teach(world, inst)
        _enrol(world, inst)
        _insure(world, inst)
        press.publish(world, inst)
        raiders.share_out(world, inst)
        _pay_player(world, inst)
    _save(world)
    reports = {}
    for inst in insts:
        if inst.is_open:
            _tax(world, inst)
            t = inst.today
            unpaid = t["wages_unpaid"] or t["refused"] or inst.unpaid_claims
            trouble = unpaid or own_money(world, inst) < 0
            inst.trouble_days = inst.trouble_days + 1 if trouble else 0
        else:
            _pay_claims(world, inst)
        reports[inst.id] = _report(world, inst)
        inst.today.clear()
    return reports


def settle_failures(world: World) -> None:
    """Fail whoever has run out of grace. Runs once today's books are on record, so the reasons
    given can be read back from them."""
    for inst in _open(world):
        if inst.trouble_days >= inst.charter.if_it_fails.grace_days:
            inst.why = reasons(world, inst, "institution_failed", "trouble_days")
            wind_up(world, inst, "failed")


def _grant(world: World, inst: Institution) -> None:
    grant = inst.charter.town_grant
    if not grant:
        return
    # Guards' wages come first: no grants while the town is below its reserve.
    if world.below_reserve() or world.ledger.balance(TOWN, Asset.COIN) < grant:
        inst.today["grant_missed"] += grant
        return
    pay(world, TOWN, inst.account, grant, "town grant")
    inst.today["grant_paid"] += grant


def _collect(
    world: World, inst: Institution, start_coin: dict[str, int], got: Counter[str]
) -> None:
    """Borrowers pay a share of today's earnings. On the due date the rest is asked for, but
    people hold back their usual reserve (``thrift``), so a borrower can owe while holding coin.
    That is the dispute a court settles."""
    terms = inst.charter.loans
    if terms is None:
        return
    for loan in list(inst.loans.values()):
        npc = world.npcs[loan.borrower]
        held = world.ledger.balance(npc.id, Asset.COIN)
        if loan.status in (LoanStatus.RUNNING, LoanStatus.ORDERED):
            gain = max(held - start_coin[npc.id] - got[npc.id], 0)
            pay = min(int(gain * terms.repay_share), held)
            if world.tick >= loan.due and loan.status is LoanStatus.RUNNING:
                pay = max(pay, held - math.ceil(npc.traits.thrift * held))
            _repay(world, inst, loan, pay)
        if loan.id not in inst.loans or world.tick < loan.due:
            continue
        if loan.status is LoanStatus.RUNNING:
            loan.status = LoanStatus.OVERDUE
        elif loan.status is LoanStatus.ORDERED or (
            loan.status is LoanStatus.OVERDUE and world.tick >= loan.due + terms.write_off_days
        ):
            _write_off(world, inst, loan)


def _repay(world: World, inst: Institution, loan: Loan, coin: int) -> int:
    coin = min(coin, loan.owed)
    if coin <= 0:
        return 0
    pay(world, loan.borrower, inst.account, coin, "loan repayment")
    principal = min(coin, loan.principal)
    fee = coin - principal
    loan.principal -= principal
    loan.fee -= fee
    if fee:
        inst.today["income"] += fee
        _share_fee(world, inst, fee)
    if not loan.owed:
        del inst.loans[loan.id]
    return coin


def _share_fee(world: World, inst: Institution, fee: int) -> None:
    """Pass ``fee_share`` of a loan fee on to savers, in proportion to their savings."""
    deposits = inst.charter.deposits
    if deposits is None or not inst.savings:
        return
    due = fee * deposits.fee_share + inst.fee_carry
    whole = int(due)
    inst.fee_carry = round(due - whole, 9)
    shares = split(whole, sorted(inst.savings.items()), world.rng.stream("institutions"))
    for npc_id, coin in shares.items():
        inst.savings[npc_id] += coin


def _write_off(world: World, inst: Institution, loan: Loan) -> None:
    del inst.loans[loan.id]
    inst.refused_credit.add(loan.borrower)
    inst.today["lost"] += loan.principal
    inst.lost += loan.principal
    tell(world, inst, "written_off", coin=loan.owed, borrower=loan.borrower)


def _appoint(world: World, inst: Institution) -> None:
    """Fill empty seats with the most skilled people who hold no other post. A pirate crew gets the
    poorest instead, and no guards."""
    free = inst.charter.staff.seats - len(inst.staff)
    if free <= 0:
        return
    busy = {n for i in world.institutions.values() for n in i.staff}
    pool = [n for n in world.npcs_in_order() if n.id not in busy]
    if inst.charter.raids:
        guards = {n.id for n in world.npcs_by_role(Role.GUARD)}
        pool = [n for n in pool if n.id not in guards]
        pool.sort(key=lambda n: (coin_of(world, n.id), n.id))
    else:
        pool.sort(key=lambda n: (-n.traits.skill, n.id))
    inst.staff += [n.id for n in pool[:free]]


def _pay_staff(world: World, inst: Institution) -> None:
    _appoint(world, inst)
    wage = inst.charter.staff.wage
    inst.working = 0
    for npc_id in inst.staff:
        if min(cash(world, inst) - inst.untaught, own_money(world, inst)) >= wage:
            pay(world, inst.account, npc_id, wage, "institution wage")
            inst.today["wages_paid"] += wage
            inst.working += 1
        else:
            inst.today["wages_unpaid"] += wage
            if inst.desk and npc_id == inst.staff[-1]:  # unpaid staff don't work
                _credit(world, inst, inst.desk.done)  # this morning's loans, already settled
                inst.desk.decisions.clear()
                inst.desk.done = 0


def _pay_player(world: World, inst: Institution) -> None:
    """The last member of staff is the player's deputy. On a day the player's decisions were
    carried out, the deputy hands over the day's wage."""
    desk = inst.desk
    if desk is None:
        return
    if desk.done:
        deputy = inst.staff[-1]
        wage = min(player_wage(world, inst), coin_of(world, deputy))
        pay(world, deputy, desk.holder, wage, "deputy hands over wage")
        _credit(world, inst, desk.done, 1, wage)
    desk.decisions.clear()
    desk.done = 0


def player_wage(world: World, inst: Institution) -> int:
    """What a day's decisions pay the player who holds a post here. In a shared world that is a
    guard's wage at most, and nothing from an institution they founded: a charter can promise any
    wage, so two friends could pass a whole purse through one day's work. The deputy keeps the
    rest."""
    wage = inst.charter.staff.wage
    if not world.shared or inst.desk is None:
        return wage
    if inst.desk.holder == inst.founder:
        return 0
    return min(wage, world.config.town.guard_wage)


def _credit(world: World, inst: Institution, done: int, days: int = 0, wage: int = 0) -> None:
    assert inst.desk is not None
    inst.player_decisions += done
    inst.player_days += days
    inst.player_pay += wage
    if world.shared:
        before = inst.worked.get(inst.desk.holder, [0, 0, 0])
        inst.worked[inst.desk.holder] = [
            a + b for a, b in zip(before, (done, days, wage), strict=True)
        ]


def _promised_wage(world: World, npc_id: str) -> int:
    """A wage ``npc_id`` was paid today as a player's deputy and may have to hand over."""
    for inst in world.institutions.values():
        if inst.desk and inst.desk.decisions and inst.staff[-1] == npc_id:
            return player_wage(world, inst)
    return 0


def stake(court: Institution, lender: Institution) -> str | None:
    """Why the player judging at ``court`` may not rule on ``lender``'s cases, if they may not."""
    if court.desk is None:
        return None
    if lender.founder == court.desk.holder:
        return "you founded the lender"
    if any(r.giver == court.desk.holder for r in lender.rescues):
        return "the lender owes you coin"
    return None


def _file_cases(world: World) -> None:
    """Send overdue loans to the working court with the shortest queue. Nobody judges a case it
    brought itself. A case waiting at a court that has closed or stopped goes back to the lender."""
    courts = {i.id: i for i in _open(world) if i.charter.hearings and i.working}
    waiting = _cases(world)
    for lender in _lenders(world):
        for loan in lender.loans.values():
            if loan.status is LoanStatus.IN_COURT and loan.court not in courts:
                loan.status, loan.court = LoanStatus.OVERDUE, None
            if loan.status is not LoanStatus.OVERDUE:
                continue
            options = [(waiting[c.id], c.id) for c in courts.values() if c is not lender]
            if options:
                _, court_id = min(options)
                loan.status, loan.court = LoanStatus.IN_COURT, court_id
                waiting[court_id] += 1


def docket(world: World, court: Institution) -> list[tuple[int, str, Institution, Loan]]:
    """Cases waiting at ``court``, oldest first."""
    cases = [
        (loan.due, loan.id, lender, loan)
        for lender in _lenders(world)
        for loan in lender.loans.values()
        if loan.court == court.id and loan.status is LoanStatus.IN_COURT
    ]
    return sorted(cases, key=lambda case: case[:2])


def _hear(world: World, court: Institution) -> None:
    """Rule on the oldest cases, after any a player holding the post has decided. The usual ruling
    uses only what the ledger shows: the debt, and what the borrower holds. Coin above
    ``protects`` pays the debt, then the court's costs; any debt left is paid from earnings until
    ``order_days`` are up, and then forgiven. A player may order less now, and set an earlier last
    day."""
    terms = court.charter.hearings
    if terms is None:
        return
    cases = docket(world, court)
    decisions = court.desk.decisions if court.desk else {}
    # Asked again here: a stake may have come up since the decision was made.
    decided = {
        c[1]: d for c in cases if (d := decisions.get(f"case:{c[1]}")) and not stake(court, c[2])
    }
    order = {q: rank for rank, q in enumerate(decisions)}
    cases.sort(key=lambda c: order[f"case:{c[1]}"] if c[1] in decided else len(order))
    for _, _, lender, loan in cases[: terms.per_day * court.working]:
        decision = decided.get(loan.id)
        owed = loan.owed
        held = max(coin_of(world, loan.borrower) - _promised_wage(world, loan.borrower), 0)
        most = max(held - terms.protects, 0)
        paid = _repay(world, lender, loan, min(most, decision.pay_now) if decision else most)
        # Costs are what the usual ruling would leave for them, so being gentle on the debt never
        # moves the lender's coin to the court.
        costs = min(terms.fee, max(most - owed, 0))
        pay(world, loan.borrower, court.account, costs, "court costs")
        court.today["income"] += costs
        loan.status, loan.court = LoanStatus.ORDERED, None
        days = decision.days if decision else terms.order_days
        loan.due = world.tick + days
        by: dict[str, Any] = {}
        if court.desk and decision:
            court.desk.done += 1
            by = {"judge": court.desk.holder, "last_day": loan.due}
        tell(
            world,
            court,
            "ruling_by" if by else "ruling",
            **by,
            borrower=loan.borrower,
            lender=lender.account,
            owed=owed,
            held=held,
            paid=paid,
            left=owed - paid,
        )


def _teach(world: World, inst: Institution) -> None:
    terms = inst.charter.courses
    if terms is None or not inst.working:
        return
    before = inst.untaught
    for npc_id, student in list(inst.students.items())[: terms.places * inst.working]:
        student.days_left -= 1
        if student.days_left:
            continue
        del inst.students[npc_id]
        npc = world.npcs[npc_id]
        old = npc.traits.skill
        new = round(max(old, min(old + terms.skill_gain, world.config.law.max_skill)), 3)
        npc.traits = replace(npc.traits, skill=new)
        tell(world, inst, "graduated", student=npc_id, before=old, after=new)
    inst.today["income"] += before - inst.untaught


def _enrol(world: World, inst: Institution) -> None:
    """Offer free places to whoever gains most. People pay only if the course should earn back
    its tuition and the lost working time within ``payback_days``, judged on what they really
    earned lately, and only if they can still live afterwards."""
    terms = inst.charter.courses
    if terms is None or not trusted(world, inst):
        return
    free = terms.places * inst.working - len(inst.students)
    if free <= 0:
        return
    wanting = applicants(world, inst)
    if inst.desk:
        chosen = {n: d.choice for _, n in wanting if (d := decision_on(inst, f"place:{n}"))}
        ahead = 0
        for _, n in wanting:
            # Turning away someone who wouldn't have got a place changes nothing.
            if chosen.get(n) != "turn_away":
                ahead += 1
            elif ahead < free:
                inst.desk.done += 1
                tell(world, inst, "turned_away", holder=inst.desk.holder, student=n)
        wanting = [a for a in wanting if chosen.get(a[1]) != "turn_away"]
        wanting.sort(key=lambda a: a[1] not in chosen)  # admitted first, the rest as they were
        inst.desk.done += sum(n in chosen for _, n in wanting[:free])
    for _, npc_id in wanting[:free]:
        pay(world, npc_id, inst.account, terms.tuition, "tuition")
        inst.students[npc_id] = Student(terms.tuition, terms.days, terms.days)


def applicants(world: World, inst: Institution) -> list[tuple[float, str]]:
    """Everyone who would pay for a place now, with the coin they'd expect to be better off by,
    most first."""
    terms, law = inst.charter.courses, world.config.law
    if terms is None or not trusted(world, inst):
        return []
    studying = {n for i in world.institutions.values() for n in i.students}
    offers = []
    for npc in world.npcs_in_order():
        pc = world.config.professions[npc.profession]
        gain = min(terms.skill_gain, law.max_skill - npc.traits.skill)
        if npc.id in studying or gain <= 0 or not (pc.output or pc.recipes):
            continue
        if world.ledger.balance(npc.id, Asset.COIN) < terms.tuition + law.withdraw_below:
            continue
        income = recent_income(world, npc)
        cost = terms.tuition + income * terms.study_share * terms.days
        worth = income * gain / npc.traits.skill * law.payback_days - cost
        if worth > 0:
            offers.append((-round(worth, 6), npc.id))
    return [(-worth, npc_id) for worth, npc_id in sorted(offers)]


def _made(world: World, npc: NPC, days: list[DailyRecord]) -> float:
    """What ``npc`` made on ``days`` in the trade it has now, at base prices, so that a day of
    tools compares with a day of ore. Work in an old trade doesn't count."""
    trade = world.config.professions[npc.profession]
    base = {g: world.config.goods[g].base_price for g in (*trade.output, *trade.recipes)}
    return sum(n * base[good] for r in days for good, n in r.produced.items() if good in base)


def usual_work(world: World, npc: NPC) -> float:
    """Value a day of what ``npc`` made before the last week; 0 if it's too new to say."""
    before = list(npc.history)[:-WEEK]
    if len(before) < 2 * WEEK:
        return 0.0
    return _made(world, npc, before) / len(before)


def out_of_work(world: World, npc: NPC, usual: float) -> bool:
    """Whether ``npc`` made less than half of ``usual`` over the last week. Someone who held back
    because their goods weren't selling doesn't count: that was a choice."""
    week = list(npc.history)[-WEEK:]
    if sum(r.slack for r in week) > WEEK // 2:
        return False
    return _made(world, npc, week) < 0.5 * WEEK * usual


def _collect_premiums(world: World, inst: Institution) -> None:
    """Weekly, from the day each member joined, taken off anything the insurer owes them first.
    Whoever can't pay loses their cover."""
    terms = inst.charter.cover
    if terms is None:
        return
    lapsed = 0
    for npc_id, member in list(inst.members.items()):
        if (world.tick - member.joined) % WEEK or world.tick == member.joined:
            continue
        if member.idle and member.claimed >= terms.most_days:
            continue  # their cover is used up until they're back at work, so it costs nothing
        if inst.unpaid_claims.get(npc_id, 0) >= terms.premium:
            _reduce(inst.unpaid_claims, npc_id, terms.premium)
            inst.today["claims_paid"] += terms.premium
            member.received += terms.premium
        elif coin_of(world, npc_id) >= terms.premium:
            pay(world, npc_id, inst.account, terms.premium, "premium")
        else:
            del inst.members[npc_id]
            lapsed += 1
            continue
        _premium(inst, member, terms)
    if lapsed:
        tell(world, inst, "lapsed", count=lapsed)


def _premium(inst: Institution, member: Member, terms: Cover) -> None:
    member.paid_in += terms.premium
    inst.today["premiums"] += terms.premium
    inst.today["income"] += terms.premium


def _insure(world: World, inst: Institution) -> None:
    """Pay claims, then take on new members. If there isn't enough, everyone owed gets a share."""
    terms = inst.charter.cover
    if terms is None:
        return
    claims = []
    for npc_id, member in inst.members.items():
        npc = world.npcs[npc_id]
        if member.trade != npc.profession or not member.idle:
            # What's usual is fixed when a bad spell starts, so a long one doesn't become the norm.
            member.trade, member.usual = str(npc.profession), round(usual_work(world, npc), 6)
        member.idle = out_of_work(world, npc, member.usual)
        if not member.idle:
            member.claimed = 0
        elif member.claimed < terms.most_days and world.tick >= member.joined + terms.wait_days:
            member.claimed += 1
            claims.append(npc_id)
    recent = [s.institutions.get(inst.id) for s in world.stats[-MONTH:]]
    if claims and not any(d and d.claims_made for d in recent):
        tell(world, inst, "claims", count=len(claims), coin=len(claims) * terms.pays)
    for npc_id in claims:
        inst.unpaid_claims[npc_id] = inst.unpaid_claims.get(npc_id, 0) + terms.pays
    inst.today["claims_made"] = len(claims) * terms.pays
    # Like wages, claims never come out of savings or untaught tuition.
    others = sum(inst.savings.values()) + inst.untaught
    free = min(cash(world, inst) - inst.untaught, cash(world, inst) + inst.lent_out - others)
    paid = allocate(max(free, 0), inst.unpaid_claims.items(), world.rng.stream("institutions"))
    for npc_id, coin in sorted(paid.items()):
        pay(world, inst.account, npc_id, coin, "claim")
        _reduce(inst.unpaid_claims, npc_id, coin)
        inst.today["claims_paid"] += coin
        if npc_id in inst.members:
            inst.members[npc_id].received += coin
    _take_on(world, inst, terms)


def _take_on(world: World, inst: Institution, terms: Cover) -> None:
    """Cover whoever asked yesterday, then see who is asking for tomorrow. The day in between lets a
    player who works here see every name."""
    joined = 0
    still = set(would_join(world, inst))
    for npc_id in [n for n in inst.applied if n in still]:
        decision = decision_on(inst, f"cover:{npc_id}")
        if inst.desk and decision:
            inst.desk.done += 1
            if decision.choice == "refuse":
                inst.turned_down.add(npc_id)
                tell(world, inst, "cover_refused", holder=inst.desk.holder, person=npc_id)
                continue
        pay(world, npc_id, inst.account, terms.premium, "premium")
        inst.members[npc_id] = Member(world.tick, str(world.npcs[npc_id].profession))
        _premium(inst, inst.members[npc_id], terms)
        joined += 1
    if joined:
        tell(world, inst, "joined", count=joined)
    inst.applied = would_join(world, inst)


def would_join(world: World, inst: Institution) -> list[str]:
    """People who would buy this cover today: it's worth more to them than its premium, and more
    than any other insurer's. Those most at risk are keenest."""
    offers = [
        (i, i.charter.cover)
        for i in _open(world)
        if i.charter.cover and i.working and trusted(world, i)
    ]
    if inst not in [i for i, _ in offers]:
        return []
    covered = {n for i in world.institutions.values() for n in i.members}
    out = []
    for npc in world.npcs_in_order():
        usual = 0.0 if npc.id in covered else usual_work(world, npc)
        if not usual or out_of_work(world, npc, usual):
            continue
        spare = coin_of(world, npc.id) - world.config.law.withdraw_below
        gains = [
            (cover_worth(world, npc, terms) - terms.premium, i.id)
            for i, terms in offers
            if npc.id not in i.turned_down and spare >= terms.premium
        ]
        gains = [(-round(gain, 6), i) for gain, i in gains if gain >= 0]
        if gains and min(gains)[1] == inst.id:
            out.append(npc.id)
    return out


def cover_worth(world: World, npc: NPC, terms: Cover) -> float:
    """Coin a week ``npc`` thinks this cover is worth: how often they expect to be out of work,
    times what they'd really lose. Short cover and a long wait make it worth less."""
    law = world.config.law
    loss = min(terms.pays, expected_income(world, npc, npc.profession))
    length = min(terms.most_days / MONTH, 1.0)
    wait = max(1 - terms.wait_days / law.payback_days, 0.0) if law.payback_days else 1.0
    return WEEK * max(risk(npc), law.feared_risk) * max(loss, 0.0) * length * wait


def risk(npc: NPC) -> float:
    """Share of recent days ``npc`` made nothing."""
    days = [r for r in npc.history if not r.slack]
    return sum(not r.produced for r in days) / len(days) if days else 0.0


def _save(world: World) -> None:
    """People put part of their spare coin in the bank that shares most of its fees."""
    law = world.config.law
    banks = [
        (-inst.charter.deposits.fee_share, inst.id, inst)
        for inst in _open(world)
        if inst.charter.deposits and inst.working and trusted(world, inst)
    ]
    if not banks:
        return
    bank = min(banks, key=lambda b: b[:2])[2]
    for npc in world.npcs_in_order():
        spare = world.ledger.balance(npc.id, Asset.COIN) - law.save_above
        coin = int(max(spare, 0) * law.save_share)
        if coin:
            pay(world, npc.id, bank.account, coin, "savings")
            bank.savings[npc.id] = bank.savings.get(npc.id, 0) + coin


def _tax(world: World, inst: Institution) -> None:
    """The town's levy on the institution's own money above ``untaxed``, so tuition and fees
    can't pile up out of circulation."""
    excess = own_money(world, inst) - world.config.law.untaxed
    levy = int(max(excess, 0) * world.config.town.upkeep_rate)
    levy = min(levy, max(cash(world, inst) - inst.untaught, 0))
    pay(world, inst.account, TOWN, levy, "institution upkeep")


def _report(world: World, inst: Institution) -> InstitutionReport:
    t = inst.today
    return InstitutionReport(
        standing=str(inst.standing),
        cash=cash(world, inst),
        owed=inst.owed,
        lent_out=inst.lent_out,
        own_money=own_money(world, inst),
        working=inst.working,
        wages_paid=t["wages_paid"],
        wages_unpaid=t["wages_unpaid"],
        grant_paid=t["grant_paid"],
        grant_missed=t["grant_missed"],
        income=t["income"],
        lost=t["lost"],
        refused=t["refused"],
        savers=len(inst.savings),
        borrowers=len(inst.loans),
        students=len(inst.students),
        cases=_cases(world)[inst.id],
        members=len(inst.members),
        copies=t["copies"],
        loot=t["loot"],
        ransoms=t["ransoms"],
        raids_stopped=t["raids_stopped"],
        premiums=t["premiums"],
        claims_made=t["claims_made"],
        claims_paid=t["claims_paid"],
        claims_owed=sum(inst.unpaid_claims.values()),
        trouble_days=inst.trouble_days,
        needed=_needed(world, inst) if inst.is_open else 0,
    )


def _needed(world: World, inst: Institution) -> int:
    """Enough to fill the hole in its books, or to pay what it couldn't pay today if more."""
    owing = inst.today["refused"] + sum(inst.unpaid_claims.values())
    unpaid = owing if own_money(world, inst) >= 0 else 0
    return max(-spare_money(world, inst), unpaid, inst.today["wages_unpaid"], 0)


# --- why it failed -------------------------------------------------------------------------------


def reasons(world: World, inst: Institution, kind: str, metric: str) -> tuple[Evidence, ...]:
    """Why it failed, or needs help: ``kind`` and ``metric`` name the last step of the chain. The
    reasons are in its own books, each one re-measurable (``provenance.verify_chain``)."""
    tick = world.stats[-1].tick
    chain: list[Evidence] = []

    def add(step: str, field_: str, days: int, causes: list[int], base: str | None = None) -> int:
        key = ("institution", inst.id, field_, days)
        base_key = ("institution", inst.id, base, days) if base else None
        chain.append(
            Evidence(
                tick=tick,
                kind=step,
                subject=inst.account,
                metric=field_,
                value=measure(world, key, tick),
                threshold=days,
                baseline=measure(world, base_key, tick) if base_key else None,
                caused_by=tuple(causes),
                measure=(key, tick),
                baseline_measure=(base_key, tick) if base_key else None,
            )
        )
        return len(chain) - 1

    def total(field_: str, days: int) -> float:
        return measure(world, ("institution", inst.id, field_, days), tick)

    window = min(WHY_WINDOW, tick - inst.opened + 1)
    grace = max(inst.trouble_days, 1)
    roots = []
    if total("lost", window):
        roots.append(add("loans_lost", "lost", window, []))
    if total("grant_missed", window):
        roots.append(add("grant_missed", "grant_missed", window, []))
    if total("claims_made", window) > total("premiums", window):
        roots.append(add("claims_high", "claims_made", window, [], "premiums"))
    elif total("income", window) < total("wages_paid", window):
        roots.append(add("income_short", "income", window, [], "wages_paid"))
    effects = []
    if total("refused", 1):  # today's only: the same coin is asked for again every day
        lost = [i for i in roots if chain[i].kind == "loans_lost"]
        effects.append(add("savers_refused", "refused", 1, lost))
    if total("claims_owed", 1):
        high = [i for i in roots if chain[i].kind == "claims_high"]
        effects.append(add("claims_unpaid", "claims_owed", 1, high))
    if total("wages_unpaid", grace):
        effects.append(add("staff_unpaid", "wages_unpaid", grace, roots))
    if total("own_money", 1) < 0:
        lost = [i for i in roots if chain[i].kind == "loans_lost"]
        effects.append(add("insolvent", "own_money", 1, lost))
    add(kind, metric, 1, effects or roots)
    return tuple(chain)


# --- checks and state ----------------------------------------------------------------------------


def check(world: World) -> None:
    """The promises the charter makes, checked every day like the ledger."""
    for inst in world.institutions.values():
        books = [
            *inst.savings.items(),
            *inst.unpaid_claims.items(),
            *((b.borrower, b.owed) for b in inst.loans.values()),
        ]
        if bad := [n for n, coin in books if n not in world.npcs or coin <= 0]:
            raise AssertionError(f"institution {inst.id}: bad entries for {bad}")
        # Loans that go bad and claims it can't pay are the only ways to end up below zero.
        excused = inst.lost + sum(inst.unpaid_claims.values())
        if inst.is_open and own_money(world, inst) + excused < 0:
            raise AssertionError(f"institution {inst.id} spent its customers' money")
        if inst.standing is Standing.CLOSED and (cash(world, inst) or inst.loans):
            raise AssertionError(f"institution {inst.id} is closed but still holds something")
    debtors = Counter(b.borrower for i in world.institutions.values() for b in i.loans.values())
    if doubled := sorted(n for n, k in debtors.items() if k > 1):
        raise AssertionError(f"more than one loan each: {doubled}")


def state(world: World) -> dict[str, Any]:
    """JSON-friendly, for the state hash. Skill is here because teaching can change it."""
    from questless.sim import press

    return {
        "books": {
            i.id: [
                str(i.standing),
                i.founder,
                i.staff,
                i.working,
                sorted(i.savings.items()),
                [[n, s.tuition, s.days, s.days_left] for n, s in i.students.items()],
                [
                    [b.id, b.borrower, b.principal, b.fee, b.due, str(b.status), b.court]
                    for b in i.loans.values()
                ],
                sorted(i.refused_credit),
                i.claims,
                [i.repaid, i.trouble_days, i.distrusted, i.careful, i.lent, i.lost, i.fee_carry],
                [[r.giver, r.given, r.principal, r.bonus, r.ready] for r in i.rescues],
                *([_cover_state(i)] if i.charter.cover else []),
                *([press.state(i)] if i.charter.news else []),
                # Only once a player has worked here, so other worlds keep their hashes.
                *([_post_state(i)] if i.desk or i.player_days else []),
                *([sorted(i.worked.items())] if i.worked else []),
                *([["gifts", i.gifts]] if i.gifts else []),
            ]
            for i in world.institutions.values()
        },
        "events": [[e.tick, e.institution, e.kind, e.facts] for e in world.institution_events],
        "skill": {n.id: n.traits.skill for n in world.npcs_in_order()},
    }


def _cover_state(inst: Institution) -> list[Any]:
    members = [[n, *asdict(m).values()] for n, m in inst.members.items()]
    owed = sorted(inst.unpaid_claims.items())
    return [members, owed, inst.applied, sorted(inst.turned_down), inst.refunds]


def _post_state(inst: Institution) -> list[Any]:
    desk = inst.desk
    made = {q: [d.choice, d.pay_now, d.days] for q, d in desk.decisions.items()} if desk else {}
    record = [inst.player_decisions, inst.player_days, inst.player_pay]
    return [desk.holder if desk else None, made, *record]


# --- internals -----------------------------------------------------------------------------------


def _open(world: World) -> list[Institution]:
    return [i for _, i in sorted(world.institutions.items()) if i.is_open]


def _lenders(world: World) -> list[Institution]:
    return [i for _, i in sorted(world.institutions.items()) if i.loans]


def _cases(world: World) -> Counter[str]:
    return Counter(
        loan.court
        for lender in _lenders(world)
        for loan in lender.loans.values()
        if loan.status is LoanStatus.IN_COURT and loan.court
    )


def pay(world: World, src: str, dst: str, coin: int, reason: str) -> None:
    world.ledger.transfer(src, dst, Asset.COIN, coin, tick=world.tick, reason=reason)


def _reduce(book: dict[str, int], key: str, by: int) -> None:
    book[key] -= by
    if not book[key]:
        del book[key]


def tell(world: World, inst: Institution, kind: str, **facts: Any) -> None:
    world.institution_events.append(Event(world.tick, inst.id, kind, facts))

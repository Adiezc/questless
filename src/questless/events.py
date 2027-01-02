# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""What happened in a world, as a numbered list a game can follow.

Each event is a plain dictionary (format ``questless-events/1``, described in docs/GAME_API.md):

    {"seq": 14, "day": 8, "type": "contract.posted", "subject": "C-0001",
     "text": "...", "data": {...}}

``seq`` counts up from 1 with no gaps, so a game remembers the last one it saw and asks for the
rest. Events are read off the world after each day and each player action, never fed back into it,
so they can't change a run. The same run always gives the same events, also after a reload.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from questless.charter import GUILD_TERMS
from questless.contracts.model import ContractKind, Status
from questless.laws import laws
from questless.sim import players
from questless.sim.entities import PLAYER
from questless.sim.institutions import Event as InstitutionEvent
from questless.sim.ledger import Asset
from questless.steering import rule_record

if TYPE_CHECKING:
    from questless.contracts.model import Contract
    from questless.promise import Ending, Keeper
    from questless.sim.world import World

FORMAT = "questless-events/1"

# How a contract's change of status is announced: (type, sentence).
_CONTRACT = {
    Status.ACCEPTED: ("contract.accepted", "{who} took on {job}."),
    Status.OPEN: ("contract.abandoned", "{who} gave back {job}; it is open again."),
    Status.FULFILLED: ("contract.delivered", "{who} finished {job} and was paid {paid} coin."),
    Status.EXPIRED: ("contract.expired", "Time ran out for {job}."),
    Status.CANCELLED: ("contract.withdrawn", "{job} was withdrawn: the need went away."),
}


_HOW = (
    "kept",
    "named",
    "toll",
    "held",
    "saved",
)  # what else to tell of a finished job, beside the pay

# What only the player it happened to may see, in a shared world.
PRIVATE = frozenset({"player.bought", "player.sold", "caravan.ordered", "caravan.arrived"})
PRIVATE |= {"player.left", "player.arrived"}


def visible(events: list[dict[str, Any]], player: str) -> list[dict[str, Any]]:
    """What ``player`` may read, numbered from 1 on its own, so that nothing gives away how much
    other people have been trading."""
    seen = [e for e in events if e["type"] not in PRIVATE or e.get("player") == player]
    return [{**e, "seq": i} for i, e in enumerate(seen, 1)]


def promise_news(
    ending: Ending | None, before: Ending | None, new: list[Keeper], day: int
) -> list[tuple[int, str, str, dict[str, Any]]]:
    """What players should hear about who runs their world, and for how long: each piece's day,
    type, text and data. ``new`` is whoever took over since ``before`` was how it stood."""
    out: list[tuple[int, str, str, dict[str, Any]]] = []
    for k in new:
        text = f"{k.who} runs this world now: {k.why}"
        out.append((k.tick, "world.handed_over", text, {"keeper": k.who, "since": k.since}))
    if ending and ending != before:
        text = f"This world will close. Its last day is {ending.last}: {ending.why}"
        out.append((ending.tick, "world.closing", text, {"last": ending.last, "why": ending.why}))
    elif before and not ending and not new:
        out.append((day, "world.stays", "This world isn't closing after all.", {}))
    return out


class EventLog:
    """Follows one world. Call ``observe`` after every simulated day and every player action."""

    def __init__(self, world: World) -> None:
        self.events: list[dict[str, Any]] = []
        self.tick = world.tick
        self.actions = len(world.actions)
        self._status: dict[str, Status] = {}
        self._holders: dict[str, str | None] = {}
        self._here = 0  # players who had joined
        self._shocks: set[tuple[int, str]] = set()  # (index, "started" | "ended") announced
        self._caravans = list(world.pending_caravans)
        self._institution_events = 0
        self._rules = 0
        self._laws_ended: set[str] = set()
        self._ending = world.standing.ending
        self._keepers = len(world.standing.keepers)
        self._port_news = 0
        self._guilds_seen: dict[str, tuple[bool, dict[str, Any]]] = {}
        self._purses = _purses(world)
        self._institutions(world)
        self._announce_shocks(world)

    def in_step(self, world: World) -> bool:
        """False if the world has moved without this log being told."""
        return self.tick == world.tick and self.actions == len(world.actions)

    def observe(self, world: World) -> None:
        purses = _purses(world)
        actor, earned = None, 0
        if len(world.actions) > self.actions:
            actor = _actor(world)
            self._joined(world)
            came = world.actions[-1]["action"] == "arrive"
            if actor in purses and (came or actor in self._purses):
                self._player_trade(world, actor, purses[actor])
                earned = purses[actor]["coin"] - self._purses.get(actor, purses[actor])["coin"]
        self._contracts(world, earned)
        self._institutions(world)
        self._rule_changes(world)
        self._promise(world)
        self._port(world)
        self._guilds(world)
        if world.tick > self.tick:
            self._day(world)
        self._announce_shocks(world)
        self._arrivals(world)
        self._caravans = list(world.pending_caravans)
        self._purses = purses
        self.tick, self.actions = world.tick, len(world.actions)

    def _joined(self, world: World) -> None:
        came = world.actions[-1]["action"] == "arrive"  # by road, having joined in another town
        for player_id in [] if came else list(world.players)[self._here :]:
            text = f"{player_id} joined."
            self._add(world.tick, "player.joined", player_id, text, _by=players.account(player_id))
        self._here = len(world.players)
        latest = world.actions[-1]
        if latest["action"] == "sign_with":
            who, public = latest["player"], latest["args"]["public"]
            text = f"{who} signs what they do from now on, so nobody else can act as them."
            if "signed" in latest:
                text = f"{who} changed the key they sign with."
            self._add(world.tick, "player.signs", who, text, _by=players.account(who), key=public)
        elif latest["action"] == "unlock":
            who, why = latest["args"]["who"], latest["args"]["why"]
            text = (
                f"{who} no longer signs what they do. Whoever runs this world turned it off: {why}"
            )
            self._add(world.tick, "player.unlocked", who, text, _by=players.account(who), why=why)

    def _add(
        self,
        day: int,
        type_: str,
        subject: str | None,
        text: str,
        _by: str | None = None,
        **data: Any,
    ) -> None:
        """``_by`` is the account of the player it's about; shared worlds name them."""
        who = players.id_of(_by) if _by else None
        self.events.append(
            {
                "seq": len(self.events) + 1,
                "day": day,
                "type": type_,
                "subject": subject,
                "text": text,
                "data": data,
                **({"player": who} if who else {}),
            }
        )

    def _contracts(self, world: World, earned: int) -> None:
        # An action happens on today's date; a simulated day's news is dated that day.
        day = self.tick
        for c in world.contracts.contracts.values():
            before = self._status.get(c.id)
            if before is c.status:
                continue
            self._status[c.id] = c.status
            # Whoever gave a job back is no longer on it, so remember who had it.
            holder, self._holders[c.id] = self._holders.get(c.id) or c.accepted_by, c.accepted_by
            if before is None:
                self._add(day, "contract.posted", c.id, c.reason, **_terms(c))
                continue
            type_, text = _CONTRACT[c.status]
            # A transport job pays for what was still there to haul, which can be less than posted.
            paid = (
                {"paid": earned, "delivered": c.outcome["hauled"]} if "hauled" in c.outcome else {}
            )
            if "paid" in c.outcome:  # it can end by itself at night
                earned = c.outcome["paid"]
                paid = {"paid": earned, **{k: v for k, v in c.outcome.items() if k in _HOW}}
            who = world.display_names().get(c.requester, c.requester)
            guarded = "guarding " if c.kind is ContractKind.GUARD else ""
            job = f"{c.id} ({guarded}{c.qty} {_words(str(c.good))} for {who})"
            if c.kind is ContractKind.TRUCE:
                job = f"{c.id} (a truce for {who})"
                if "talks" in c.outcome:
                    text = "The talks {who} led for {job} failed."
                elif "held" in c.outcome:
                    text = "{who} was paid {paid} coin for {job}, which held for "
                    text += f"{c.outcome['held']} days."
            if c.kind is ContractKind.INVESTIGATE:
                job = f"{c.id} (who stole from {world.npcs[next(iter(c.beneficiaries))].name})"
                blamed = c.outcome.get("named") or c.outcome.get("accused")
                name = world.npcs[blamed].name if blamed else ""
                if "named" in c.outcome:
                    text = f"{{who}} found out {{job}}: it was {name}. That paid {{paid}} coin."
                elif blamed:
                    text = f"{{who}} blamed {name} on {{job}}, and it wasn't them."
                    paid = {"accused": blamed}
            if c.status is Status.CANCELLED and world.quiet is not None:
                text = "{job} was withdrawn: the town has gone quiet."
            if "kept" in c.outcome and c.outcome["kept"] < c.qty:
                kept_safe = f"{c.outcome['kept']} of {c.qty} {_words(str(c.good))}"
                text = f"{{who}} kept {kept_safe} safe on {c.id} and was paid {{paid}} coin."
            sentence = text.format(job=job, paid=earned, who=_called(holder))
            self._add(day, type_, c.id, sentence, holder, **_terms(c), **paid)

    def _institutions(self, world: World) -> None:
        news: list[InstitutionEvent] = world.institution_events[self._institution_events :]
        if not news:
            return
        self._institution_events = len(world.institution_events)
        names = {**_names(world), **world.display_names()}
        for e in news:
            text = e.render(names).removeprefix(f"Day {e.tick}: ")
            who = next((e.facts[k] for k in ("holder", "judge", "founder") if k in e.facts), None)
            self._add(e.tick, f"institution.{e.kind}", e.institution, text, who, **e.facts)

    def _rule_changes(self, world: World) -> None:
        for c in rule_record(world)[self._rules :]:
            data = {k: c[k] for k in ("before", "after", "proposal", "until") if c[k] is not None}
            text = f"A vote on the rules carried. {c['text']}"
            self._add(c["day"], "rule.changed", c["rule"], text, **data)
        self._rules = len(world.rule_changes)
        for law in laws(world):
            if law["ended"] is None or law["proposal"] in self._laws_ended:
                continue
            self._laws_ended.add(law["proposal"])
            how = "is up" if law["status"] == "ended" else "was replaced"
            text = f"The law from {law['proposal']} {how}. {law['result']}"
            keys = ("proposal", "status", "became", "aim", "before", "during", "reached")
            self._add(law["ended"], "law.ended", law["rule"], text, **{k: law[k] for k in keys})

    def _promise(self, world: World) -> None:
        s = world.standing
        new = s.keepers[self._keepers :]
        for day, type_, text, data in promise_news(s.ending, self._ending, new, world.tick):
            self._add(day, type_, None, text, **data)
        self._ending, self._keepers = s.ending, len(s.keepers)

    def _port(self, world: World) -> None:
        news = world.port.news[self._port_news :] if world.port else []
        for n in news:
            self._add(n["day"], n["type"], n["partner"], n["text"], **n["data"])
        self._port_news += len(news)

    def _guilds(self, world: World) -> None:
        """Guilds that players founded, changed or closed."""
        for gid, g in world.guilds.items():
            if g.founder is None:
                continue
            terms = {"dues_rate": g.dues_rate, **{k: getattr(g.policy, k) for k in GUILD_TERMS}}
            before, now = self._guilds_seen.get(gid), (g.is_open, terms)
            if now == before:
                continue
            self._guilds_seen[gid] = now
            who = _called(g.founder)
            if before is None:
                text = f"{who} founded {g.name}, with dues of {g.dues_rate:.0%}."
                self._add(
                    self.tick, "guild.founded", gid, text, g.founder, founder=g.founder, **terms
                )
            elif not g.is_open:
                self._add(self.tick, "guild.closed", gid, f"{who} closed {g.name}.", g.founder)
            else:
                text = f"{who} changed what {g.name} charges or offers."
                self._add(self.tick, "guild.changed", gid, text, g.founder, **terms)

    def _day(self, world: World) -> None:
        stats = world.stats[-1]
        for t in stats.stolen:
            text = f"{t.qty} {_words(str(t.good))} went missing from {world.npcs[t.victim].name}."
            self._add(stats.tick, "theft", t.victim, text, good=str(t.good), qty=t.qty)
        self._add(
            stats.tick,
            "day.ended",
            None,
            f"Day {stats.tick} ended.",
            prices={str(g): round(p, 2) for g, p in world.prices.items()},
            hungry=stats.hungry_npcs,
        )

    def _announce_shocks(self, world: World) -> None:
        """Shocks that have started or ended by today. One that hasn't started is never mentioned,
        nor is how long one will last: nobody in the world could know (#93)."""
        for i, s in enumerate(world.modifiers.shocks):
            for what, day in (("started", s.start), ("ended", s.end)):
                if day > world.tick or (i, what) in self._shocks:
                    continue
                self._shocks.add((i, what))
                self._add(
                    day,
                    f"shock.{what}",
                    str(s.site) if s.site else None,
                    f"{s.name} {'began' if what == 'started' else 'is over'}.",
                    name=s.name,
                    effect=str(s.effect),
                    factor=s.factor,
                    **({"good": str(s.good)} if s.good else {}),
                )

    def _player_trade(self, world: World, who: str, purse: dict[str, int]) -> None:
        entry = world.actions[-1]
        if entry["action"] == "give":
            to, what, qty = (entry["args"][k] for k in ("to", "what", "qty"))
            text = f"{_called(who)} gave {to} {qty} {_words(what)}."
            self._add(world.tick, "player.gave", what, text, who, to=to, qty=qty)
            return
        if entry["action"] in ("set_off", "arrive"):
            left, args = entry["action"] == "set_off", entry["args"]
            town = args["to"] if left else args["origin"]
            text = f"{_called(who)} {'left for' if left else 'arrived from'} {_words(town)}."
            what = "player.left" if left else "player.arrived"
            self._add(world.tick, what, town, text, who, load=args["load"])
            return
        verb = {"buy": "bought", "sell": "sold", "caravan": "ordered"}.get(entry["action"])
        if verb is None:
            return
        good = str(entry["args"]["good"])
        coin = abs(purse["coin"] - self._purses[who]["coin"])
        if verb == "ordered":
            arrives, _, qty, _ = world.pending_caravans[-1]
            self._add(
                world.tick,
                "caravan.ordered",
                good,
                f"{_called(who)} ordered {qty} {_words(good)} for {coin} coin, "
                f"due on day {arrives}.",
                who,
                qty=qty,
                coin=coin,
                arrives=arrives,
            )
            return
        qty = abs(purse.get(good, 0) - self._purses[who].get(good, 0))
        text = f"{_called(who)} {verb} {qty} {_words(good)} for {coin} coin."
        self._add(world.tick, f"player.{verb}", good, text, who, qty=qty, coin=coin)

    def _arrivals(self, world: World) -> None:
        for arrives, good, qty, owner in self._caravans:
            if arrives <= world.tick:
                text = f"A caravan arrived with {qty} {_words(good)}."
                self._add(arrives, "caravan.arrived", good, text, owner, qty=qty)


def _actor(world: World) -> str:
    """The account behind the latest action."""
    latest = world.actions[-1]
    who = latest.get("player")
    if latest["action"] in ("set_off", "arrive"):  # the realm moves whoever travels
        who = latest["args"].get("who")
    return PLAYER if who is None else players.account(who)


def _called(account: str | None) -> str:
    return players.id_of(account or "") or "The player"


def _names(world: World) -> dict[str, str]:
    return {a: _called(a) for a in _accounts(world)}


def _accounts(world: World) -> list[str]:
    return [players.account(p) for p in world.players] if world.shared else [PLAYER]


def _purses(world: World) -> dict[str, dict[str, int]]:
    """What each player holds. Everyone's, because several of them can be paid in a day."""
    balance = world.ledger.balance
    return {
        a: {"coin": balance(a, Asset.COIN), **{str(g): balance(a, g) for g in world.goods}}
        for a in _accounts(world)
    }


def _terms(c: Contract) -> dict[str, Any]:
    return {
        "kind": str(c.kind),
        "good": str(c.good),
        "qty": c.qty,
        "reward": c.reward,
        "deadline": c.deadline_tick,
    }


def _words(good: str) -> str:
    return good.replace("_", " ")

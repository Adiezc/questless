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
from questless.contracts.model import Status
from questless.laws import laws
from questless.sim.entities import PLAYER
from questless.sim.institutions import Event as InstitutionEvent
from questless.sim.ledger import Asset
from questless.steering import rule_record

if TYPE_CHECKING:
    from questless.contracts.model import Contract
    from questless.sim.world import World

FORMAT = "questless-events/1"

# How a contract's change of status is announced: (type, sentence).
_CONTRACT = {
    Status.ACCEPTED: ("contract.accepted", "The player took on {job}."),
    Status.OPEN: ("contract.abandoned", "The player gave back {job}; it is open again."),
    Status.FULFILLED: ("contract.delivered", "The player finished {job} and was paid {paid} coin."),
    Status.EXPIRED: ("contract.expired", "Time ran out for {job}."),
    Status.CANCELLED: ("contract.withdrawn", "{job} was withdrawn: the need went away."),
}


class EventLog:
    """Follows one world. Call ``observe`` after every simulated day and every player action."""

    def __init__(self, world: World) -> None:
        self.events: list[dict[str, Any]] = []
        self.tick = world.tick
        self.actions = len(world.actions)
        self._status: dict[str, Status] = {}
        self._shocks: set[tuple[int, str]] = set()  # (index, "started" | "ended") announced
        self._caravans = list(world.pending_caravans)
        self._institution_events = 0
        self._rules = 0
        self._laws_ended: set[str] = set()
        self._guilds_seen: dict[str, tuple[bool, dict[str, Any]]] = {}
        self._purse = _purse(world)
        self._institutions(world)
        self._announce_shocks(world)

    def in_step(self, world: World) -> bool:
        """False if the world has moved without this log being told."""
        return self.tick == world.tick and self.actions == len(world.actions)

    def observe(self, world: World) -> None:
        purse = _purse(world)
        if len(world.actions) > self.actions:
            self._player_trade(world, purse)
        self._contracts(world, purse["coin"] - self._purse["coin"])
        self._institutions(world)
        self._rule_changes(world)
        self._guilds(world)
        if world.tick > self.tick:
            self._day(world)
        self._announce_shocks(world)
        self._arrivals(world)
        self._caravans = list(world.pending_caravans)
        self._purse = purse
        self.tick, self.actions = world.tick, len(world.actions)

    def _add(self, day: int, type_: str, subject: str | None, text: str, **data: Any) -> None:
        self.events.append(
            {
                "seq": len(self.events) + 1,
                "day": day,
                "type": type_,
                "subject": subject,
                "text": text,
                "data": data,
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
            if before is None:
                self._add(day, "contract.posted", c.id, c.reason, **_terms(c))
                continue
            type_, text = _CONTRACT[c.status]
            # A transport job pays for what was still there to haul, which can be less than posted.
            paid = (
                {"paid": earned, "delivered": c.outcome["hauled"]} if "hauled" in c.outcome else {}
            )
            who = world.display_names().get(c.requester, c.requester)
            job = f"{c.id} ({c.qty} {_words(str(c.good))} for {who})"
            sentence = text.format(job=job, paid=earned)
            self._add(day, type_, c.id, sentence, **_terms(c), **paid)

    def _institutions(self, world: World) -> None:
        news: list[InstitutionEvent] = world.institution_events[self._institution_events :]
        if not news:
            return
        self._institution_events = len(world.institution_events)
        names = {PLAYER: "The player", **world.display_names()}
        for e in news:
            text = e.render(names).removeprefix(f"Day {e.tick}: ")
            self._add(e.tick, f"institution.{e.kind}", e.institution, text, **e.facts)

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
            who = "The player" if g.founder == PLAYER else g.founder
            if before is None:
                text = f"{who} founded {g.name}, with dues of {g.dues_rate:.0%}."
                self._add(self.tick, "guild.founded", gid, text, founder=g.founder, **terms)
            elif not g.is_open:
                self._add(self.tick, "guild.closed", gid, f"{who} closed {g.name}.")
            else:
                text = f"{who} changed what {g.name} charges or offers."
                self._add(self.tick, "guild.changed", gid, text, **terms)

    def _day(self, world: World) -> None:
        stats = world.stats[-1]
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

    def _player_trade(self, world: World, purse: dict[str, int]) -> None:
        entry = world.actions[-1]
        verb = {"buy": "bought", "sell": "sold", "caravan": "ordered"}.get(entry["action"])
        if verb is None:
            return
        good = str(entry["args"]["good"])
        coin = abs(purse["coin"] - self._purse["coin"])
        if verb == "ordered":
            arrives, _, qty = world.pending_caravans[-1]
            self._add(
                world.tick,
                "caravan.ordered",
                good,
                f"The player ordered {qty} {_words(good)} for {coin} coin, due on day {arrives}.",
                qty=qty,
                coin=coin,
                arrives=arrives,
            )
            return
        qty = abs(purse.get(good, 0) - self._purse.get(good, 0))
        text = f"The player {verb} {qty} {_words(good)} for {coin} coin."
        self._add(world.tick, f"player.{verb}", good, text, qty=qty, coin=coin)

    def _arrivals(self, world: World) -> None:
        for arrives, good, qty in self._caravans:
            if arrives <= world.tick:
                text = f"A caravan arrived with {qty} {_words(good)}."
                self._add(arrives, "caravan.arrived", good, text, qty=qty)


def _purse(world: World) -> dict[str, int]:
    balance = world.ledger.balance
    return {
        "coin": balance(PLAYER, Asset.COIN),
        **{str(g): balance(PLAYER, g) for g in world.goods},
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

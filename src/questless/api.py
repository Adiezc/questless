# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""Public Python API: one object to run a world, act as the player and inspect what happened.

    from questless import Simulation

    sim = Simulation.from_scenario("scenarios/iron_shortage.toml")
    sim.run_until_contract()
    c = sim.contracts(status="open")[0]
    print(c.reason)
    print("\\n".join(sim.explain(c.id)))
    sim.accept(c.id)
    sim.caravan(str(c.good), c.qty)
    sim.step(sim.config.contracts.caravan_days)
    sim.deliver(c.id)

Everything that changes the world goes through the action log, so ``save``/``load`` and replay
reproduce a session exactly. The returned contract and entity objects are live views: read them,
don't mutate them.
"""

from __future__ import annotations

import contextlib
import copy
import dataclasses
from collections import Counter
from datetime import date
from pathlib import Path
from typing import Any

from questless import audit as checks
from questless import bugreport, laws, persistence, pieces, promise, signing, snapshot, steering
from questless import story as desk
from questless.attribution import CauseTester, TestedCause
from questless.bundled import find_scenario
from questless.charter import GUILD_TERMS
from questless.config import ConfigError, ScenarioConfig, load_scenario
from questless.contracts import cases, causes
from questless.contracts.model import Contract, ContractKind, Status
from questless.contracts.provenance import series, verify, verify_chain
from questless.contracts.summary import summarise
from questless.events import EventLog, visible
from questless.metrics import timeseries
from questless.player import ActionError, Quote, apply_action, quote_contract
from questless.sim import founded, players, posts
from questless.sim import institutions as inst_kit
from questless.sim import port as harbour
from questless.sim.appeals import Appeal, AppealStatus
from questless.sim.entities import NEWCOMERS, PLAYER
from questless.sim.ledger import Asset
from questless.sim.roads import ROAD_ACTIONS
from questless.sim.world import World, build_world
from questless.tales import Tale, tales

# What people keep to themselves in a world with ``[theft]``.
_PRIVATE = frozenset({"state", "coin", "goods", "at_site", "hunger", "needs"})


class UnknownIdError(KeyError):
    def __str__(self) -> str:
        return str(self.args[0])


class Simulation:
    def __init__(self, world: World) -> None:
        self.world = world
        self._twin: tuple[str, World] | None = None  # (state hash, replay) cache for verify()
        self._log: EventLog | None = None  # follows the world once events() has been called
        self._tester: tuple[str, CauseTester] | None = None  # the same, for tested_causes()

    # --- construction ---------------------------------------------------------------------------

    @classmethod
    def from_scenario(
        cls, scenario: str | Path | ScenarioConfig, *, seed: int | None = None
    ) -> Simulation:
        """``scenario`` is a path to a TOML file, a built-in world's name such as
        ``"iron_shortage"``, or a parsed config."""
        cfg = (
            scenario
            if isinstance(scenario, ScenarioConfig)
            else load_scenario(find_scenario(scenario))
        )
        if seed is not None:
            cfg = dataclasses.replace(cfg, seed=seed)
        return cls(build_world(cfg))

    @classmethod
    def load(cls, path: str | Path, *, quick: bool = False) -> Simulation:
        """Open a save by replaying it from day 0, which proves that nothing in it was changed.
        ``quick`` starts from the copy ``save(path, quick=True)`` left beside it, if it fits: fast
        for an old world, but whoever could write that file is trusted."""
        if not quick:
            return cls(persistence.load(path))
        world, log = persistence.resume(path)
        sim = cls(world)
        sim._log = log
        return sim

    def save(self, path: str | Path, *, quick: bool = False) -> Path:
        """Write a save. ``quick`` also leaves a copy of the world beside it, ending in
        ``.snapshot``, for ``load(path, quick=True)``."""
        saved = persistence.save(self.world, path)
        if quick:
            self.save_snapshot(path)
        return saved

    def save_snapshot(self, path: str | Path) -> None:
        """Leave a copy of the world as it is now beside the save at ``path``."""
        self._events()
        assert self._log is not None
        snapshot.write(Path(path), self.world, self._log)

    def bug_report(self, note: str, observation: dict[str, Any] | None = None) -> dict[str, Any]:
        """A self-replaying bug report: this run's save, plus what you saw as a checkable
        observation such as ``{"metric": ["price", "tools"], "tick": 74, "op": ">=",
        "value": 60}``. Check it later with ``questless repro``."""
        return bugreport.write(self.world, note, observation)

    # --- time -----------------------------------------------------------------------------------

    @property
    def config(self) -> ScenarioConfig:
        """The scenario's rules as a player sees them: the shock schedule is left out (#93), so a
        player can't buy ahead of a disaster nobody in town could know about. ``shocks()`` lists
        the ones that have started. The full config is ``world.config``, and
        ``world.original`` is the one it began with, before any votes on its rules. Start another
        run from that one: a changed one may not load."""
        return dataclasses.replace(self.world.config, shocks=())

    def shocks(self) -> list[dict[str, Any]]:
        """Shocks announced so far: those that have started, scenario or user. How long one will
        last isn't announced; ``ended`` is the day it ended, once it has."""
        return [
            {
                "name": s.name,
                "effect": str(s.effect),
                "site": str(s.site) if s.site else None,
                "started": s.start,
                "ended": s.end if s.end <= self.day else None,
                **({"good": str(s.good)} if s.good else {}),
            }
            for s in self.world.modifiers.shocks
            if s.start <= self.day
        ]

    @property
    def day(self) -> int:
        return self.world.tick

    def step(self, days: int = 1) -> list[str]:
        """Advance ``days``; returns the ids of contracts posted meanwhile."""
        created: list[str] = []
        if days < 0:
            raise ValueError("Days must be non-negative")

        for _ in range(days):
            for action, args in steering.due(
                self.world
            ):  # here, so events() sees each as an action
                with contextlib.suppress(ActionError):  # the budget or the limits say no
                    self.act(action, **args)
            log = self._following()
            self.world.step()
            if log is not None:
                log.observe(self.world)
            report = self.world.stats[-1].contracts
            if report is not None:
                created += report.created
        return created

    def run_until_contract(self, max_days: int = 60) -> str | None:
        """Advance until a new contract is posted (or ``max_days`` pass). Returns its id."""
        for _ in range(max_days):
            if created := self.step():
                return created[0]
        return None

    def events(self, since: int = 0) -> list[dict[str, Any]]:
        """What happened in this world, oldest first, after event number ``since``. The format is
        stable and documented in docs/GAME_API.md. The first call on a world already under way
        replays it once to collect the past; after that it costs nothing extra. Raises
        ``NotReplayable`` if that replay doesn't reach this world."""
        return copy.deepcopy(self._events()[max(since, 0) :])

    def event_count(self) -> int:
        """The number of the latest event, 0 if there are none."""
        return len(self._events())

    def _events(self) -> list[dict[str, Any]]:
        log = self._following()
        if log is None:
            log = self._log = self._replayed_log()
        return log.events

    def _following(self) -> EventLog | None:
        """The event log, or ``None`` if there is none or the world moved without it (someone
        called ``world.step()`` directly); ``events()`` then builds a fresh one."""
        if self._log is not None and not self._log.in_step(self.world):
            self._log = None
        return self._log

    def _replayed_log(self) -> EventLog:
        if self.world.tick == 0 and not self.world.actions:
            return EventLog(self.world)
        logs: list[EventLog] = []

        def watch(world: World) -> None:
            if logs:
                logs[0].observe(world)
            else:
                logs.append(EventLog(world))

        checks.rebuild(self.world, watch)
        return logs[0]

    # --- several players -------------------------------------------------------------------------

    def join(self, player_id: str, *, with_role: bool = False) -> Seat:
        """Add a player to a world with ``[players]`` (docs/SHARED_WORLDS.md) and get their seat.
        ``with_role`` allows an id that ``[steering]`` gives a part to."""
        self.act("join", player_id=player_id, **({"with_role": True} if with_role else {}))
        return Seat(self, player_id)

    def seat(self, player_id: str) -> Seat:
        """The seat of somebody who has joined."""
        if player_id not in self.world.players:
            raise UnknownIdError(f"unknown player {player_id!r}")
        return Seat(self, player_id)

    def players(self) -> list[dict[str, Any]]:
        """Everyone who has joined. Empty in a solo world. A seat's list leaves out when each was
        ``last_seen``, because it would tell who had just voted or traded."""
        world = self.world
        out = []
        for p in world.players.values():
            me = players.account(p.id)
            post = posts.held_by(world, me)
            out.append(
                {
                    "id": p.id,
                    "joined": p.joined,
                    "last_seen": p.last_seen,
                    "reputation": {g.id: g.reputation.get(me, 0) for g in world.guilds.values()},
                    "may_hold": players.job_limit(world, me),
                    "accepted": self._accepted(me),
                    **({"in_town": not p.away} if world.config.traders is not None else {}),
                    "post": post.id if post else None,
                    "institutions": [i.id for i in world.institutions.values() if i.founder == me],
                    "guilds": [g.id for g in world.guilds.values() if g.founder == me],
                    "signs": self._signer(p.id).public is not None,
                }
            )
        return out

    def _accepted(self, account: str) -> list[str]:
        return [c.id for c in self.contracts("accepted") if c.accepted_by == account]

    @property
    def _me(self) -> str:
        """The account of the player whose view this is."""
        if self.world.shared:
            raise ActionError("several people share this world, so say who: sim.seat(player_id)")
        return PLAYER

    @property
    def _id(self) -> str | None:
        return None

    # --- player actions -------------------------------------------------------------------------

    def act(self, action: str, **args: Any) -> Any:
        """Take a player action by name. The methods below are the same thing, one per action. In a
        world that several people share, this is whoever runs it: see ``join``."""
        return self._act(None, action, args)

    def _act(
        self,
        player: str | None,
        action: str,
        args: dict[str, Any],
        signed: dict[str, str] | None = None,
    ) -> Any:
        for name in ("player", "signed"):  # or somebody could act as another player
            if name in args:
                raise ActionError(f"an action has no argument called {name!r}")
        if action in ROAD_ACTIONS:  # or goods could arrive that no town had sent
            raise ActionError(f"only the realm this town belongs to does that ({action})")
        if action in harbour.LETTERS:  # or goods could arrive that no partner had sent
            raise ActionError(f"only a partner's signed letter does that ({action})")
        return self._apply(player, action, args, signed)

    def _apply(
        self,
        player: str | None,
        action: str,
        args: dict[str, Any],
        signed: dict[str, str] | None = None,
    ) -> Any:
        log = self._following()
        result = apply_action(self.world, action, player=player, signed=signed, **args)
        if log is not None:
            log.observe(self.world)
        return result

    def ready(self) -> None:
        """In a shared world: this player is done for today. It counts as being there."""
        self.act("ready")

    def accept(self, contract_id: str) -> str:
        return self.act("accept", contract_id=contract_id)

    def buy(self, good: str, qty: int) -> int:
        return self.act("buy", good=good, qty=qty)

    def sell(self, good: str, qty: int) -> int:
        return self.act("sell", good=good, qty=qty)

    def give(self, to: str, what: str, qty: int) -> int:
        """In a shared world with ``may_give``: give another player coin (``what="coin"``) or a
        good. You must still hold the coin you started with afterwards (docs/SHARED_WORLDS.md)."""
        return self.act("give", to=to, what=what, qty=qty)

    def caravan(self, good: str, qty: int) -> int:
        return self.act("caravan", good=good, qty=qty)

    def deliver(self, contract_id: str) -> str:
        return self.act("deliver", contract_id=contract_id)

    def abandon(self, contract_id: str) -> str:
        return self.act("abandon", contract_id=contract_id)

    def guard(self, contract_id: str, hands: int) -> int:
        """On a guard job, lead this many armed hands from today. Returns how many can set out."""
        return self.act("guard", contract_id=contract_id, hands=hands)

    def look_into(self, contract_id: str, lead: str) -> Any:
        """On an investigation, follow one lead: "trade", "hunger", "market", "tools" or "name". One
        a day, and each takes a share off the pay. Returns what is true of the thief."""
        return self.act("look_into", contract_id=contract_id, lead=lead)

    def accuse(self, contract_id: str, npc_id: str) -> bool:
        """End an investigation by naming one of its ``suspects``. Returns whether it was them."""
        return self.act("accuse", contract_id=contract_id, npc_id=npc_id)

    def propose_toll(self, contract_id: str, toll: int) -> dict[str, bool]:
        """On a truce job, name a toll in coin a day, once a day. Returns whether the ``crew`` and
        the ``owners`` would live with it. If both would, the truce begins."""
        return self.act("propose_toll", contract_id=contract_id, toll=toll)

    def suspects(self, contract_id: str) -> list[dict[str, Any]]:
        """Whom an investigation hasn't ruled out yet, with what each lead would say of them. Empty
        once it's closed, and for other jobs."""
        c = self.contract(contract_id)
        if c.kind is not ContractKind.INVESTIGATE or not c.live:
            return []
        left = cases.suspects(self.world, c)
        return [{"id": p, "full_name": self.world.npcs[p].name, **f} for p, f in left.items()]

    def shock(
        self,
        effect: str,
        factor: float,
        duration: int,
        name: str,
        site: str | None = None,
        good: str | None = None,
    ) -> str:
        return self.act(
            "shock",
            effect=effect,
            factor=factor,
            duration=duration,
            name=name,
            site=site,
            **({"good": good} if good is not None else {}),
        )

    def found(self, institution_id: str, charter: dict[str, Any]) -> str:
        """Start a bank, court, university or mixture of them (docs/INSTITUTIONS.md)."""
        return self.act("found", institution_id=institution_id, charter=charter)

    def found_guild(self, guild_id: str, charter: dict[str, Any]) -> str:
        """Start a guild of your own (docs/GUILDS.md). ``guild(guild_id)`` shows how it's doing."""
        return self.act("found_guild", guild_id=guild_id, charter=charter)

    def run_guild(self, guild_id: str, **terms: Any) -> str:
        """Change your guild's ``dues_rate`` or what it offers, from today."""
        return self.act("run_guild", guild_id=guild_id, **terms)

    def close_guild(self, guild_id: str) -> str:
        """Close your guild. You get back at most what you put in."""
        return self.act("close_guild", guild_id=guild_id)

    def support(self, institution_id: str, coin: int) -> str:
        return self.act("support", institution_id=institution_id, coin=coin)

    def rescue(self, appeal_id: str, coin: int) -> int:
        """Answer an appeal, in full or in part. Returns the coin it still needs."""
        return self.act("rescue", appeal_id=appeal_id, coin=coin)

    def close(self, institution_id: str) -> str:
        return self.act("close", institution_id=institution_id)

    # --- the story desk -------------------------------------------------------------------------

    def press(
        self,
        pressure: str,
        days: int,
        why: str,
        strength: float = 1.0,
        *,
        by: str | None = None,
        check: dict[str, Any] | None = None,
    ) -> str:
        """As the storyteller, start a pressure today (docs/STORY_DESK.md). In a world with
        ``[steering]``, ``by`` says who is asking. ``check`` is a game master's d20 check:
        ``{"attempt": "...", "difficulty": 15, "modifier": 4}`` (docs/STEERING.md)."""
        extra = {k: v for k, v in (("by", by), ("check", check)) if v is not None}
        return self.act("press", pressure=pressure, days=days, why=why, strength=strength, **extra)

    def propose(self, by: str, pressure: str, days: int, why: str, strength: float = 1.0) -> str:
        """Put a pressure to the vote; returns the proposal's id. If it carries, it starts by
        itself on the day voting closes, as far as the budget allows (docs/STEERING.md)."""
        return self.act("propose", by=by, pressure=pressure, days=days, why=why, strength=strength)

    def propose_rule(
        self,
        by: str,
        rule: str,
        value: Any,
        why: str,
        aim: dict[str, Any] | None = None,
        days: int | None = None,
    ) -> str:
        """Ask for one of the world's rules to change, such as ``town.market_tax``, where
        ``[steering.vote.rules]`` allows it; returns the proposal's id. If it carries, it holds from
        when the day voting closes runs (docs/STEERING.md).
        An ``aim`` and ``days`` make it a law that ends by itself and is judged on its aim."""
        extra = {k: v for k, v in (("aim", aim), ("days", days)) if v is not None}
        return self.act("propose_rule", by=by, rule=rule, value=value, why=why, **extra)

    def law_effect(self, proposal: str) -> laws.LawEffect:
        """Whether a law with an aim made the difference: the run replayed with and without it,
        several times each. Seven replays up to the day it ended, so it can take seconds. Raises
        ``NotReplayable`` like ``verify``."""
        self._no_letters()
        self._replayed()
        try:
            return laws.effect(self.world, proposal)
        except ConfigError as exc:
            raise ActionError(str(exc)) from exc

    def vote(self, by: str, proposal: str, yes: bool) -> str:
        return self.act("vote", by=by, proposal=proposal, yes=yes)

    def steering(self) -> dict[str, Any]:
        """Who decides what happens to this world: in words, as rules, and every vote so far.
        Safe to show players. A proposal says how long its pressure would last, so in a world
        that votes everyone knows that beforehand."""
        rules = self.world.config.steering
        return {
            "who": steering.describe(self.world),
            "rules": steering.steering_dict(rules) if rules else {},
            "proposals": steering.proposals(self.world),
            "rules_by_vote": steering.rules_by_vote(self.world),
            "rights": steering.rights(self.world),
            "rule_changes": steering.rule_record(self.world),
            "laws": laws.laws(self.world),
        }

    def promise(self, today: date | None = None) -> dict[str, Any]:
        """What this world's players are owed if whoever runs it stops, in words and as settings,
        and how that stands on the real day ``today`` (docs/OUTLIVING.md). Safe to show players."""
        return dict(promise.public(self.world, today or promise.today()))

    def play(self, plan: desk.StoryPlan, days: int) -> list[desk.PlannedPress]:
        """Run ``days`` days, starting each of ``plan``'s pressures on its day (counted from the
        start of the world). Returns the ones the run didn't reach; to carry on later, play a
        ``StoryPlan`` made of those."""
        end = self.day + days
        if plan.presses and plan.presses[0].day < self.day:
            raise ValueError(f"the plan starts on day {plan.presses[0].day}, which has passed")
        for p in plan.presses:
            if p.day >= end:
                break
            self.step(p.day - self.day)
            try:
                self.press(
                    p.pressure,
                    p.days,
                    p.why,
                    p.strength,
                    by=plan.by,
                    check=dict(p.check) if p.check is not None else None,
                )
            except ActionError as exc:
                raise ActionError(f"{plan.name}, day {p.day}: {exc}") from exc
        self.step(end - self.day)
        return [p for p in plan.presses if p.day >= end]

    def story(self) -> list[dict[str, Any]]:
        """Every pressure a storyteller has started, with the reason and the quests that name it.
        Safe to show players: a running one has no end date or price."""
        return desk.public_record(self.world)

    def story_effect(self) -> dict[str, Any]:
        """This run beside the same run with none of the storyteller's pressures: quests posted and
        days people spent hungry. It covers what evidence chains can't, such as trouble long after
        a pressure ended. It's one pair of runs, and small changes move quests around, so read
        large differences, not small ones. Raises ``NotReplayable`` like ``verify``."""
        self._no_letters()
        self._replayed()
        twin, lost_actions = checks.without_story(self.world)

        def count(world: World) -> dict[str, int]:
            return {
                "quests": len(world.contracts.contracts),
                "hungry_days": sum(s.hungry_npcs for s in world.stats),
            }

        return {
            "with": count(self.world),
            "without": count(twin),
            "player_actions_lost": lost_actions,
        }

    def story_desk(self) -> dict[str, Any]:
        """The storyteller's own view: points in hand and what each pressure would cost. Don't show
        it to players while a pressure is running, because the points spent give away its length."""
        rules = self.world.config.story
        if rules is None:
            raise ValueError("this world has no story desk (its scenario needs a [story] table)")
        return {
            "points": desk.balance(self.world),
            "refill": rules.refill,
            "most_saved": rules.most_saved,
            "running": [
                {"pressure": p.pressure, "until": p.tick + p.days}
                for p in self.world.pressures
                if self.day < p.tick + p.days
            ],
            "at_once": rules.at_once,
            "pressures": {
                pid: {
                    "name": p.name,
                    "days": list(p.days),
                    "points_a_day": desk.cost(self.world, p, 1),
                    "most_points": desk.cost(self.world, p, p.days[1]),
                }
                for pid, p in rules.pressures.items()
            },
        }

    # --- institutions ---------------------------------------------------------------------------

    def institutions(self) -> dict[str, dict[str, Any]]:
        """Every institution and its latest books."""
        out = {}
        for inst_id, inst in sorted(self.world.institutions.items()):
            books = next(
                (
                    s.institutions[inst_id]
                    for s in reversed(self.world.stats)
                    if inst_id in s.institutions
                ),
                None,
            )
            out[inst_id] = {
                "name": inst.charter.name,
                "duties": list(inst.charter.duties),
                "founder": inst.founder,
                "standing": str(inst.standing),
                "staff": [self.world.npcs[n].name for n in inst.staff],
                "title": inst.charter.staff.title,
                "seats": inst.charter.staff.seats,
                "player_has_post": inst.desk is not None
                and (self._id is None or inst.desk.holder == self._me),
                **(
                    {"post_holder": players.id_of(inst.desk.holder) if inst.desk else None}
                    if self.world.shared
                    else {}
                ),
                "cash": inst_kit.cash(self.world, inst),
                "owed_to_customers": inst.owed,
                "lent_out": inst.lent_out,
                "members": len(inst.members),
                "readers": len({n for s in inst.stories.values() for n in s.readers}),
                "books": dataclasses.asdict(books) if books else None,
            }
        return out

    def take_post(self, institution_id: str) -> str:
        """Take a seat at an institution, such as judge. Returns the job's title."""
        return self.act("take_post", institution_id=institution_id)

    def leave_post(self) -> str:
        """Give the seat back to the deputy."""
        return self.act("leave_post")

    def agenda(self) -> list[dict[str, Any]]:
        """What is waiting today in the post the player holds: the facts, the choices and what the
        usual rule would do, and what the player has ``decided`` so far. Empty without a post."""
        inst = posts.held_by(self.world, self._me)
        if inst is None:
            return []
        assert inst.desk is not None
        made = inst.desk.decisions
        return [
            {
                **dataclasses.asdict(q),
                "name": self.world.npcs[q.person].name if q.person else None,
                "decided": dataclasses.asdict(made[q.id]) if q.id in made else None,
            }
            for q in posts.agenda(self.world, inst)
        ]

    def decide(
        self, question: str, choice: str, pay_now: int | None = None, days: int | None = None
    ) -> str:
        """Decide something on today's ``agenda``. Anything left is done by the usual rule."""
        return self.act("decide", question=question, choice=choice, pay_now=pay_now, days=days)

    def post_record(self, institution_id: str) -> checks.PostRecord:
        """How the player's decisions there turned out, beside a replay where the usual rule
        decided. It's one pair of runs, so it shows what happened, not how good a rule is."""
        self._no_letters()
        self._institution(institution_id)
        return checks.without_decisions(self.world, institution_id, self._id)

    def institution_news(self, institution_id: str | None = None) -> list[str]:
        """What happened at the institutions, oldest first, as sentences."""
        if institution_id is not None:
            self._institution(institution_id)
        here = {players.account(p): p for p in self.world.players}
        names = {PLAYER: "The player", **here, **self.world.display_names()}
        return [
            e.render(names)
            for e in self.world.institution_events
            if institution_id in (None, e.institution)
        ]

    def why_failed(self, institution_id: str) -> list[str]:
        """Why an institution failed, root causes first; ``[]`` if it hasn't."""
        why = self._institution(institution_id).why
        return [e.render(self.world.display_names()) for e in why]

    def verify_failure(self, institution_id: str) -> list[str]:
        """Re-measure every number in ``why_failed`` from the books; ``[]`` means they hold."""
        why = self._institution(institution_id).why
        return verify_chain(self.world, why, why[-1].tick) if why else []

    def appeals(self, status: str | None = None) -> list[Appeal]:
        """Calls for help from institutions in trouble, oldest first."""
        found = self.world.appeals.values()
        return [a for a in found if status is None or a.status is AppealStatus(status)]

    def explain_appeal(self, appeal_id: str) -> list[str]:
        """Why an institution is asking, root causes first."""
        return [e.render(self.world.display_names()) for e in self._appeal(appeal_id).why]

    def verify_appeal(self, appeal_id: str) -> list[str]:
        """Re-measure every number in ``explain_appeal``; ``[]`` means they hold."""
        why = self._appeal(appeal_id).why
        return verify_chain(self.world, why, why[-1].tick)

    def helped(self, institution_id: str) -> int:
        """Coin the player has put into an institution, in rescues and gifts. In a shared world, a
        seat counts its own player's coin and the simulation counts everybody's."""
        self._institution(institution_id)
        return checks.help_given(self.world, institution_id, self._id)

    def without_help(self, institution_id: str) -> checks.WithoutHelp:
        """What would have happened to an institution by today without the player's coin."""
        self._no_letters()
        self._institution(institution_id)
        self._replayed()
        return checks.without_help(self.world, institution_id, self._id)

    def _appeal(self, appeal_id: str) -> Appeal:
        try:
            return self.world.appeals[appeal_id]
        except KeyError:
            raise UnknownIdError(f"unknown appeal {appeal_id!r}") from None

    def _institution(self, institution_id: str) -> inst_kit.Institution:
        try:
            return self.world.institutions[institution_id]
        except KeyError:
            raise UnknownIdError(f"unknown institution {institution_id!r}") from None

    # --- contracts ------------------------------------------------------------------------------

    def contracts(self, status: str | None = None) -> list[Contract]:
        cs = sorted(self.world.contracts.contracts.values(), key=lambda c: c.id)
        return [c for c in cs if status is None or c.status is Status(status)]

    def contract(self, contract_id: str) -> Contract:
        try:
            return self.world.contracts.contracts[contract_id]
        except KeyError:
            raise UnknownIdError(f"unknown contract {contract_id!r}") from None

    def tales(self, limit: int = 10) -> list[Tale]:
        """The most dramatic true stories so far, ranked by the days people had a quest
        open for them, each told from its quests' own records (``questless.tales``)."""
        return tales(self.world, limit)

    def summarise(self, contract_id: str) -> str:
        """The quest in one short paragraph: root cause, key effect, who pays for what."""
        return summarise(self.world, self.contract(contract_id))

    def explain(self, contract_id: str) -> list[str]:
        """ "Why does this quest exist?" as sentences, root cause first."""
        return self.contract(contract_id).provenance.render(self.world.display_names())

    def quote(self, contract_id: str) -> Quote | None:
        """Estimated profit if you sourced this contract the cheapest feasible way today."""
        # Whoever runs a shared world sees what it would earn somebody with nothing in hand.
        holder = NEWCOMERS if self.world.shared and self._id is None else self._me
        return quote_contract(self.world, self.contract(contract_id), holder)

    def verify(self, contract_id: str) -> list[str]:
        """Check a contract's provenance; [] means it holds. Re-measures every recorded number,
        then compares the whole contract, chain included, with the one a replay of this run
        posts, so an invented cause or edited decision record is caught too. The replay is made
        once per world state and shared by later calls."""
        contract = self.contract(contract_id)
        problems = verify(self.world, contract)
        try:
            twin = self._replayed()
        except checks.NotReplayable as exc:
            return [*problems, str(exc)]
        return problems + checks.verify_against(twin, contract)

    def audit(self) -> dict[str, list[str]]:
        """``verify`` for every contract: ``{contract_id: problems}``."""
        try:
            twin = self._replayed()
        except checks.NotReplayable as exc:
            return {cid: [str(exc)] for cid in sorted(self.world.contracts.contracts)}
        return checks.audit(self.world, twin)

    def but_for(self, contract_id: str, window: int = checks.BUT_FOR_WINDOW) -> list[checks.ButFor]:
        """Counterfactual check of the shocks a contract cites: replay without each (and without
        all of them together) and report whether the same need posts within ``window`` days.
        Raises ``NotReplayable`` if this world can't be replayed."""
        self._no_letters()
        contract = self.contract(contract_id)
        return checks.but_for(self.world, contract, window, twin=self._replayed())

    def tested_causes(self, contract_id: str) -> list[TestedCause]:
        """Which shocks this quest needed, cited or not, each tested by replaying the run without
        it (see ``questless.attribution``). Only shocks that had started by the quest's day are
        tested, and ``[]`` means none had. The first call replays the run several times: 2 to 3
        seconds for 120 days with one shock, more with several. Later calls share the replays.
        Raises ``NotReplayable`` if this world can't be replayed."""
        self._no_letters()
        contract = self.contract(contract_id)
        self._replayed()
        key = self.world.state_hash()
        if self._tester is None or self._tester[0] != key:
            self._tester = (key, CauseTester(self.world, replayed=True))
        return self._tester[1].test(contract)

    def _no_letters(self) -> None:
        """What-if replays leave something out and keep the rest. A partner world would have written
        other letters, so the answer would be wrong."""
        port = self.world.port
        if port is not None and any(link.number for link in port.links.values()):
            raise ActionError("what-if replays don't work once a world trades with another")

    def _replayed(self) -> World:
        # Keyed by the state hash (well under a millisecond), not the tick: a world changed
        # outside the action log must fail again rather than reuse a replay that matched before.
        key = self.world.state_hash()
        if self._twin is None or self._twin[0] != key:
            self._twin = (key, checks.rebuild(self.world))
        return self._twin[1]

    def evidence_series(self, contract_id: str, step: int) -> dict[int, float]:
        """Day-by-day values of one measured step in a contract's chain, for charting it."""
        ev = self.contract(contract_id).provenance.chain[step]
        if ev.measure is None:
            raise ValueError(f"step {step} of {contract_id} ({ev.kind}) is not a measured value")
        return series(self.world, ev.measure[0])

    def graph(self, contract_id: str) -> dict[str, Any]:
        """The causal chain as JSON-ready nodes (evidence) and edges (cause to effect)."""
        return causes.graph(self.world, self.contract(contract_id))

    def lineage(self, contract_id: str) -> dict[str, list[str]]:
        board = self.world.contracts
        return {"ancestors": board.ancestors(contract_id), "children": board.children(contract_id)}

    # --- inspection -----------------------------------------------------------------------------

    def player(self) -> dict[str, Any]:
        ledger, me = self.world.ledger, self._me
        return {
            "coin": ledger.balance(me, Asset.COIN),
            "goods": {str(g): q for g in self.world.goods if (q := ledger.balance(me, g))},
            "reputation": {g.id: g.reputation.get(me, 0) for g in self.world.guilds.values()},
            "caravans": [
                {"arrives": t, "good": g, "qty": q}
                for t, g, q, owner in self.world.pending_caravans
                if owner == me
            ],
            "accepted": self._accepted(me),
            **({"id": self._id, "may_hold": players.job_limit(self.world, me)} if self._id else {}),
            **({"may_give": max(players.spare(self.world, me), 0)} if self._may_give() else {}),
            **({"signing": self._signing()} if self._id else {}),
        }

    def _signing(self) -> dict[str, str] | None:
        who = self._signer(self._id or "")
        return {"public": who.public, "chain": who.chain} if who.public else None

    def _signer(self, player_id: str) -> signing.Signs:
        """Who keeps their key and chain."""
        return self.world.players[player_id]

    def _may_give(self) -> bool:
        rules = self.world.config.players
        return self._id is not None and rules is not None and rules.may_give

    def port(self) -> dict[str, Any]:
        """The world's port: its limits, how far the price brake is on for each good, and how every
        link to another world stands (docs/LINKED_WORLDS.md). Safe to show players."""
        try:
            return harbour.status(self.world)
        except ConfigError as exc:
            raise ActionError(str(exc)) from exc

    def prices(self) -> dict[str, float]:
        return {str(g): round(p, 2) for g, p in self.world.prices.items()}

    def npc(self, npc_id: str) -> dict[str, Any]:
        try:
            n = self.world.npcs[npc_id]
        except KeyError:
            raise UnknownIdError(f"unknown npc {npc_id!r}") from None

        ledger = self.world.ledger
        # Where people steal, whose cupboard filled up overnight would give the thief away.
        hidden = self.world.config.theft is not None
        seen = {
            "id": n.id,
            "name": n.name,
            "profession": str(n.profession),
            "guild": n.guild_id,
            "state": str(n.state),
            "coin": ledger.balance(n.account, Asset.COIN),
            "goods": {str(g): q for g in self.world.goods if (q := ledger.balance(n.account, g))},
            "at_site": {
                str(g): q for g in self.world.goods if (q := ledger.balance(n.site_account, g))
            }
            if n.site_account != n.account
            else {},
            "equipment_condition": round(n.tool_condition, 2),
            "hunger": n.hunger,
            "traits": dataclasses.asdict(n.traits),
            "needs": {str(g): d for g, d in n.unmet_streak.items()},
        }
        return {k: None if hidden and k in _PRIVATE else v for k, v in seen.items()}

    def guild(self, guild_id: str) -> dict[str, Any]:
        try:
            g = self.world.guilds[guild_id]
        except KeyError:
            raise UnknownIdError(f"unknown guild {guild_id!r}") from None

        return {
            "id": g.id,
            "name": g.name,
            "members": len(g.members),
            "treasury": self.world.ledger.balance(g.account, Asset.COIN),
            "reserve": g.policy.reserve,
            "founder": g.founder,
            "is_open": g.is_open,
            "professions": [str(p) for p in founded.trades(self.world, g)],
            "terms": {
                "dues_rate": g.dues_rate,
                **{k: getattr(g.policy, k) for k in GUILD_TERMS},
            },
            "joined": g.joined,
            "left": g.left,
            "reputation": dict(g.reputation),
        }

    def credits(self) -> list[dict[str, str]]:
        """Everyone to thank for this world: the engine first, then the author of each file it was
        built from that carries ``[credit]``. Ready for a game's credits screen."""
        return pieces.credits(self.world.config)

    def timeseries(self) -> dict[str, Any]:
        """Per-day series (prices, production, unfilled demand, hunger, treasuries...)."""
        return timeseries(self.world)

    def summary(self) -> dict[str, Any]:
        """Headline indicators for the run so far."""
        cs = self.contracts()
        suppressed: Counter[str] = Counter()
        for s in self.world.stats:
            if s.contracts:
                suppressed.update(s.contracts.suppressed)
        return {
            "day": self.day,
            "contracts": dict(Counter(str(c.status) for c in cs)),
            "contracts_by_kind": dict(Counter(str(c.kind) for c in cs)),
            "suppressed": dict(suppressed),
            "hungry_npcs": self.world.stats[-1].hungry_npcs if self.world.stats else 0,
            "prices": self.prices(),
            **({"quiet": True} if self.world.quiet else {}),  # runs by habit, nobody near
            "state_hash": self.world.state_hash(),
        }


class Seat(Simulation):
    """A shared world as one player sees it (``Simulation.join``). It has a simulation's methods:
    actions are theirs, and ``player()``, ``agenda()``, ``quote()`` and ``events()`` show what
    belongs to them. Moving time and anything else about running the world is refused."""

    def __init__(self, sim: Simulation, player_id: str) -> None:
        self._sim, self._player_id = sim, player_id
        self.world = sim.world

    @property
    def _me(self) -> str:
        return players.account(self._player_id)

    @property
    def _id(self) -> str:
        return self._player_id

    def act(self, action: str, **args: Any) -> Any:
        return self._sim._act(self._player_id, action, args)

    def act_signed(self, signed: dict[str, str]) -> Any:
        """Do what this player signed (``questless.signing``): a text and its signature."""
        try:
            said = signing.read(signed)
        except signing.SigningError as exc:
            raise ActionError(str(exc)) from exc
        return self._sim._act(self._player_id, said["action"], said["args"], signed)

    def sign_with(self, public: str, fresh: str) -> None:
        """Show the world the public half of a key. From then on nothing counts as this player's
        unless it's signed with the secret half (docs/SHARED_WORLDS.md)."""
        self.act("sign_with", public=public, fresh=fresh)

    def events(self, since: int = 0) -> list[dict[str, Any]]:
        """What this player may know has happened: other people's trades are left out, and the
        numbering is their own."""
        return copy.deepcopy(visible(self._sim._events(), self._player_id)[max(since, 0) :])

    def event_count(self) -> int:
        return len(visible(self._sim._events(), self._player_id))

    def _replayed(self) -> World:
        return self._sim._replayed()  # everybody shares one replay

    def tested_causes(self, contract_id: str) -> list[TestedCause]:
        return self._sim.tested_causes(contract_id)

    def players(self) -> list[dict[str, Any]]:
        return [{k: v for k, v in p.items() if k != "last_seen"} for p in super().players()]

    def step(self, days: int = 1) -> list[str]:
        raise ActionError("only whoever runs this world can move time")

    def seat(self, player_id: str) -> Seat:
        raise ActionError("only whoever runs this world can hand out seats")

    def save(self, path: str | Path, *, quick: bool = False) -> Path:
        raise ActionError(
            "only whoever runs this world can save it: a save holds what everyone did"
        )

    def save_snapshot(self, path: str | Path) -> None:
        self.save(path)

    def bug_report(self, note: str, observation: dict[str, Any] | None = None) -> dict[str, Any]:
        raise ActionError("only whoever runs this world can report it: a report holds the save")

    def story_desk(self) -> dict[str, Any]:
        raise ActionError("only whoever runs this world can see the storyteller's points")

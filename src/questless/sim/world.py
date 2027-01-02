# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""World state, its construction from a scenario, and the tick loop."""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from dataclasses import asdict, dataclass, field
from typing import TYPE_CHECKING

from questless import steering
from questless.config import ScenarioConfig
from questless.contracts import guarding, truces
from questless.contracts.engine import ContractBoard, ContractTickReport
from questless.contracts.needs import NeedTracker
from questless.contracts.validation import check_board
from questless.metrics import gini, top_share
from questless.promise import Standing, standing_dict
from questless.sim import (
    appeals,
    claims,
    founded,
    institutions,
    legitimacy,
    mobility,
    players,
    port,
    press,
    theft,
)
from questless.sim import quiet as by_habit
from questless.sim.appeals import Appeal
from questless.sim.entities import (
    ESCROW,
    IN_TRANSIT,
    MARKET,
    NEWCOMERS,
    NPC,
    OUTSIDE,
    PLAYER,
    TOWN,
    Guild,
    Profession,
    Role,
    Site,
    Traits,
    trader_account,
)
from questless.sim.guilds import (
    GuildReport,
    collect_dues,
    collect_repayments,
    lend_working_capital,
    provide_relief,
)
from questless.sim.guilds import close_reports as close_guild_reports
from questless.sim.guilds import reports as guild_reports
from questless.sim.institutions import Event, Institution, InstitutionReport
from questless.sim.ledger import Asset, Ledger
from questless.sim.market import MarketReport
from questless.sim.market import clear as clear_market
from questless.sim.names import make_name
from questless.sim.quiet import Quiet
from questless.sim.rng import RngStreams
from questless.sim.shocks import Modifiers, Shock
from questless.sim.transport import TransportReport, ship

if TYPE_CHECKING:
    from questless.steering import Proposal, RuleChange
    from questless.story import Pressed


@dataclass
class TickStats:
    """World-level totals for one tick; the raw material for metrics and provenance."""

    tick: int
    produced: Counter[Asset] = field(default_factory=Counter)
    consumed: Counter[Asset] = field(default_factory=Counter)
    unmet: Counter[Asset] = field(default_factory=Counter)
    produced_by_site: dict[Site, Counter[Asset]] = field(default_factory=dict)
    idle_npcs: int = 0
    hungry_npcs: int = 0
    # Per profession: "count", "idle", "hungry", "broken" (worked without usable equipment).
    by_profession: dict[Profession, Counter[str]] = field(default_factory=dict)
    upkeep: int = 0
    levy_evaded: int = 0  # upkeep NPCs didn't pay because legitimacy was low (M48)
    levy_thresholds: tuple[int, ...] = ()  # today's bracket thresholds, after percentiles resolve
    legitimacy: float | None = None  # end of day; None while the feature is off
    wages_paid: int = 0
    wages_unpaid: int = 0
    market: dict[Asset, MarketReport] = field(default_factory=dict)
    transport: TransportReport | None = None
    prices: dict[Asset, float] = field(default_factory=dict)  # after today's adjustment
    guilds: dict[str, GuildReport] = field(default_factory=dict)
    contracts: ContractTickReport | None = None
    claims: claims.ClaimsReport | None = None  # M60; None while the feature is off
    institutions: dict[str, InstitutionReport] = field(default_factory=dict)
    coin_gini: float = 0.0  # over NPC wallets after the market clears (M58)
    coin_top10_share: float = 0.0  # share of NPC coin held by the richest 10%
    wealth_gini: float | None = None  # NPC coin plus claims at their price (M60); None while off
    landed: Counter[Asset] = field(
        default_factory=Counter
    )  # unloaded in other towns' traders' yards
    came_in: Counter[Asset] = field(default_factory=Counter)  # bought from those traders
    went_out: Counter[Asset] = field(default_factory=Counter)  # and sold to them
    stolen: list[theft.Stolen] = field(default_factory=list)  # in the night (sim/theft.py)
    quiet: bool = False  # the town ran by habit (questless.sim.quiet)
    moves: list = field(default_factory=list)  # job switches today (mobility.Move); empty if off


@dataclass
class World:
    config: ScenarioConfig  # the rules in force; votes can change some (questless.steering)
    ledger: Ledger
    rng: RngStreams
    npcs: dict[str, NPC]
    guilds: dict[str, Guild] = field(default_factory=dict)
    prices: dict[Asset, float] = field(default_factory=dict)  # settle at unit_price()
    modifiers: Modifiers = field(default_factory=Modifiers)
    stats: list[TickStats] = field(default_factory=list)
    needs: NeedTracker = field(default_factory=NeedTracker)
    contracts: ContractBoard = field(default_factory=ContractBoard)
    actions: list[dict] = field(default_factory=list)  # player action log, for replay
    # Arrival day, good, units and the account that ordered them.
    pending_caravans: list[tuple[int, str, int, str]] = field(default_factory=list)
    players: dict[str, players.Player] = field(default_factory=dict)  # empty in a solo world
    # What each player has bought from people today, by day and good. The actions rebuild it.
    bought: dict[tuple[int, Asset], Counter[str]] = field(default_factory=dict)
    # Units people bought from and sold to trading houses since the last day ended (sim/roads.py).
    landed: Counter[Asset] = field(default_factory=Counter)
    came_in: Counter[Asset] = field(default_factory=Counter)
    went_out: Counter[Asset] = field(default_factory=Counter)
    quiet: Quiet | None = None  # while a town nobody is near runs by habit
    actor: str = PLAYER  # whose turn it is while an action runs (questless.player)
    tick: int = 0
    legitimacy: float = 1.0  # the town's authority, 0-1; only moves when enabled (M48)
    claims: dict[str, claims.Claim] = field(default_factory=dict)  # M60; empty while off
    institutions: dict[str, Institution] = field(default_factory=dict)
    institution_events: list[Event] = field(default_factory=list)
    crime: theft.Crime | None = None  # None while the feature is off
    talks: dict[str, truces.Talks] = field(default_factory=dict)  # behind live truce jobs
    appeals: dict[str, Appeal] = field(default_factory=dict)
    port: port.Port | None = None  # ``None`` in a world without a [port]
    pressures: list[Pressed] = field(default_factory=list)  # what a storyteller started, in order
    proposals: list[Proposal] = field(default_factory=list)  # put to the vote, in order
    rule_changes: list[RuleChange] = field(default_factory=list)  # carried by vote, in order
    standing: Standing = field(default_factory=Standing)  # how its founding promise stands
    original: ScenarioConfig = field(init=False, repr=False)  # the rules it began with
    ignored_laws: frozenset[str] = frozenset()  # proposals a what-if replay leaves without effect
    # Whether votes and dice act by themselves as days pass. Off in counterfactual replays.
    steers_itself: bool = True
    # Whether players who sign have to. Off in counterfactual replays, which change what was done.
    checks_signatures: bool = True
    check_every_tick: bool = True  # conservation check per tick; cheap at prototype scale
    # npcs_in_order() is called dozens of times a tick; the NPC set never changes after
    # genesis, so sort once and re-sort only if an NPC is ever added or removed.
    _npc_order: list[NPC] = field(default_factory=list, init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        self.original = self.config
        if self.config.theft is not None:
            self.crime = theft.Crime()
        if self.config.port is not None:
            self.port = port.Port()

    def step(self, days: int = 1) -> None:
        for _ in range(days):
            self._tick()

    def _tick(self) -> None:
        from questless.sim.behaviour import run_npc_day

        if self.config.steering is not None:
            steering.take_turn(self)
        port.morning(self)  # before the day's counts are taken, like wagons in a realm
        stats = TickStats(
            tick=self.tick,
            landed=Counter(self.landed),
            came_in=Counter(self.came_in),
            went_out=Counter(self.went_out),
        )
        if self.quiet is not None:
            by_habit.day(self, stats)
            self._end_day(stats)
            return
        if self.config.mobility.enabled:  # before anyone works, so today's stats see the move
            stats.moves = mobility.step(self)
        founded.step(self)
        players.step(self)
        start_coin = {
            n.id: self.ledger.balance(n.account, Asset.COIN) for n in self.npcs_in_order()
        }
        records = {}
        for npc in self.npcs_in_order():
            rec = run_npc_day(self, npc)
            records[npc.id] = rec
            stats.produced.update(rec.produced)
            stats.consumed.update(rec.consumed)
            stats.unmet.update(rec.unmet)
            stats.produced_by_site.setdefault(npc.site, Counter()).update(rec.produced)
            hungry = npc.hunger > self.config.needs.hungry_after
            stats.idle_npcs += rec.idle
            stats.hungry_npcs += hungry
            prof = stats.by_profession.setdefault(npc.profession, Counter())
            prof["count"] += 1
            prof["idle"] += rec.idle
            prof["hungry"] += hungry
            equipment = self.config.professions[npc.profession].equipment
            prof["broken"] += equipment is not None and rec.unmet.get(equipment, 0) > 0
        if self.config.quests is not None:
            guarding.set_out(self, stats.consumed)
        stats.transport = ship(self)
        guild_upkeep = self._collect_upkeep(stats)
        self._pay_wages(stats)
        if self.config.legitimacy.enabled:
            legitimacy.update(self, stats)
        paid_out = institutions.withdraw(self) if self.institutions else Counter()
        relief = provide_relief(self)  # before the market, so relief buys food today
        loans = lend_working_capital(self)  # off unless a guild sets loan_limit
        if self.institutions:
            paid_out.update(institutions.lend(self))
        stats.market = clear_market(self, stats.produced, stats.consumed)
        theft.night(self, stats)
        self.landed.clear()
        self.came_in.clear()
        self.went_out.clear()
        stats.prices = dict(self.prices)
        if self.config.claims.enabled:
            stats.claims = claims.step(self, records)
        wallets = self._coin_owned()
        stats.coin_gini = gini(wallets)
        stats.coin_top10_share = top_share(wallets)
        if self.config.claims.enabled:
            stats.wealth_gini = gini(claims.wealth(self))
        received = {gid: dict(paid) for gid, paid in relief.items()}  # relief plus loans
        for gid, lent in loans.items():
            for member, amount in lent.items():
                received.setdefault(gid, {})[member] = received[gid].get(member, 0) + amount
        for member, amount in paid_out.items():  # savings and loans aren't earnings either
            guild_id = self.npcs[member].guild_id or ""
            to = received.setdefault(guild_id, {})
            to[member] = to.get(member, 0) + amount
        repaid = collect_repayments(self, start_coin, received)
        dues = collect_dues(self, start_coin, received)
        stats.guilds = guild_reports(self, dues, relief, guild_upkeep, loans, repaid)
        stats.institutions = institutions.evening(self, start_coin, received)
        self.stats.append(stats)
        if self.institutions:
            press.investigate(self)
            institutions.settle_failures(self)
            appeals.step(self)
        self.needs.update(self)
        stats.contracts = self.contracts.step(self)
        stats.guilds = close_guild_reports(self, stats.guilds)  # escrow moved after dues
        self._next_day()

    def _end_day(self, stats: TickStats) -> None:
        """What is left of a quiet day. Who owns what is known only as it was."""
        stats.coin_gini = self.stats[-1].coin_gini
        stats.coin_top10_share = self.stats[-1].coin_top10_share
        stats.wealth_gini = self.stats[-1].wealth_gini
        self.landed.clear()
        self.came_in.clear()
        self.went_out.clear()
        stats.prices = dict(self.prices)
        self.stats.append(stats)
        self._next_day()

    def _next_day(self) -> None:
        from questless.player import receive_caravans  # player imports World for typing

        self.tick += 1
        # Caravans due on the new day unload now, so the player can use them that day.
        receive_caravans(self)
        if self.check_every_tick:
            self.check_invariants()

    def _collect_upkeep(self, stats: TickStats) -> dict[str, int]:
        """Town levy on idle coin. Closes the money loop: coin that pools with one profession
        flows back to the town, which pays guards, who buy food and weapons. Guild treasuries
        above their ``max_treasury`` pay the same rate on the excess, so dues can't pool there
        forever. Below its reserve target (#72) the town raises every rate by ``reserve_rate``.
        Returns the levy paid by each guild."""
        town = self.config.town
        surcharge = town.reserve_rate if self.below_reserve() else 0.0
        rate = town.upkeep_rate + surcharge
        evading = self.config.legitimacy.enabled
        pays = legitimacy.compliance(self) if evading else 1.0
        npcs = self.npcs_in_order()
        wallets = self._coin_owned()  # so a bank isn't a place to hide from the levy
        brackets = town.brackets_for(wallets)
        stats.levy_thresholds = tuple(t for t, _ in brackets)
        for npc, wallet in zip(npcs, wallets, strict=True):
            levy = town.levy(wallet, surcharge, brackets)
            if self.institutions:  # owed on savings too, but paid from coin in hand
                levy = min(levy, self.ledger.balance(npc.account, Asset.COIN))
            if evading and levy and self.rng.stream("levy").random() >= pays:
                stats.levy_evaded += levy  # the coin stays in the NPC's wallet
                continue
            self.ledger.transfer(
                npc.account, TOWN, Asset.COIN, levy, tick=self.tick, reason="upkeep"
            )
            stats.upkeep += levy
        paid: dict[str, int] = {}
        for gid, guild in sorted(self.guilds.items()):
            # A player's guild follows the law in force, which a vote may have changed.
            cap = self.config.law.untaxed if guild.founder else guild.policy.max_treasury
            if cap is None:
                continue
            levy = int(max(self.ledger.balance(guild.account, Asset.COIN) - cap, 0) * rate)
            self.ledger.transfer(
                guild.account, TOWN, Asset.COIN, levy, tick=self.tick, reason="guild upkeep"
            )
            paid[gid] = levy
            stats.upkeep += levy
        return paid

    def _coin_owned(self) -> list[int]:
        """Each NPC's coin in NPC id order, savings included: money in a bank is still theirs."""
        coin = [self.ledger.balance(n.account, Asset.COIN) for n in self.npcs_in_order()]
        if not self.institutions:
            return coin
        npcs = self.npcs_in_order()
        return [c + institutions.savings(self, n.id) for c, n in zip(coin, npcs, strict=True)]

    def below_reserve(self) -> bool:
        """Whether the town holds less than its reserve target (#72)."""
        town = self.config.town
        floor = town.reserve_days * town.guard_wage * len(self.npcs_by_role(Role.GUARD))
        return self.ledger.balance(TOWN, Asset.COIN) < floor

    def _pay_wages(self, stats: TickStats) -> None:
        wage = self.config.town.guard_wage
        guards = self.npcs_by_role(Role.GUARD)
        if self.ledger.balance(TOWN, Asset.COIN) < wage * len(guards):
            self.rng.stream("wages").shuffle(guards)
        for guard in guards:
            if self.ledger.balance(TOWN, Asset.COIN) >= wage:
                self.ledger.transfer(
                    TOWN, guard.account, Asset.COIN, wage, tick=self.tick, reason="guard wage"
                )
                stats.wages_paid += wage
            else:
                stats.wages_unpaid += wage

    def unit_price(self, good: Asset) -> int:
        """Integer coin price per unit at which trades settle today."""
        return max(1, round(self.prices[good]))

    def npcs_in_order(self) -> list[NPC]:
        if len(self._npc_order) != len(self.npcs):
            self._npc_order = [self.npcs[k] for k in sorted(self.npcs)]
        return list(self._npc_order)

    def npcs_by_profession(self, profession: Profession) -> list[NPC]:
        return [n for n in self.npcs_in_order() if n.profession is profession]

    def npcs_by_role(self, role: Role) -> list[NPC]:
        professions = self.config.professions
        return [n for n in self.npcs_in_order() if professions[n.profession].role is role]

    @property
    def shared(self) -> bool:
        """Whether several people play here."""
        return self.config.players is not None

    @property
    def goods(self) -> tuple[Asset, ...]:
        """The goods this world trades, in the scenario's order."""
        return tuple(self.config.goods)

    def display_names(self) -> dict[str, str]:
        """What to call each evidence subject when rendering it: NPC and guild names, plus this
        world's words for the town, its guards, its roads and going without the staple."""
        labels = self.config.labels
        return {
            **{n.id: n.name for n in self.npcs.values()},
            **{g.account: g.name for g in self.guilds.values()},
            **{i.account: i.charter.name for i in self.institutions.values()},
            TOWN: _capital(labels.town),
            "road:transport": _capital(labels.road),
            "guards": labels.guards,
            "hungry": labels.hungry,
        }

    def check_invariants(self) -> None:
        self.ledger.check_conservation()
        check_board(self, self.contracts)
        claims.check(self)
        institutions.check(self)
        if self.ledger.holdings(MARKET):
            raise AssertionError(
                f"market clearing account not empty: {self.ledger.holdings(MARKET)}"
            )

    def state_dict(self) -> dict:
        """Everything that defines the simulation state, in a deterministic JSON-friendly form."""
        return {
            "tick": self.tick,
            "prices": {str(a): round(p, 9) for a, p in sorted(self.prices.items())},
            "ledger": self.ledger.snapshot(),
            "npcs": {
                n.id: {
                    "guild": n.guild_id,
                    "tool_condition": round(n.tool_condition, 9),
                    "hunger": n.hunger,
                    "state": str(n.state),
                    "carry": dict(sorted(n.carry.items())),
                    "unmet_streak": {str(a): d for a, d in sorted(n.unmet_streak.items())},
                    # Only when on, so worlds without the feature keep their hashes.
                    **(
                        {"profession": str(n.profession), "site": str(n.site)}
                        if self.config.mobility.enabled
                        else {}
                    ),
                }
                for n in self.npcs_in_order()
            },
            "shocks": self.modifiers.state(),
            "contracts": {
                c.id: [str(c.status), c.reward, c.qty, sorted(c.beneficiaries.items()), c.funder]
                for c in self.contracts.contracts.values()
            },
            **({"jobs": jobs} if (jobs := self.contracts.progress()) else {}),
            "cooldowns": sorted([list(k), v] for k, v in self.contracts.cooldowns.items()),
            "needs": sorted(
                [s.subject, str(s.good), s.days, s.calm_days] for s in self.needs.states.values()
            ),
            "reputation": {g.id: dict(sorted(g.reputation.items())) for g in self.guilds.values()},
            # A solo world has one owner, and leaving it out keeps its hash.
            "caravans": sorted(c if self.shared else c[:3] for c in self.pending_caravans),
            "actions": len(self.actions),
            "rng": repr(self.rng.getstate()),
            # Only when on, so worlds without the feature keep their hashes.
            **({"legitimacy": round(self.legitimacy, 9)} if self.config.legitimacy.enabled else {}),
            **({"institutions": institutions.state(self)} if self.institutions else {}),
            **({"founded_guilds": guilds} if (guilds := founded.state(self)) else {}),
            **({"crime": theft.state(self)} if self.crime is not None else {}),
            **({"talks": truces.state(self)} if self.talks else {}),
            **({"appeals": appeals.state(self)} if self.appeals else {}),
            **({"pressures": [_stated(p) for p in self.pressures]} if self.pressures else {}),
            **({"proposals": [_stated(p) for p in self.proposals]} if self.proposals else {}),
            **({"rules": [_stated(c) for c in self.rule_changes]} if self.rule_changes else {}),
            **({"claims": claims.state(self)} if self.config.claims.enabled else {}),
            **({"players": players.state(self)} if self.shared else {}),
            **({"promise": standing_dict(self.standing)} if self.config.promise else {}),
            **({"quiet": by_habit.state(self)} if self.quiet is not None else {}),
            **({"road": self._road_state()} if self.config.traders is not None else {}),
            **({"abroad": port.state(self)} if self.port is not None else {}),
        }

    def _road_state(self) -> dict:
        # ``landed`` is left out: it's only evidence, and what arrived is among the crossings.
        crossed = {
            **self.ledger.crossings(),
            "came_in": self.came_in,
            "went_out": self.went_out,
        }
        return {k: {str(a): q for a, q in sorted(v.items())} for k, v in crossed.items()}

    def state_hash(self) -> str:
        blob = json.dumps(self.state_dict(), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(blob.encode()).hexdigest()


def _stated(used: Pressed | Proposal | RuleChange) -> dict:
    # What isn't there, such as who steered or a law's end, is left out, so older worlds keep their
    # hashes.
    return {k: v for k, v in asdict(used).items() if v is not None}


def _capital(text: str) -> str:
    return text[:1].upper() + text[1:]


def build_world(config: ScenarioConfig) -> World:
    """Create the genesis world. Same config (incl. seed) -> identical world, every time."""
    rng = RngStreams(config.seed)
    ledger = Ledger()
    npcs: dict[str, NPC] = {}
    taken_names: set[str] = set()
    trait_rng = rng.stream("genesis.traits")
    name_rng = rng.stream("genesis.names")
    t = config.traits

    index = 0
    for profession, pc in config.professions.items():  # config order is fixed, so ids are stable
        for _ in range(pc.count):
            npc_id = f"npc_{index:03d}"
            index += 1
            traits = Traits(
                skill=round(trait_rng.uniform(*t.skill), 3),
                thrift=round(trait_rng.uniform(*t.thrift), 3),
                stock_days=trait_rng.randint(*t.stock_days),
                patience=trait_rng.randint(*t.patience),
            )
            npc = NPC(
                id=npc_id,
                name=make_name(name_rng, str(profession), taken_names),
                profession=profession,
                site=pc.site,
                traits=traits,
                tool_condition=round(trait_rng.uniform(*pc.tool_condition), 3),
            )
            wallet = trait_rng.randint(*pc.wallet)
            ledger.open_account(npc.account, {Asset.COIN: wallet, **pc.inventory})
            if npc.site_account != npc.account:
                ledger.open_account(npc.site_account)
            npcs[npc_id] = npc

    guilds: dict[str, Guild] = {}
    if config.guilds_enabled:
        for gid, gc in config.guilds.items():
            members = sorted(n.id for n in npcs.values() if n.profession in gc.professions)
            guild = Guild(
                id=gid, name=gc.name, policy=gc.policy, dues_rate=gc.dues_rate, members=members
            )
            for member in members:
                npcs[member].guild_id = gid
            ledger.open_account(guild.account, {Asset.COIN: gc.treasury})
            guilds[gid] = guild

    ledger.open_account(TOWN, {Asset.COIN: config.town.treasury})
    if config.players is None:
        ledger.open_account(PLAYER, {Asset.COIN: config.player_wallet})
    else:
        places = config.players.places if config.newcomers else 0
        ledger.open_account(NEWCOMERS, {Asset.COIN: config.player_wallet * places})
    ledger.open_account(ESCROW)
    ledger.open_account(MARKET)
    ledger.open_account(IN_TRANSIT)
    ledger.open_account(OUTSIDE, dict(config.outside))
    for house, coin in sorted((config.traders or {}).items()):
        ledger.open_account(trader_account(house), {Asset.COIN: coin})
    if config.port is not None:
        ledger.open_account(port.PORT, {Asset.COIN: config.port.coin})
        ledger.open_account(port.HOLD)
    ledger.seal()

    world = World(
        config=config,
        ledger=ledger,
        rng=rng,
        npcs=npcs,
        guilds=guilds,
        prices={asset: float(gc.base_price) for asset, gc in config.goods.items()},
        modifiers=Modifiers([Shock.from_config(s) for s in config.shocks]),
        legitimacy=config.legitimacy.start,
    )
    if config.claims.enabled:
        world.claims = claims.genesis(world)
    for inst_id, charter in config.institutions.items():
        institutions.found(world, inst_id, charter, TOWN)
    world.check_invariants()
    return world

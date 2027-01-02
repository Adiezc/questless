# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""Player actions. Every action goes through ``apply_action``, which validates it, applies it
through the ledger, and appends it to the world's action log. Replaying the scenario with the same
log reproduces the world exactly.

The player has no goods of their own: to deliver, they must *source* them.
- ``buy``: from NPC sellers at today's market price. Real trades, so buying up scarce goods leaves
  less for everyone else and pushes the price up.
- ``caravan``: import goods from outside the map (the next town) at a markup; arrives after
  ``caravan_days``. Imports come out of the finite ``outside`` stock and the coin goes there, so
  nothing is created.
- ``sell``: sell goods the player holds to NPCs who want them and can pay, at today's price.
  Without it, goods bought or imported for a contract that then lapses are dead stock.
"""

from __future__ import annotations

import copy
import dataclasses
import math
import re
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from questless import promise, signing, steering, story
from questless.charter import GUILD_TERMS, parse_charter, parse_dues, parse_guild, parse_terms
from questless.config import ConfigError, ShockEffect, _check_hoarding, _name
from questless.contracts import cases, guarding, truces
from questless.contracts.engine import adjust_reputation
from questless.contracts.model import Contract, ContractKind, Status
from questless.sim import appeals, founded, institutions, players, port, posts, quiet, roads
from questless.sim.alloc import allocate, ration
from questless.sim.entities import IN_TRANSIT, OUTSIDE, TOWN, Guild, Site
from questless.sim.institutions import Decision
from questless.sim.ledger import Asset
from questless.sim.market import asks as _asks
from questless.sim.market import bids as _bids
from questless.sim.shocks import Shock

if TYPE_CHECKING:
    from questless.sim.world import World


MAX_DURATION = 1_000_000_000_000  # a shock's, in days; a save can't hold a number of any length
MAX_QTY = 10**30
MAX_FACTOR = 1_000_000  # a shock's; output beyond what numbers can hold would stop the world


class ActionError(ValueError):
    """The action is not allowed in the current state. Nothing was changed."""


# In a shared world: what the host does, and what a player does under their own id (``by``).
HOST_ONLY = frozenset({"join", "shock", "change_rule", "unlock"})
HOST_ONLY |= promise.ACTIONS | roads.ROAD_ACTIONS | port.ACTIONS
IN_A_NAME = frozenset({"press", "propose", "propose_rule", "vote"})


def apply_action(
    world: World,
    action: str,
    *,
    player: str | None = None,
    signed: dict[str, str] | None = None,
    **args: Any,
) -> Any:
    """``player`` is who acts, in a world that several share. Without it, it's whoever runs that
    world. A solo world has nobody to name. ``signed`` is the player's own signature, needed from
    those who sign what they do (``questless.signing``)."""
    handler = ACTIONS.get(action)
    if handler is None:
        raise ActionError(f"unknown action {action!r}; known: {', '.join(sorted(ACTIONS))}")
    if world.quiet is not None and action not in quiet.ALLOWED:
        raise ActionError("nobody is near this town, so it runs by habit until somebody comes")
    args = copy.deepcopy(args)  # the log must not change if the caller reuses a table
    if world.shared:
        _check_turn(world, action, player, args)
    elif player is not None:
        raise ActionError("this world has one player, so don't say who is acting")
    _check_signature(world, action, player, signed, args)
    usual = world.actor
    world.actor = usual if player is None else players.account(player)
    try:
        result = handler(world, **copy.deepcopy(args))
    finally:
        world.actor = usual
    entry = {"tick": world.tick, "action": action, "args": args}
    if player is not None:
        entry["player"] = player
        world.players[player].last_seen = world.tick
    if player is not None and signed is not None:
        entry["signed"] = dict(signed)
        world.players[player].chain = signing.next_link(signed["text"])
    world.actions.append(entry)
    return result


def _check_signature(
    world: World, action: str, player: str | None, signed: Any, args: dict[str, Any]
) -> None:
    """Nothing is done in the name of somebody who signs unless they signed it. ``ready`` only says
    that they are there, and the server says it for them."""
    if not world.checks_signatures:
        return
    if player is None:
        by = args.get("by") if action in IN_A_NAME else None
        named = world.players.get(by.strip()) if isinstance(by, str) else None
        if signed is not None:
            raise ActionError("only a player signs what they do")
        if named is not None and named.public is not None:
            raise ActionError(f"{named.id} signs what they do, so nobody else can do this as them")
        return
    who = world.players[player]
    if who.public is None:
        if signed is not None:
            raise ActionError(f"{player} hasn't shown this world a key to sign with (sign_with)")
        return
    if action == "ready" and signed is None:
        return
    try:
        if signed is not None and action in IN_A_NAME and "by" not in signing.read(signed)["args"]:
            args = {k: v for k, v in args.items() if k != "by"}  # filled in, and it's them
        signing.check(signed, who.public, player, world.tick, who.chain, action, args)
    except signing.SigningError as exc:
        raise ActionError(str(exc)) from exc


def _check_turn(world: World, action: str, player: str | None, args: dict[str, Any]) -> None:
    """Whether ``player``, or the host, may do this at all. Fills in ``by`` for a player."""
    if player is None:
        if action not in HOST_ONLY | IN_A_NAME:
            raise ActionError(f"say which player: {action!r} is something a player does")
        return
    if not isinstance(player, str) or player not in world.players:
        raise ActionError(f"no player {player!r}")
    if action in HOST_ONLY:
        raise ActionError(f"only whoever runs this world can do that ({action})")
    if action not in IN_A_NAME:
        return
    if args.setdefault("by", player) != player:
        raise ActionError(f"you are {player!r}, so you can't act as {args['by']!r}")
    if action == "press" and (world.config.steering is None or args.get("proposal") is not None):
        raise ActionError("only whoever runs this world can do that (press)")


def join(world: World, player_id: str, with_role: bool = False) -> str:
    """Add a player to a shared world, with the usual starting coin. ``with_role`` allows an id
    that the world's ``[steering]`` gives a part to, such as a game master's."""
    rules = world.config.players
    if rules is None:
        raise ActionError("this world has one player (it has no [players] table)")
    try:
        _name(player_id, "player_id")
    except ConfigError as exc:
        raise ActionError(str(exc)) from exc
    if player_id in world.players:
        raise ActionError(f"{player_id!r} has already joined")
    if player_id == steering.CHANCE:
        raise ActionError(f"{player_id!r} is what this world calls luck, so choose another id")
    if not isinstance(with_role, bool):
        raise ActionError("with_role: expected true or false")
    if player_id in steering.named(world.config.steering) and not with_role:
        raise ActionError(
            f"{player_id!r} has a part in steering this world. To give it to this player, "
            "set with_role"
        )
    if world.config.promise and player_id in world.config.promise.successors and not with_role:
        raise ActionError(
            f"{player_id!r} may carry this world on and take a copy of it. To give that to this "
            "player, set with_role"
        )
    if len(world.players) >= rules.places:
        raise ActionError(f"this world is full: all {rules.places} places are taken")
    players.join(world, player_id)
    return player_id


def ready(world: World) -> None:
    """In a shared world: "I'm done for today". It changes nothing but the day they were last seen,
    so somebody with nothing to decide keeps their post."""
    if not world.shared:
        raise ActionError("this world has one player, so nobody is waiting")


def sign_with(world: World, public: str, fresh: str) -> None:
    """From now on nothing counts as this player's unless they signed it with the secret half of
    ``public`` (docs/SHARED_WORLDS.md). ``fresh`` is random, made by them for this. Somebody who
    signs already changes their key this way, with the old one."""
    who = world.players.get(players.id_of(world.actor) or "")
    if who is None:
        raise ActionError("this world has one player, so nobody else can act as them")
    if world.config.traders is not None:
        raise ActionError("players can't sign what they do in a world of several towns yet")
    if not signing.is_public(public):
        raise ActionError("public: expected an Ed25519 public key as 64 digits and letters a to f")
    if not isinstance(fresh, str) or not re.fullmatch("[0-9a-f]{32,64}", fresh):
        raise ActionError("fresh: expected 32 to 64 random digits and letters a to f")
    if any(a["action"] == "sign_with" and a["args"]["fresh"] == fresh for a in world.actions):
        raise ActionError("fresh: that was used before, and then old signatures would count again")
    who.public = public
    # After a signed action the chain is that action's, so this is only for the first.
    who.chain = signing.first_link(world.original.name, who.id, public, fresh)


def unlock(world: World, who: str, why: str) -> str:
    """Somebody lost the key they sign with, so their ordinary key is enough again. Everybody is
    told, because whoever runs the world could act as them from here on."""
    player = world.players.get(who) if isinstance(who, str) else None
    if player is None:
        raise ActionError(f"no player {who!r}")
    if player.public is None:
        raise ActionError(f"{who} doesn't sign what they do")
    try:
        story._text(why, "why", story.LONGEST_REASON)
    except ConfigError as exc:
        raise ActionError(str(exc)) from exc
    player.public, player.chain = None, ""
    return who


def accept(world: World, contract_id: str) -> str:
    c = _contract(world, contract_id)
    if c.status is not Status.OPEN:
        raise ActionError(f"{contract_id} is {c.status}, not open")
    with_them = c.kind in (ContractKind.GUARD, ContractKind.TRUCE)
    if with_them and guarding.takes_part_in_raids(world, world.actor):
        raise ActionError("you're with the raiders, so nobody will pay you to stop them")
    _check_jobs(world)
    if players.must_wait(world, world.actor, c):
        raise ActionError(
            f"{contract_id} is new today, and people who haven't had a job lately go first. "
            "Try again tomorrow"
        )
    world.contracts.accept(world, contract_id, world.actor)
    players.took(world, world.actor)
    return contract_id


def _check_jobs(world: World) -> None:
    """In a shared world, how many jobs somebody may hold is earned (``questless.sim.players``)."""
    limit = players.job_limit(world, world.actor)
    if limit is None:
        return
    here = players.jobs_held(world, world.actor)
    elsewhere = world.players[players.id_of(world.actor) or ""].elsewhere
    held = here + elsewhere
    if held < limit:
        return
    if limit == 0:
        again = world.players[players.id_of(world.actor) or ""].second_chance
        raise ActionError(f"you let too many jobs down, so you can't take one before day {again}")
    assert world.config.players is not None
    most = world.config.players.max_jobs
    more = " Deliver one and you may hold more." if limit < most else ""
    where = f" ({elsewhere} of them in other towns)" if elsewhere else ""
    raise ActionError(f"you hold {held} of the {limit} jobs you may have at once{where}.{more}")


def buy(world: World, good: str, qty: int) -> int:
    """Buy up to ``qty`` from NPCs holding more than they need. Returns units bought. A player may
    buy at most ``max_buy_share`` of the day's sellable stock (#93), so one buyer can't corner a
    good the moment a shock is announced. Players in a shared world have that limit together, and
    ``buy_share_each`` for themselves."""
    asset = _good(world, good)
    qty = _positive(qty)
    price = world.unit_price(asset)
    affordable = world.ledger.balance(world.actor, Asset.COIN) // price
    asks = _asks(world, asset)
    want = min(qty, affordable, _buy_allowance(world, asset, asks))
    if not asks or want <= 0:
        raise ActionError(
            f"nobody is selling {good} (or you cannot afford it at {price}, "
            "or you've bought today's share)"
        )
    sold = allocate(want, asks, world.rng.stream(world.actor))
    tax_rate = world.config.town.market_tax
    for seller, units in sorted(sold.items()):
        if not units:
            continue
        value = units * price
        world.ledger.transfer(
            seller, world.actor, asset, units, tick=world.tick, reason="sale to player"
        )
        world.ledger.transfer(
            world.actor, seller, Asset.COIN, value, tick=world.tick, reason="player pays"
        )
        world.ledger.transfer(
            seller, TOWN, Asset.COIN, int(value * tax_rate), tick=world.tick, reason="market tax"
        )
    total = sum(sold.values())
    if any(tick != world.tick for tick, _ in world.bought):
        world.bought.clear()
    world.bought.setdefault((world.tick, asset), Counter())[world.actor] += total
    return total


def sell(world: World, good: str, qty: int) -> int:
    """Sell up to ``qty`` of the player's ``good`` to NPCs below their stock target, at today's
    price. Each buyer bids what it would bid in the market (same budget and food reserve), and a
    short supply is shared out equally, as in the market. The player pays the market tax like any
    seller. Returns units sold."""
    asset = _good(world, good)
    qty = _positive(qty)
    held = world.ledger.balance(world.actor, asset)
    if held <= 0:
        raise ActionError(f"you hold no {good}")
    price = world.unit_price(asset)
    bids = _bids(world, asset, price)
    units = min(qty, held, sum(q for _, q in bids))
    if units <= 0:
        raise ActionError(f"nobody wants to buy {good} at {price}, or can afford to")
    bought = ration(units, bids, world.rng.stream(world.actor))
    tax_rate = world.config.town.market_tax
    for buyer, n in sorted(bought.items()):
        if not n:
            continue
        value = n * price
        world.ledger.transfer(world.actor, buyer, asset, n, tick=world.tick, reason="player sale")
        world.ledger.transfer(
            buyer, world.actor, Asset.COIN, value, tick=world.tick, reason="pays player"
        )
        world.ledger.transfer(
            world.actor,
            TOWN,
            Asset.COIN,
            int(value * tax_rate),
            tick=world.tick,
            reason="market tax",
        )
    return sum(bought.values())


def give(world: World, to: str, what: str, qty: int) -> int:
    """Give another player ``qty`` coin (``what="coin"``) or units of a good. Whoever gives must
    hold at least their starting coin afterwards, whichever it is. Returns ``qty``."""
    if not world.shared:
        raise ActionError("this world has one player, so there is nobody to give to")
    assert world.config.players is not None
    if not world.config.players.may_give:
        raise ActionError("this world doesn't let players give each other things")
    if not isinstance(to, str) or to not in world.players:
        raise ActionError(f"no player {to!r}")
    if world.players[to].away:
        raise ActionError(f"{to} isn't in town")
    receiver = players.account(to)
    if receiver == world.actor:
        raise ActionError("that's you")
    asset = Asset.COIN if what == Asset.COIN else _good(world, what)
    qty = _positive(qty)
    held = world.ledger.balance(world.actor, asset)
    if held < qty:
        raise ActionError(f"you have {held} {what}")
    if (short := (qty if asset == Asset.COIN else 0) - players.spare(world, world.actor)) > 0:
        raise ActionError(
            "you can only give away what you've gained: that would leave you "
            f"{short} coin short of the {world.original.player_wallet} you started with"
        )
    world.ledger.transfer(world.actor, receiver, asset, qty, tick=world.tick, reason="gift")
    return qty


def caravan(world: World, good: str, qty: int) -> int:
    """Order goods from outside. Returns the arrival tick."""
    asset = _good(world, good)
    qty = _positive(qty)
    if world.ledger.balance(OUTSIDE, asset) < qty:
        raise ActionError(f"no caravan carries {good} (outside stock too low)")
    cost = _caravan_cost(world, asset, qty)
    if world.ledger.balance(world.actor, Asset.COIN) < cost:
        raise ActionError(f"a caravan of {qty} {good} costs {cost} coin")
    world.ledger.transfer(world.actor, OUTSIDE, Asset.COIN, cost, tick=world.tick, reason="caravan")
    # Reserve the goods now so two caravans cannot sell the same stock.
    world.ledger.transfer(OUTSIDE, IN_TRANSIT, asset, qty, tick=world.tick, reason="caravan")
    arrival = world.tick + world.config.contracts.caravan_days
    world.pending_caravans.append((arrival, str(asset), qty, world.actor))
    return arrival


def wagon_in(world: World, house: str, load: dict[str, int]) -> int:
    """A trading house unloads what came by road and offers its goods for sale. Only the realm this
    town belongs to does this (``questless.realm``)."""
    _check_house(world, house)
    return sum(roads.unload(world, house, load).values())


def wagon_out(
    world: World, house: str, buy: dict[str, int], coin: int = 0, pay: int = 0
) -> dict[str, int]:
    """A trading house buys up to ``buy`` of each good, pays ``pay`` coin to the people who haul,
    and sends off what it bought with up to ``coin`` coin. Returns the load."""
    _check_house(world, house)
    return roads.load_up(world, house, buy, coin, pay)


def fund(world: World, coin: int) -> int:
    """The realm's common fund pays the town ``coin``, or takes it if below 0."""
    _check_town(world)
    if world.ledger.balance(TOWN, Asset.COIN) < -coin:
        raise ActionError(f"the town has less than {-coin} coin")
    roads.settle_fund(world, coin)
    return coin


def set_off(world: World, to: str, load: dict[str, int], who: str | None = None) -> dict[str, int]:
    """The player leaves for another town of the realm with ``load``, coin included. ``who`` says
    which, where several share it."""
    _check_town(world)
    account = _traveller(world, who)
    for name, qty in load.items():
        have = world.ledger.balance(account, Asset(name))
        if type(qty) is not int or qty < 1 or qty > have:
            raise ActionError(f"can't take {qty!r} {name}: you have {have}")
    for c in world.contracts.live():  # nobody leads guards from another town
        if c.accepted_by == account and c.progress.get("hands"):
            c.progress["hands"] = 0
    roads.set_off(world, account, load)
    if who is not None:
        world.players[who].away = True
    return load


def arrive(
    world: World,
    origin: str,
    load: dict[str, int],
    who: str | None = None,
    standing: dict[str, Any] | None = None,
) -> dict[str, int]:
    """The player comes into town with the ``load`` they left another with. Where several share the
    realm, ``who`` says which and ``standing`` is what they've earned the right to elsewhere."""
    _check_town(world)
    if who is not None and standing is not None:
        players.arrive(world, who, standing)
    roads.arrive(world, _traveller(world, who), load)
    return load


def job_news(world: World, who: str, ran_out: int, elsewhere: int) -> None:
    """The realm tells the town a player is in what became of their jobs in other towns."""
    _check_town(world)
    _traveller(world, who)
    players.hear(world, who, ran_out, elsewhere)


def fall_quiet(world: World) -> None:
    """The realm lets a town nobody is near run by habit (``questless.sim.quiet``)."""
    why = "it is quiet already" if world.quiet else quiet.why_not(world)
    if why:
        raise ActionError(f"this town can't fall quiet: {why}")
    quiet.fall_quiet(world)


def wake(world: World) -> None:
    """Somebody comes near, so everyone in town goes back to living their own life."""
    if world.quiet is None:
        raise ActionError("this town isn't quiet")
    quiet.wake(world)


def _traveller(world: World, who: str | None) -> str:
    if who is None:
        return world.actor
    if who not in world.players:
        raise ActionError(f"no player {who!r}")
    return players.account(who)


def _check_town(world: World) -> None:
    if world.config.traders is None:
        raise ActionError("this world isn't a town in a realm")


def _check_house(world: World, house: str) -> None:
    if house not in (world.config.traders or {}):
        raise ActionError(f"no trading house {house!r} works in this town")


def deliver(world: World, contract_id: str) -> str:
    c = _contract(world, contract_id)
    if c.status is not Status.ACCEPTED:
        raise ActionError(f"accept {contract_id} before delivering it")
    if c.accepted_by != world.actor:
        raise ActionError(f"{contract_id} is somebody else's job")
    if c.kind is ContractKind.GUARD:
        try:
            guarding.finish(world, c)
        except ValueError as exc:
            raise ActionError(str(exc)) from exc
        return contract_id
    if c.kind is ContractKind.INVESTIGATE:
        raise ActionError(f"{contract_id} ends when you name who did it (accuse)")
    if c.kind is ContractKind.TRUCE:
        raise ActionError(f"{contract_id} is paid by itself when the truce ends")
    if c.kind.value != "transport" and world.ledger.balance(world.actor, c.good) < c.qty:
        have = world.ledger.balance(world.actor, c.good)
        raise ActionError(f"{contract_id} needs {c.qty} {c.good}; you have {have}")
    try:
        world.contracts.fulfil(world, contract_id, world.actor)
    except ValueError as exc:
        raise ActionError(str(exc)) from exc
    hauled = c.outcome.get("hauled", c.qty)
    rep_earned = (c.rep_reward * hauled) // c.qty if c.qty > 0 else c.rep_reward
    adjust_reputation(world, c, +rep_earned)
    players.delivered(world, world.actor)
    return contract_id


def abandon(world: World, contract_id: str) -> str:
    """Give an accepted contract back. It reopens for the rest of its time; reputation suffers."""
    c = _contract(world, contract_id)
    if c.status is not Status.ACCEPTED:
        raise ActionError(f"{contract_id} is not accepted")
    if c.accepted_by != world.actor:
        raise ActionError(f"{contract_id} is somebody else's job")
    if "agreed" in c.progress:
        raise ActionError("the truce is agreed, and you'll be paid when it ends")
    adjust_reputation(world, c, -c.rep_reward)  # needs accepted_by, so before clearing it
    players.let_down(world, world.actor)
    c.status = Status.OPEN
    c.accepted_by = None
    # What was found out stays known, and what was proposed stays said.
    if c.kind not in (ContractKind.INVESTIGATE, ContractKind.TRUCE):
        c.progress = {}
    return contract_id


def guard(world: World, contract_id: str, hands: int) -> int:
    """On a guard job, lead this many armed hands from today until told otherwise. The limit is
    for all their jobs together. Each eats from the player's food and carries one of their weapons.
    0 sends everyone home. Returns how many can set out as things stand."""
    c = _contract(world, contract_id)
    if c.kind is not ContractKind.GUARD:
        raise ActionError(f"{contract_id} isn't a guard job")
    if c.status is not Status.ACCEPTED or c.accepted_by != world.actor:
        raise ActionError(f"{contract_id} isn't your job: accept it first")
    assert world.config.quests is not None and world.config.quests.guard is not None
    most = world.config.quests.guard.hands
    if isinstance(hands, bool) or not isinstance(hands, int) or not 0 <= hands <= most:
        raise ActionError(f"hands must be a whole number from 0 to {most}")
    if hands and guarding.takes_part_in_raids(world, world.actor):
        raise ActionError("those who rob the road can't be paid to guard it")
    others = guarding.led_elsewhere(world, c)
    if hands and hands + others > most:
        raise ActionError(f"you can lead {most} hands in all, and {others} are on another job")
    ready = guarding.muster(world, world.actor, {c.id: hands}).get(c.id, (0, 0))[0]
    if hands and not ready:
        weapon, _ = guarding.gear(world)
        needs = world.config.needs
        gear = f" and one {weapon} to carry" if weapon else ""
        raise ActionError(f"each needs {needs.food_per_day} {needs.staple} a day{gear}")
    c.progress["hands"] = hands
    return ready


def look_into(world: World, contract_id: str, lead: str) -> Any:
    """On an investigation, follow one lead (``cases.LEADS``), at most one a day. Returns what is
    true of the thief. Each takes a share off the pay."""
    c = _investigation(world, contract_id)
    if not isinstance(lead, str):
        raise ActionError("lead must be text")
    try:
        return cases.look_into(world, c, lead)
    except ValueError as exc:
        raise ActionError(str(exc)) from exc


def accuse(world: World, contract_id: str, npc_id: str) -> bool:
    """End an investigation by naming one of the suspects. Returns whether it was them. The wrong
    name earns nothing and costs reputation."""
    c = _investigation(world, contract_id)
    if not isinstance(npc_id, str):
        raise ActionError("npc_id must be text")
    try:
        return cases.accuse(world, c, npc_id)
    except ValueError as exc:
        raise ActionError(str(exc)) from exc


def propose_toll(world: World, contract_id: str, toll: int) -> dict[str, bool]:
    """On a truce job, name a toll in coin a day, at most once a day. Returns whether the ``crew``
    and the ``owners`` would live with it. If both would, the truce begins."""
    c = _contract(world, contract_id)
    if c.kind is not ContractKind.TRUCE:
        raise ActionError(f"{contract_id} isn't a truce to broker")
    if c.status is not Status.ACCEPTED or c.accepted_by != world.actor:
        raise ActionError(f"{contract_id} isn't your job: accept it first")
    if guarding.takes_part_in_raids(world, world.actor):
        raise ActionError("the owners don't trust a go-between who is with the raiders")
    try:
        return truces.propose(world, c, _positive(toll))
    except ValueError as exc:
        raise ActionError(str(exc)) from exc


def _investigation(world: World, contract_id: str) -> Contract:
    c = _contract(world, contract_id)
    if c.kind is not ContractKind.INVESTIGATE:
        raise ActionError(f"{contract_id} isn't an investigation")
    if c.status is not Status.ACCEPTED or c.accepted_by != world.actor:
        raise ActionError(f"{contract_id} isn't your job: accept it first")
    return c


def shock(
    world: World,
    effect: str,
    factor: float,
    duration: int,
    name: str,
    site: str | None = None,
    good: str | None = None,
) -> str:
    """Introduce an economic shock starting today. Not in a world with a story desk: there, every
    pressure from outside comes out of the published budget (``press``)."""
    if world.config.story is not None:
        raise ActionError("this world has a story desk, so use its pressures instead (press)")
    try:
        eff = ShockEffect(effect)
    except ValueError as exc:
        raise ActionError(str(exc)) from None
    if site and site not in world.config.sites:
        raise ActionError(f"{site!r} is not one of: {', '.join(world.config.sites)}")
    where = Site(site) if site else None
    if eff is ShockEffect.SITE_OUTPUT and where is None:
        raise ActionError("site_output shocks need a site")
    if _positive(duration) > MAX_DURATION:
        raise ActionError(f"duration must be at most {MAX_DURATION:,} days")
    if not isinstance(name, str) or not name.strip():
        raise ActionError("a shock needs a name")
    if isinstance(factor, bool) or not isinstance(factor, int | float):
        raise ActionError("factor must be a number")
    if isinstance(factor, float) and not math.isfinite(factor):
        raise ActionError("factor must be a finite number")
    if factor > MAX_FACTOR:
        raise ActionError(f"factor must be at most {MAX_FACTOR:,}")
    if factor < 0:
        raise ActionError("factor must be >= 0")
    start = world.tick
    try:
        asset = None if good is None else _good(world, good)
        new = Shock(name, eff, start, start + duration, factor, where, "user", asset)
        cfg = world.config
        _check_hoarding(new, "shock", cfg.professions, cfg.needs, cfg.traits)
    except ConfigError as exc:
        raise ActionError(str(exc)) from None
    world.modifiers.add(new)
    return name


def press(
    world: World,
    pressure: str,
    days: int,
    why: str,
    strength: float = 1.0,
    by: str | None = None,
    proposal: str | None = None,
    check: dict[str, Any] | None = None,
) -> str:
    """As the storyteller, start one of the world's published pressures today (docs/STORY_DESK.md).
    It costs points from the world's budget and can't be changed or withdrawn afterwards. In a
    world with ``[steering]``, ``by`` says who is asking (docs/STEERING.md)."""
    try:
        story.press(world, pressure, days, why, strength, by=by, proposal=proposal, check=check)
    except ConfigError as exc:
        raise ActionError(str(exc)) from exc
    return pressure


def propose(
    world: World, by: str, pressure: str, days: int, why: str, strength: float = 1.0
) -> str:
    """In a world steered by votes, put a pressure to the vote. Returns the proposal's id."""
    try:
        return steering.propose(world, by, pressure, days, why, strength).id
    except ConfigError as exc:
        raise ActionError(str(exc)) from exc


def propose_rule(
    world: World,
    by: str,
    rule: str,
    value: Any,
    why: str,
    aim: dict[str, Any] | None = None,
    days: int | None = None,
) -> str:
    """In a world whose rules can be voted on, ask for one to change. Returns the proposal's id."""
    try:
        return steering.propose_rule(world, by, rule, value, why, aim, days).id
    except ConfigError as exc:
        raise ActionError(str(exc)) from exc


def change_rule(world: World, proposal: str) -> str:
    """Carry out a vote to change a rule. The world does it by itself on the closing day."""
    try:
        return steering.change_rule(world, proposal).rule
    except ConfigError as exc:
        raise ActionError(str(exc)) from exc


def vote(world: World, by: str, proposal: str, yes: bool) -> str:
    """Vote on an open proposal, or change a vote already cast."""
    try:
        return steering.vote(world, by, proposal, yes).id
    except ConfigError as exc:
        raise ActionError(str(exc)) from exc


def found(world: World, institution_id: str, charter: dict[str, Any]) -> str:
    """Start an institution with the player's own coin. ``charter`` is the same table a scenario
    uses (docs/INSTITUTIONS.md). The world's ``[chartering]`` law applies, and a player can't
    grant themselves public money."""
    law = world.config.law
    if not law.players_may_found:
        raise ActionError("this world doesn't let players found institutions")
    if not isinstance(charter, dict):
        raise ActionError("charter: expected a table")
    try:
        inst_id = _name(institution_id, "institution_id")
        parsed = parse_charter(charter, "charter", law)
    except ConfigError as exc:
        raise ActionError(str(exc)) from exc
    if inst_id in world.institutions:
        raise ActionError(f"{inst_id!r} is taken")
    if parsed.town_grant:
        raise ActionError("charter.town_grant: only the town can give public money")
    if parsed.raids and not law.players_may_raid:
        raise ActionError("this world doesn't let players found pirate crews")
    if parsed.treasury < law.min_treasury:
        raise ActionError(f"charter.treasury: put in at least {law.min_treasury} coin")
    if world.ledger.balance(world.actor, Asset.COIN) < parsed.treasury:
        raise ActionError(f"founding it costs {parsed.treasury} coin")
    _check_running(world)
    institutions.found(world, inst_id, parsed, world.actor)
    return inst_id


def _check_running(world: World) -> None:
    """Guilds and institutions count alike."""
    running = sum(i.founder == world.actor and i.is_open for i in world.institutions.values())
    running += sum(g.founder == world.actor and g.is_open for g in world.guilds.values())
    if running >= world.config.law.max_per_player:
        raise ActionError(f"you already run {running}, the most this world allows")


def found_guild(world: World, guild_id: str, charter: dict[str, Any]) -> str:
    """Start a guild with the player's own coin, for trades that already have one. People decide
    for themselves whether to switch to it (sim/founded.py)."""
    law = world.config.law
    if not law.players_may_found or not world.config.guilds_enabled:
        raise ActionError("this world doesn't let players found guilds")
    if not isinstance(charter, dict):
        raise ActionError("charter: expected a table")
    try:
        gid = _name(guild_id, "guild_id")
        terms = parse_guild(charter, "charter", law)
    except ConfigError as exc:
        raise ActionError(str(exc)) from exc
    if gid in world.guilds:
        raise ActionError(f"{gid!r} is taken")
    if terms["name"].casefold() in {g.name.casefold() for g in world.guilds.values()}:
        raise ActionError(f"there is already a guild called {terms['name']!r}")
    trades = sorted({str(p) for g in world.config.guilds.values() for p in g.professions})
    for trade in terms["professions"]:
        if trade not in trades:
            raise ActionError(f"no guild takes {trade!r}; choose from: {', '.join(trades)}")
    if terms["treasury"] < law.min_treasury:
        raise ActionError(f"charter.treasury: put in at least {law.min_treasury} coin")
    if world.ledger.balance(world.actor, Asset.COIN) < terms["treasury"]:
        raise ActionError(f"founding it costs {terms['treasury']} coin")
    _check_running(world)
    founded.found(world, gid, terms, world.actor)
    return gid


def run_guild(world: World, guild_id: str, **terms: Any) -> str:
    """Change what your guild charges or offers, from today: ``dues_rate`` or any of
    ``GUILD_TERMS``. Members who don't like it can leave when they next think it over."""
    guild = _own_guild(world, guild_id)
    unknown = sorted(set(terms) - {"dues_rate", *GUILD_TERMS})
    if unknown or not terms:
        raise ActionError(f"choose from: dues_rate, {', '.join(GUILD_TERMS)}")
    try:
        dues = terms.pop("dues_rate", None)
        rate = guild.dues_rate if dues is None else parse_dues(dues, "guild", world.config.law)
        policy = dataclasses.replace(guild.policy, **parse_terms(terms, "guild", world.config.law))
    except ConfigError as exc:
        raise ActionError(str(exc)) from exc
    guild.dues_rate, guild.policy = rate, policy
    return guild_id


def close_guild(world: World, guild_id: str) -> str:
    """Close your guild. Its members go back to their trades' own guilds."""
    founded.close(world, _own_guild(world, guild_id))
    return guild_id


def _own_guild(world: World, guild_id: str) -> Guild:
    guild = world.guilds.get(guild_id) if isinstance(guild_id, str) else None
    if guild is None or guild.founder != world.actor or not guild.is_open:
        raise ActionError(f"you don't run a guild called {guild_id!r}")
    return guild


def support(world: World, institution_id: str, coin: int) -> str:
    """Give an open institution coin, such as a bank facing a run. It's a gift, not a loan."""
    inst = _institution(world, institution_id)
    coin = _positive(coin)
    if world.ledger.balance(world.actor, Asset.COIN) < coin:
        raise ActionError(f"you don't have {coin} coin")
    institutions.support(world, inst, world.actor, coin)
    return institution_id


def rescue(world: World, appeal_id: str, coin: int) -> int:
    """Answer an institution's appeal, in full or in part. Paid back with a bonus if it recovers,
    and only after its customers if it fails. Returns the coin it still needs."""
    appeal = world.appeals.get(appeal_id) if isinstance(appeal_id, str) else None
    if appeal is None:
        raise ActionError(f"no appeal {appeal_id!r}")
    if appeal.status is not appeals.AppealStatus.OPEN:
        raise ActionError(f"{appeal_id} is {appeal.status}, not open")
    _institution(world, appeal.institution)
    coin = _positive(coin)
    if coin > appeal.left:
        raise ActionError(f"{appeal_id} needs only {appeal.left} more")
    if world.ledger.balance(world.actor, Asset.COIN) < coin:
        raise ActionError(f"you don't have {coin} coin")
    appeals.rescue(world, appeal, world.actor, coin)
    return appeal.left


def close(world: World, institution_id: str) -> str:
    """Close an institution the player founded. Customers are paid first, then the charter's
    ``remainder``, once its loans are in."""
    inst = _institution(world, institution_id)
    if inst.founder != world.actor:
        raise ActionError(f"you didn't found {institution_id!r}")
    institutions.wind_up(world, inst, "closing")
    if (appeal := appeals.live_for(world, institution_id)) is not None:
        appeals.withdraw(world, appeal)
    return institution_id


def take_post(world: World, institution_id: str) -> str:
    """Take a seat at an institution, to make its decisions (``questless.sim.posts``). One post at
    a time."""
    if not world.config.law.players_may_work:
        raise ActionError("this world doesn't let players hold posts")
    inst = _institution(world, institution_id)
    if (at := posts.held_by(world, world.actor)) is not None:
        raise ActionError(f"you already hold a post at {at.id!r}")
    if inst.charter.raids and not world.config.law.players_may_raid:
        raise ActionError("this world doesn't let players join pirate crews")
    if not inst.staff:
        raise ActionError(f"{institution_id!r} has no seat to take")
    if inst.desk is not None:
        raise ActionError(f"another player has the seat at {institution_id!r}")
    posts.take(world, inst, world.actor)
    return inst.charter.staff.title


def leave_post(world: World) -> str:
    inst = _post(world)
    posts.leave(world, inst)
    return inst.id


def decide(
    world: World,
    question: str,
    choice: str,
    pay_now: int | None = None,
    days: int | None = None,
) -> str:
    """Decide something on today's agenda. For a case, ``pay_now`` is the most to take today and
    ``days`` how long the borrower has before the rest is written off. Both default to the usual
    rule and can't go beyond it. Deciding again replaces the decision."""
    inst = _post(world)
    q = next((q for q in posts.agenda(world, inst) if q.id == question), None)
    if q is None:
        raise ActionError(f"{question!r} isn't waiting at {inst.id!r} today")
    if q.barred:
        raise ActionError(f"you can't decide this one: {q.barred}")
    if choice not in q.choices:
        raise ActionError(f"choice must be one of: {', '.join(q.choices)}")
    decision = Decision(choice)
    if q.kind == "case":
        pay_now = q.usual["pay_now"] if pay_now is None else pay_now
        days = q.usual["days"] if days is None else days
        for name, value, least in (("pay_now", pay_now, 0), ("days", days, 1)):
            most = q.usual[name]
            if isinstance(value, bool) or not isinstance(value, int) or not least <= value <= most:
                raise ActionError(f"{name} must be a whole number from {least} to {most}")
        decision = Decision(choice, pay_now, days)
    elif pay_now is not None or days is not None:
        raise ActionError("pay_now and days are only for cases")
    posts.decide(inst, q, decision)
    return choice


def _post(world: World) -> institutions.Institution:
    inst = posts.held_by(world, world.actor)
    if inst is None:
        raise ActionError("you don't hold a post")
    return inst


def _institution(world: World, institution_id: str) -> institutions.Institution:
    known = isinstance(institution_id, str)
    inst = world.institutions.get(institution_id) if known else None
    if inst is None:
        raise ActionError(f"no institution {institution_id!r}")
    if not inst.is_open:
        raise ActionError(f"{institution_id!r} is no longer open")
    return inst


def check_in(world: World, today: str) -> str:
    """A sign of life from whoever runs a world with a ``[promise]``, on the real day ``today``."""
    return _kept(promise.check_in, world, today)


def announce_end(world: World, last: str, why: str, today: str) -> str:
    """Tell players that ``last`` is the last real day this world is promised to run. The first
    time it must be as far off as the promise says. After that it can only be put off."""
    return _kept(promise.announce_end, world, last, why, today)


def call_off_end(world: World, today: str) -> str:
    """The world isn't ending after all."""
    return _kept(promise.call_off_end, world, today)


def hand_over(
    world: World,
    keeper: str,
    why: str,
    today: str,
    agreed: bool = False,
    origin: str | None = None,
    trust_clock: bool = False,
) -> str:
    """``keeper`` runs the world from now on. Unless its last keeper has ``agreed``, that takes an
    end that has come, or a long enough silence. ``origin`` is the state hash of the copy they
    start from. ``trust_clock`` says that a last sign of life with a date still to come was the
    wrong one, so it doesn't count."""
    who = _kept(promise.hand_over, world, keeper, why, today, agreed, origin, trust_clock)
    assert world.config.promise is not None  # or that would have been refused
    promise.pass_power(world, world.config.promise.power_passes_to, who)
    for p in world.players.values():
        if p.public is not None:  # what's signed for a copy is no good in the original
            since = world.standing.keepers[-1].since
            p.chain = signing.after_handover(p.chain, who, since, origin)
    return who


def copy_taken(world: World, who: str, today: str) -> str:
    """A player was sent a whole copy of a world with a ``[promise]``, on the real day ``today``."""
    return _kept(promise.copy_taken, world, who, today)


def pass_power(world: World, to: str, keeper: str) -> None:
    """The realm this town belongs to has been taken over (``Realm.act``)."""
    _check_town(world)
    promise.pass_power(world, to, keeper)


def open_link(world: World, partner: str, goods: Any, series: int | None = None) -> str:
    """Let another world trade with this one's ``[port]``, on trial (docs/LINKED_WORLDS.md).
    ``goods`` lists what may cross, or maps the partner's name for each to ours."""
    return _kept(port.open_link, world, partner, goods, series).status


def pause_link(world: World, partner: str, why: str) -> str:
    return _kept(port.pause_link, world, partner, why).status


def resume_link(world: World, partner: str) -> str:
    return _kept(port.resume_link, world, partner).status


def close_link(world: World, partner: str, why: str) -> str:
    """Goods that were sent and not answered yet come back."""
    return _kept(port.close_link, world, partner, why).status


def trust_link(world: World, partner: str) -> str:
    """End a partner's trial, once it has lasted ``trial_days`` and goods have gone both ways."""
    return _kept(port.trust_link, world, partner).status


def settle_link(world: World, partner: str, why: str) -> str:
    """Count what either side is ahead as nothing from now on."""
    return _kept(port.settle_link, world, partner, why).status


def take_stock(world: World) -> None:
    """Measure again what prices are normal here, after a while without trade."""
    _kept(port.take_stock, world)


def hear_link(world: World, partner: str, letter: dict[str, Any], past: str | None = None) -> str:
    """A partner's letter. Only ``questless.link`` takes this, once it knows who wrote it."""
    return _kept(port.hear_link, world, partner, letter, past)


def _kept(action: Callable[..., Any], world: World, *args: Any) -> Any:
    try:
        return action(world, *args)
    except ConfigError as exc:
        raise ActionError(str(exc)) from exc


ACTIONS: dict[str, Callable[..., Any]] = {
    "join": join,
    "ready": ready,
    "sign_with": sign_with,
    "unlock": unlock,
    "accept": accept,
    "buy": buy,
    "sell": sell,
    "give": give,
    "caravan": caravan,
    "deliver": deliver,
    "abandon": abandon,
    "guard": guard,
    "look_into": look_into,
    "accuse": accuse,
    "propose_toll": propose_toll,
    "shock": shock,
    "press": press,
    "propose": propose,
    "propose_rule": propose_rule,
    "change_rule": change_rule,
    "vote": vote,
    "found": found,
    "found_guild": found_guild,
    "run_guild": run_guild,
    "close_guild": close_guild,
    "support": support,
    "rescue": rescue,
    "close": close,
    "take_post": take_post,
    "leave_post": leave_post,
    "decide": decide,
    "check_in": check_in,
    "announce_end": announce_end,
    "call_off_end": call_off_end,
    "hand_over": hand_over,
    "copy_taken": copy_taken,
    "pass_power": pass_power,
    "open_link": open_link,
    "pause_link": pause_link,
    "resume_link": resume_link,
    "close_link": close_link,
    "trust_link": trust_link,
    "settle_link": settle_link,
    "take_stock": take_stock,
    "hear_link": hear_link,
    "wagon_in": wagon_in,
    "wagon_out": wagon_out,
    "fund": fund,
    "set_off": set_off,
    "arrive": arrive,
    "job_news": job_news,
    "fall_quiet": fall_quiet,
    "wake": wake,
}


@dataclass(frozen=True, slots=True)
class Quote:
    """What a contract would earn the player if sourced the cheapest feasible way today."""

    source: str  # "market", "caravan", "in hand" (holding enough), "haul" (transport), "guard" or
    # "investigate" (naming the right person today) or "truce" (the most it can pay)
    cost: int
    profit: int  # reward - cost; can be negative


def quote_buy(world: World, asset: Asset, qty: int) -> int | None:
    """Coin to buy ``qty`` at today's price, or ``None`` if sellers hold fewer than that.
    Pure: reads the same surplus ``buy`` would, changes nothing."""
    if sum(units for _, units in _asks(world, asset)) < qty:
        return None
    return qty * world.unit_price(asset)


def quote_caravan(world: World, asset: Asset, qty: int) -> int | None:
    """Coin for a caravan of ``qty``, or ``None`` if the outside stock is too low. Pure."""
    if world.ledger.balance(OUTSIDE, asset) < qty:
        return None
    return _caravan_cost(world, asset, qty)


def quote_contract(world: World, contract: Contract, holder: str) -> Quote | None:
    """Estimated profit on ``contract`` for whoever has the account ``holder``: reward minus the
    cheaper of buying the missing units at market or importing them by caravan in time. ``None`` if
    neither can source them. Only an estimate: buying moves the price, and other buyers may get
    there first."""
    if contract.kind is ContractKind.TRANSPORT:  # the player hauls what is already there
        current_backlog = sum(
            min(qty, world.ledger.balance(world.npcs[nid].site_account, contract.good))
            for nid, qty in contract.beneficiaries.items()
            if nid in world.npcs
        )
        if current_backlog <= 0:
            return None
        est_reward = (contract.reward * current_backlog) // contract.qty
        return Quote("haul", 0, est_reward)
    if contract.kind is ContractKind.GUARD:
        spend = guarding.cost(world, contract)
        return Quote("guard", spend, contract.reward - spend)
    if contract.kind is ContractKind.INVESTIGATE:
        return Quote("investigate", 0, cases.pay_now(world, contract))
    if contract.kind is ContractKind.TRUCE:
        return Quote("truce", 0, contract.reward)
    missing = max(contract.qty - world.ledger.balance(holder, contract.good), 0)
    if not missing:
        return Quote("in hand", 0, contract.reward)
    options = [("market", quote_buy(world, contract.good, missing))]
    if world.tick + world.config.contracts.caravan_days < contract.deadline_tick:
        options.append(("caravan", quote_caravan(world, contract.good, missing)))
    feasible = [(cost, source) for source, cost in options if cost is not None]
    if not feasible:
        return None
    cost, source = min(feasible)
    return Quote(source, cost, contract.reward - cost)


def receive_caravans(world: World) -> None:
    """Called at the start of each tick: caravans due today unload to whoever ordered them."""
    due = [c for c in world.pending_caravans if c[0] <= world.tick]
    world.pending_caravans = [c for c in world.pending_caravans if c[0] > world.tick]
    for _, good, qty, owner in sorted(due):
        world.ledger.transfer(
            IN_TRANSIT, owner, Asset(good), qty, tick=world.tick, reason="caravan"
        )


def _contract(world: World, contract_id: str):
    known = world.contracts.contracts
    c = known.get(contract_id) if isinstance(contract_id, str) else None
    if c is None:
        raise ActionError(f"no contract {contract_id}")
    if world.tick >= c.deadline_tick:
        raise ActionError(f"{contract_id} has passed its deadline")
    return c


def _buy_allowance(world: World, asset: Asset, asks: list[tuple[str, int]]) -> int:
    """Units the player may still buy today: ``max_buy_share`` of the day's sellable stock (what
    is on offer now plus what players already bought today), at least 1 while any is on offer. In a
    shared world that is for all of them together, and each has ``buy_share_each`` inside it."""
    share = world.config.max_buy_share
    on_offer = sum(units for _, units in asks)
    if share >= 1:
        return on_offer
    today = world.bought.get((world.tick, asset), Counter())
    bought, mine = today.total(), today[world.actor]
    left = max(int(share * (on_offer + bought)), 1) - bought
    if world.config.players is not None:
        each = max(int(world.config.players.buy_share_each * (on_offer + bought)), 1)
        left = min(left, each - mine)
    return max(left, 0)


def _caravan_cost(world: World, asset: Asset, qty: int) -> int:
    return math.ceil(qty * world.config.goods[asset].base_price * world.config.caravan_markup)


def _good(world: World, name: str) -> Asset:
    if name == Asset.COIN:
        raise ActionError("coin is not a good")
    if not isinstance(name, str) or name not in world.config.goods:
        raise ActionError(f"unknown good {name!r}")
    return Asset(name)


def _positive(qty: int) -> int:
    if not isinstance(qty, int) or isinstance(qty, bool) or qty <= 0:
        raise ActionError(f"quantity must be a positive integer, got {qty!r}")
    if qty > MAX_QTY:
        raise ActionError("quantity is too large")
    return qty

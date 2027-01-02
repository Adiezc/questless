# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""``[theft]``: people who go hungry may steal food (off unless a world asks for it).

At night, after the market has closed, each person who went hungry that day and still has nothing
to eat may take some of the staple from somebody with plenty. The goods move through the ledger like
any others, and the thief eats them the next morning. Everybody hears who was robbed, and nobody who
did it: only an investigation finds out (``questless.contracts.cases``). Whoever has been caught is
watched for a while and doesn't steal.

Nothing here feeds anybody. Theft moves food from people with plenty to people with none, so it ends
when hunger does.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import TYPE_CHECKING, Any

from questless.sim.entities import NPC, TOWN
from questless.sim.ledger import Asset

if TYPE_CHECKING:
    from questless.contracts.cases import Case
    from questless.sim.world import TickStats, World


@dataclass(frozen=True)
class TheftConfig:
    chance: float = 0.05  # that somebody hungry with nothing to eat steals on a given night
    take: int = 3  # most units taken at once
    watched: int = 30  # days that somebody who was caught doesn't steal


@dataclass(frozen=True, slots=True)
class Stolen:
    """What everybody knows of a theft."""

    victim: str
    speaks_for: str  # the account of the victim's guild, or the town's
    good: Asset
    qty: int


@dataclass(slots=True)
class Crime:
    """What nobody in town knows, apart from who was caught."""

    tonight: list[tuple[Stolen, str]] = field(default_factory=list)  # and who did it
    caught: dict[str, int] = field(default_factory=dict)  # person -> the day
    cases: dict[str, Case] = field(default_factory=dict)  # of live jobs, by contract


def parse_theft(table: Any) -> TheftConfig:
    from questless.config import ConfigError, _fraction, _keys, _pos_int

    known = asdict(TheftConfig())
    _keys(table, "theft", required=set(), optional=set(known))
    v = {**known, **table}
    out = TheftConfig(
        chance=_fraction(v["chance"], "theft.chance"),
        take=_pos_int(v["take"], "theft.take"),
        watched=_pos_int(v["watched"], "theft.watched"),
    )
    if not out.chance:
        raise ConfigError("theft.chance: must be above 0")
    if out.take > 100:
        raise ConfigError("theft.take: must be at most 100")
    return out


def went_hungry(world: World, npc: NPC) -> bool:
    return npc.hunger > world.config.needs.hungry_after


def night(world: World, stats: TickStats) -> None:
    rules, crime = world.config.theft, world.crime
    if rules is None or crime is None:
        return
    needs, held = world.config.needs, world.ledger.balance
    board = world.contracts.contracts
    crime.cases = {k: v for k, v in crime.cases.items() if board[k].live}
    over = world.tick - rules.watched
    crime.caught = {who: day for who, day in crime.caught.items() if day > over}
    crime.tonight = []
    rng = world.rng.stream("theft")
    for thief in world.npcs_in_order():
        has = held(thief.account, needs.staple)
        if thief.site_account != thief.account:
            has += held(thief.site_account, needs.staple)
        if not went_hungry(world, thief) or has >= needs.food_per_day or thief.id in crime.caught:
            continue
        if rng.random() >= rules.chance:
            continue
        # Somebody who would still have a day's food left.
        plenty = {
            n.id: q
            for n in world.npcs_in_order()
            if n is not thief
            and (q := held(n.account, needs.staple)) >= rules.take + needs.food_per_day
        }
        if not plenty:
            return
        victim = world.npcs[rng.choices(list(plenty), list(plenty.values()))[0]]
        world.ledger.transfer(
            victim.account,
            thief.account,
            needs.staple,
            rules.take,
            tick=world.tick,
            reason="theft",
        )
        guild = world.guilds.get(victim.guild_id or "")
        speaks = guild.account if guild is not None and guild.is_open else TOWN
        known = Stolen(victim.id, speaks, needs.staple, rules.take)
        crime.tonight.append((known, thief.id))
        stats.stolen.append(known)


def hidden(world: World, npc_id: str, good: Asset) -> int:
    """What somebody stole tonight and nobody knows they have. Without this, a job for food would
    ask for less on their behalf, and give them away."""
    tonight = world.crime.tonight if world.crime else []
    return sum(t.qty for t, thief in tonight if thief == npc_id and t.good == good)


def state(world: World) -> dict[str, Any]:
    crime = world.crime
    assert crime is not None
    return {
        "caught": dict(sorted(crime.caught.items())),
        "cases": {k: [c.culprit, c.asked_on] for k, c in sorted(crime.cases.items())},
    }

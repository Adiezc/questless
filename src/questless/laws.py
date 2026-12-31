# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""Laws that say what they're for, and whether they worked.

A proposal to change a rule can carry an aim (``questless.aims``) and a number of days. If it's
carried, the rule changes for that long and then goes back by itself, unless people vote again.

Two different questions follow, and they're kept apart:

- ``laws`` answers "did we get what we wanted?": the average while it held, beside the same number
  of days before. Things may have changed for other reasons.
- ``effect`` answers "was it the law?": it replays the run with and without the law, several times
  each with tiny changes. If the two groups overlap, nobody can tell, and it says so.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from questless import steering
from questless.aims import Aim, aim_dict, average, figure, in_words, named, reached
from questless.config import ConfigError
from questless.sim.shocks import Shock

if TYPE_CHECKING:
    from questless.sim.world import World


def laws(world: World) -> list[dict[str, Any]]:
    """Every rule change with an aim, oldest first, and how it has done so far."""
    return [_report(world, c) for c in world.rule_changes if _aim(world, c) is not None]


def _aim(world: World, change: steering.RuleChange) -> Aim | None:
    p = steering._proposal(world, change.proposal)
    return p.aim if isinstance(p, steering.RuleProposal) else None


def _ended(world: World, change: steering.RuleChange) -> tuple[str, int | None]:
    """``in_force``, ``replaced`` by a later vote or ``ended`` when its days were up, and the first
    day it no longer held."""
    assert change.until is not None
    later = [c for c in world.rule_changes if c.rule == change.rule]
    after = later[later.index(change) + 1 :]
    if after and after[0].tick <= change.until:
        return "replaced", after[0].tick
    return ("ended", change.until) if world.tick > change.until else ("in_force", None)


def _report(world: World, change: steering.RuleChange) -> dict[str, Any]:
    p = steering._proposal(world, change.proposal)
    aim = _aim(world, change)
    assert aim is not None and change.until is not None
    status, end = _ended(world, change)
    held = min(world.tick, change.until if end is None else end)
    before = average(world, aim, change.tick - (change.until - change.tick), change.tick)
    during = average(world, aim, change.tick, held)
    # As things stood while it held, so the report on a finished law never changes.
    so_far = world.rule_changes[: world.rule_changes.index(change)]
    lasting = [c.after for c in so_far if c.rule == change.rule and c.until is None]
    back = lasting[-1] if lasting else steering.rule_now(world.original, change.rule)
    became = None
    if status == "ended":
        became = back
    elif status == "replaced":
        rest = world.rule_changes[len(so_far) + 1 :]
        became = next(c.after for c in rest if c.rule == change.rule)
    met = None if during is None else reached(aim, during)
    return {
        "proposal": p.id,
        "rule": change.rule,
        "value": change.after,
        "goes_back_to": back,
        "became": became,  # what the rule was once it ended
        "text": steering.rule_text(world, change),
        "by": p.by,
        "why": p.why,
        "aim": aim_dict(aim),
        "started": change.tick,
        "until": change.until,  # it goes back when this day runs
        "status": status,
        "ended": end,
        "before": before,
        "during": during,
        "reached": met,
        "result": _result(world, aim, before, during, met, status),
    }


def _result(
    world: World,
    aim: Aim,
    before: float | None,
    during: float | None,
    met: bool | None,
    status: str,
) -> str:
    text = f"Aim: {in_words(world, aim)}."
    if during is None or met is None:
        return f"{text} It {'never ran for a day' if status != 'in_force' else 'starts today'}."
    if before is not None:
        text += f" The average was {figure(aim, before)} before and"
    else:
        text += " The average was"
    if status == "in_force":
        return f"{text} {figure(aim, during)} so far."
    return f"{text} {figure(aim, during)} while it held. {'Reached' if met else 'Not reached'}."


@dataclass(frozen=True)
class LawEffect:
    """The law's measure in runs with it and in runs without it, each averaged over the days it
    held. The first run with it is the real one."""

    proposal: str
    aim: Aim
    name: str  # the measure, in the world's words
    days: int
    with_it: tuple[float, ...]
    without_it: tuple[float, ...]
    # False if in any of the replays something a player did couldn't be repeated, because of the
    # missing law or the tiny changes.
    conclusive: bool

    @property
    def verdict(self) -> str:
        """``helped`` or ``hurt`` if every run with the law beat, or fell short of, every run
        without it. ``no difference`` if all came out the same, and otherwise ``can't tell``."""
        if len({*self.with_it, *self.without_it}) == 1:
            return "no difference"
        lower = max(self.with_it) < min(self.without_it)
        higher = min(self.with_it) > max(self.without_it)
        if not (lower or higher):
            return "can't tell"
        return "helped" if lower == self.aim.at_most else "hurt"

    def render(self) -> str:
        def span(values: tuple[float, ...]) -> str:
            low, high = figure(self.aim, min(values)), figure(self.aim, max(values))
            return low if low == high else f"{low} to {high}"

        name = self.name
        text = (
            f"{name[:1].upper()}{name[1:]}, on average over {self.days} days: "
            f"{span(self.with_it)} with the law, {span(self.without_it)} without it. "
        )
        text += {
            "helped": "Every run did better with the law.",
            "hurt": "Every run did worse with the law.",
            "no difference": "The law made no difference to this figure.",
            "can't tell": "The runs overlap, so nobody can tell whether the law did anything.",
        }[self.verdict]
        if not self.conclusive:
            text += " Some replays couldn't repeat everything players did, so this is a guess."
        return text


def effect(world: World, proposal: str) -> LawEffect:
    """Replay the run with and without one law, up to the day it ended or today."""
    from questless.attribution import nudges
    from questless.audit import _replay_lenient

    law = next((c for c in world.rule_changes if c.proposal == proposal), None)
    aim = None if law is None else _aim(world, law)
    if law is None or aim is None or law.until is None:
        raise ConfigError(f"{proposal!r} isn't a law with an aim that came into force")
    _, end = _ended(world, law)
    until = min(world.tick, law.until if end is None else end)
    if until <= law.tick:
        raise ConfigError(f"{proposal} hasn't run for a day yet")

    def run(ignored: frozenset[str], nudge: Shock | None) -> tuple[float, bool]:
        def prepare(twin: World) -> None:
            twin.ignored_laws = ignored
            if nudge is not None:
                twin.modifiers.add(nudge)

        twin, dropped, rejected = _replay_lenient(
            world, world.original, world.actions, until, prepare
        )
        value = average(twin, aim, law.tick, until)
        assert value is not None
        return value, not dropped and not rejected

    small = nudges(world.original)  # the first is None: no change at all
    real = average(world, aim, law.tick, until)
    assert real is not None
    with_law = [run(frozenset(), n) for n in small[1:]]
    without = [run(frozenset({proposal}), n) for n in small]
    return LawEffect(
        proposal,
        aim,
        named(world, aim),
        until - law.tick,
        (real, *(value for value, _ in with_law)),
        tuple(value for value, _ in without),
        conclusive=all(repeated for _, repeated in [*with_law, *without]),
    )

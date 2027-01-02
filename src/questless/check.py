# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""Does this world hold up? A plain-words check for people making worlds and pieces.

    questless check my_world.toml
    questless check community/crises/raiders.toml      # a piece, in the world its credit names

It runs the file on several seeds with every invariant checked daily, replays one run, and looks
for the ways new worlds usually fail quietly: people going without the staple, prices stuck at
their limit, goods nobody makes, a crisis nobody notices. *Broken* means the engine's guarantees
don't hold or the file won't load. *Worth a look* is advice: a famine may be the point of a world.
"""

from __future__ import annotations

import dataclasses
import statistics as st
from collections import Counter
from pathlib import Path

from questless.config import (
    ConfigError,
    ScenarioConfig,
    load_scenario,
    merge_raw,
    one_line,
    parse_scenario,
    refuse_realm,
)
from questless.config import read_toml as _read
from questless.pieces import take_credit
from questless.sim.world import World, build_world

# Shares of the runs' days or people above which a sign is worth mentioning. Judged by eye on the
# shipped worlds: the calm ones stay below all of them on seeds 1-10.
HUNGRY = 0.10
STUCK = 0.5
MOST_SEEDS = 0.5
LAST_DAYS = 30


@dataclasses.dataclass
class Report:
    name: str
    setting: str  # what was run, in words
    broken: list[str] = dataclasses.field(default_factory=list)
    look: list[str] = dataclasses.field(default_factory=list)
    facts: list[str] = dataclasses.field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.broken

    def render(self) -> str:
        verdict = (
            "BROKEN" if self.broken else "Works, with things worth a look" if self.look else "Works"
        )
        lines = [f"{self.name}: {verdict}", self.setting]
        for title, items in (
            ("Broken", self.broken),
            ("Worth a look", self.look),
            ("What happened", self.facts),
        ):
            if items:
                lines += ["", f"{title}:", *(f"  - {item}" for item in items)]
        return "\n".join(one_line(line) for line in lines)


def is_piece(path: str | Path) -> bool:
    data = _read(Path(path))
    refuse_realm(data, Path(path))
    return "scenario" not in data


def load_piece(path: str | Path) -> tuple[ScenarioConfig, ScenarioConfig]:
    """The world a piece says it fits (``[credit] fits``), without the piece and with it."""
    path = Path(path).resolve()
    credit = _read(path).get("credit")
    fits = credit.get("fits") if isinstance(credit, dict) else None
    if not isinstance(fits, str):
        raise ConfigError(
            f"{path}: this file has no [scenario], so it is a piece. Say which world to try it "
            'in: [credit] fits = "../../scenarios/baseline.toml"'
        )
    if not _read(path).keys() - {"credit"}:
        raise ConfigError(f"{path}: this piece only has a [credit], so it adds nothing to a world")
    host = load_scenario(path.parent / fits)
    data = {"scenario": {"extends": fits, "uses": [path.name]}}
    return host, parse_scenario(merge_raw(data, path), source=str(path))


def check(path: str | Path, seeds: int = 5, days: int | None = None) -> Report:
    """Run the world or piece at ``path``. Raises ``ConfigError`` when it doesn't load."""
    host = None
    if is_piece(path):
        host, cfg = load_piece(path)
        title = take_credit(_read(Path(path)), str(path))[0]["name"]
        setting = f"Tried in {cfg.name}"
    else:
        cfg = load_scenario(path)
        title, setting = cfg.name, "Run"
    length = cfg.days if days is None else days
    report = Report(title, f"{setting} for {length} days on {_n(seeds, 'seed')}.")
    worlds = _run(cfg, seeds, length, report)
    if report.broken:
        return report

    twin = build_world(worlds[0].config)
    twin.step(length)
    if twin.state_hash() != worlds[0].state_hash():
        report.broken.append("the same seed gave two different worlds, so runs can't be replayed")

    without = None if host is None else _run(host, seeds, length, Report("", ""))
    _hunger(cfg, worlds, without, report)
    _prices(cfg, worlds, report)
    _unused(cfg, worlds, report)
    _shocks(cfg, length, report)
    _pressures(cfg, host, worlds, report)
    _votes(cfg, report)
    _quests(cfg, worlds, length, report)
    _institutions(cfg, worlds, report)
    return report


def _run(cfg: ScenarioConfig, seeds: int, days: int, report: Report) -> list[World]:
    worlds = []
    for seed in range(1, seeds + 1):
        world = build_world(dataclasses.replace(cfg, seed=seed))
        world.check_every_tick = True
        try:
            world.step(days)
        except AssertionError as exc:  # invariants raise AssertionError with the evidence
            report.broken.append(f"seed {seed}, day {world.tick}: {exc}")
        worlds.append(world)
    return worlds


def _hungry(worlds: list[World]) -> float:
    return st.mean(s.hungry_npcs / w.config.population for w in worlds for s in w.stats)


def _hunger(
    cfg: ScenarioConfig, worlds: list[World], without: list[World] | None, report: Report
) -> None:
    staple, share = cfg.needs.staple, _hungry(worlds)
    line = f"{share:.0%} of people went without {_words(staple)} on an average day"
    if without is not None:
        line += f" ({_hungry(without):.0%} without this piece)"
    (report.look if share > HUNGRY else report.facts).append(line)


def _prices(cfg: ScenarioConfig, worlds: list[World], report: Report) -> None:
    for good, g in cfg.goods.items():
        ends = {"highest": g.base_price * g.price_ceiling, "lowest": g.base_price * g.price_floor}
        for end, limit in ends.items():
            stuck = 0
            for w in worlds:
                recent = [s.prices[good] for s in w.stats[-LAST_DAYS:]]
                at = sum(abs(p - limit) <= 0.02 * limit for p in recent)
                stuck += at > STUCK * len(recent)
            if stuck > MOST_SEEDS * len(worlds):
                cause = "too little of it is made" if end == "highest" else "too much of it is made"
                report.look.append(
                    f"the price of {_words(good)} ends stuck at its {end} on {stuck} of "
                    f"{_n(len(worlds), 'seed')}, which usually means {cause}"
                )


def _unused(cfg: ScenarioConfig, worlds: list[World], report: Report) -> None:
    made: Counter[str] = Counter()
    used: Counter[str] = Counter()
    for w in worlds:
        for s in w.stats:
            made.update(s.produced)
            used.update(s.consumed)
    for good in cfg.goods:
        if not made[good]:
            report.look.append(f"nobody ever makes {_words(good)}")
        elif not used[good]:
            report.look.append(f"nobody ever uses {_words(good)}")


def _shocks(cfg: ScenarioConfig, days: int, report: Report) -> None:
    for s in cfg.shocks:
        if s.start >= days:
            report.look.append(
                f"{s.name} starts on day {s.start}, but the run ends on day {days}, so it never "
                "happens"
            )


def _pressures(
    cfg: ScenarioConfig, host: ScenarioConfig | None, worlds: list[World], report: Report
) -> None:
    """The check has no storyteller and nobody to vote, so it must not vouch for what only they
    can start. Chance needs nobody, so what it started has been tried."""
    if cfg.story is None:
        return
    known = host.story.pressures if host is not None and host.story is not None else {}
    tried = {used.pressure for w in worlds for used in w.pressures}
    if tried:
        started = sum(len(w.pressures) for w in worlds)
        names = ", ".join(cfg.story.pressures[key].name for key in sorted(tried))
        report.facts.append(f"chance started {_n(started, 'pressure')} in all: {names}")
    left = [
        p.name for key, p in cfg.story.pressures.items() if key not in known and key not in tried
    ]
    if left:
        why = "chance didn't start them" if tried else "only a storyteller starts them"
        if cfg.steering is not None and not tried:
            why = "nobody was there to start them"
        line = f"not tried, because {why}: {', '.join(left)}"
        (report.facts if host is None else report.look).append(line)


def _votes(cfg: ScenarioConfig, report: Report) -> None:
    if cfg.steering and cfg.steering.vote and (rules := cfg.steering.vote.rules):
        report.facts.append(
            f"not tried, because nobody was there to vote: changing {', '.join(rules)}"
        )


def _quests(cfg: ScenarioConfig, worlds: list[World], days: int, report: Report) -> None:
    counts = [len(w.contracts.contracts) for w in worlds]
    low, high = min(counts), max(counts)
    line = f"{low} quests a run" if low == high else f"{low} to {high} quests a run"
    goods = Counter(str(c.good) for w in worlds for c in w.contracts.contracts.values())
    if goods:
        line += ", mostly for " + " and ".join(_words(g) for g, _ in goods.most_common(2))
    happened = [s for s in cfg.shocks if s.start < days]
    if not happened:
        report.facts.append(line + (" (a calm world posts few)" if not high else ""))
    elif sum(c > 0 for c in counts) <= MOST_SEEDS * len(counts):
        names = ", ".join(s.name for s in happened)
        report.look.append(
            f"most runs post no quest at all, although something goes wrong: {names}"
        )
    else:
        report.facts.append(line)


def _institutions(cfg: ScenarioConfig, worlds: list[World], report: Report) -> None:
    names = Counter(c.name for c in cfg.institutions.values())
    for inst_id, charter in cfg.institutions.items():
        name = charter.name if names[charter.name] == 1 else f"{charter.name} ({inst_id})"
        failed = sum(not w.institutions[inst_id].is_open for w in worlds)
        line = f"{name} failed on {failed} of {_n(len(worlds), 'seed')}"
        if failed > MOST_SEEDS * len(worlds) and not cfg.shocks:
            report.look.append(f"{line}, although nothing went wrong around it")
        else:
            report.facts.append(line)


def _words(name: object) -> str:
    return str(name).replace("_", " ")


def _n(count: int, thing: str) -> str:
    return f"{count} {thing}{'' if count == 1 else 's'}"

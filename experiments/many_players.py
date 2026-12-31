# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""Experiment: what happens to one town when several people play in it?

    uv run python experiments/many_players.py               # 10 seeds, 120 days

It began as a paper prototype for docs/SHARED_WORLDS.md and now runs on the engine's own
``[players]``. Rules the engine doesn't have are patched in for comparison. Who goes first changes
every day, except that blockers are always quickest.

Three questions:

- ``crowd``: how many honest players can one town of 100 keep busy, and does a bigger town keep
  more of them busy? Half look for goods in town first, half import them.
- ``hoard``: today a player may buy a quarter of a day's sellable stock. If that stays a limit for
  each person, what can a group of friends do to a hungry town? Compared with one limit they share.
- ``block``: eight honest players, and up to four who take every job and never deliver. Compared
  with a limit of three jobs at once, and with a limit people earn: one job at first, one more for
  each delivery up to three, one fewer for each job that runs out in their hands. At none, they
  wait 30 days for another chance. The engine's rules add turns: on a job's first day, people who
  took one in the last 20 days have to let others go first. Patient blockers deliver until they've
  earned all three places, and only then stop.

Outputs in experiments/results/: many_players.csv (one row per run), many_players.md.
"""

from __future__ import annotations

import argparse
import csv
import statistics as st
import sys
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from questless import player  # noqa: E402
from questless.api import Seat, Simulation  # noqa: E402
from questless.bots import ScriptedPlayer  # noqa: E402
from questless.config import PlayersConfig, ScenarioConfig, load_scenario  # noqa: E402
from questless.sim import players  # noqa: E402

RESULTS = ROOT / "experiments" / "results"
SCENARIOS = ("iron_shortage", "drought", "mine_disaster")
CROWDS = (0, 1, 2, 4, 8, 16)
SIZES = (1, 2, 4)  # times 100 people
HOARDERS = (0, 1, 4, 8)
EACH, SHARED = "each", "shared"
JOB_LIMIT = 3
WAIT_DAYS = 30  # for another chance, once every job somebody took has run out
OPEN, LIMITED, EARNED = "No limit", "Three at once", "Earned"
ENGINE = "Earned, and taking turns"
JOB_RULES = (OPEN, LIMITED, EARNED, ENGINE)
BLOCKERS = (0, 1, 2, 4)


def allowance_each(world, asset, asks) -> int:
    """``player._buy_allowance`` as it was for one player: nobody else's purchases count."""
    on_offer = sum(units for _, units in asks)
    bought = sum(
        e.qty
        for e in world.ledger.journal
        if e.tick == world.tick
        and e.asset is asset
        and e.dst == world.actor
        and e.reason == "sale to player"
    )
    cap = max(int(world.config.max_buy_share * (on_offer + bought)), 1)
    return max(cap - bought, 0)


class Hoarder:
    """Buys as much of the staple as it is allowed to every day, and keeps it."""

    def __init__(self, seat: Seat) -> None:
        self.seat = seat

    def act(self) -> None:
        staple = str(self.seat.config.needs.staple)
        ScriptedPlayer._try(self.seat.buy, staple, 10**6)


class Blocker:
    """Takes every job it is allowed to and never delivers one."""

    def __init__(self, seat: Seat) -> None:
        self.seat = seat

    def act(self) -> None:
        for c in sorted(self.seat.contracts("open"), key=lambda c: -c.reward):
            ScriptedPlayer._try(self.seat.accept, c.id)


class PatientBlocker(Blocker):
    """Delivers honestly until it may hold all the jobs anyone can, and blocks from then on."""

    def __init__(self, seat: Seat) -> None:
        super().__init__(seat)
        self.honest = ScriptedPlayer(seat, "importer")
        self.waiting = True

    def act(self) -> None:
        most = self.seat.player()["may_hold"]
        self.waiting = self.waiting and most is not None and most < JOB_LIMIT
        if self.waiting:
            self.honest.act()
        else:
            super().act()


def grown(cfg: ScenarioConfig, size: int) -> ScenarioConfig:
    """The same town with ``size`` times the people and public money."""
    return replace(
        cfg,
        professions={k: replace(p, count=p.count * size) for k, p in cfg.professions.items()},
        guilds={k: replace(g, treasury=g.treasury * size) for k, g in cfg.guilds.items()},
        town=replace(cfg.town, treasury=cfg.town.treasury * size),
        outside={k: v * size for k, v in cfg.outside.items()},
    )


def turn_of(turn: int, day: int, n: int, blockers: int) -> int:
    """Whose turn it is: the blockers' first, then the others', starting one later each day."""
    if turn < blockers:
        return n + turn
    return (turn - blockers + day) % n


def play(
    case: str,
    scenario: str,
    seed: int,
    n: int,
    rule: str,
    days: int = 120,
    size: int = 1,
    blockers: int = 0,
    patient: bool = False,
) -> dict:
    """One world with ``n`` honest players or hoarders, and any blockers besides."""
    cfg = load_scenario(ROOT / "scenarios" / f"{scenario}.toml")
    if size > 1:
        cfg = grown(cfg, size)
    ids = [f"p{i:02d}" for i in range(n + blockers)]
    rules = PlayersConfig(
        places=max(len(ids), 1), buy_share_each=cfg.max_buy_share, max_jobs=JOB_LIMIT
    )
    if rule in (OPEN, LIMITED, EARNED):
        rules = replace(rules, turn_days=0)
    sim = Simulation.from_scenario(replace(cfg, seed=seed, players=rules))
    seats = [sim.join(i) for i in ids]
    bots: list[Any] = [
        Hoarder(s) if case == "hoard" else ScriptedPlayer(s, ("importer", "local")[i % 2])
        for i, s in enumerate(seats[:n])
    ]
    bots += [(PatientBlocker if patient else Blocker)(s) for s in seats[n:]]

    usual = player._buy_allowance, players.job_limit
    if case == "hoard" and rule == EACH:
        player._buy_allowance = allowance_each
    if rule in (OPEN, LIMITED):
        players.job_limit = lambda world, holder: 10**6 if rule == OPEN else JOB_LIMIT
    try:
        for day in range(days):
            for turn in range(len(bots)):
                i = turn_of(turn, day, n, blockers)
                bots[i].act()
            sim.step()
    finally:
        player._buy_allowance, players.job_limit = usual

    sim.world.check_invariants()
    done = Counter(c.accepted_by for c in sim.contracts("fulfilled"))
    delivered = [done[players.account(i)] for i in ids[:n]]
    income = [s.player()["coin"] - cfg.player_wallet for s in seats[:n]]
    staple = cfg.needs.staple
    return {
        "case": case,
        "scenario": scenario,
        "seed": seed,
        "people": len(sim.world.npcs),
        "players": n,
        "blockers": blockers,
        "patient": patient,
        "rule": rule,
        "posted": len(sim.contracts()),
        "delivered": sum(delivered),
        "with_work": sum(d > 0 for d in delivered),
        "median_income": st.median(income) if income else 0,
        "hungry_days": sum(s.hungry_npcs for s in sim.world.stats),
        "top_food_price": round(max(s.prices[staple] for s in sim.world.stats), 1),
    }


def _play(job: tuple) -> dict:
    return play(*job)


def jobs(seeds: int, days: int) -> list[tuple]:
    out: list[tuple] = []
    for scenario in SCENARIOS:
        for seed in range(1, seeds + 1):
            out += [("size", scenario, seed, 8, EACH, days, size) for size in SIZES[::-1]]
            out += [("crowd", scenario, seed, n, EACH, days) for n in CROWDS]
            out += [
                ("hoard", scenario, seed, n, rule, days)
                for n in HOARDERS
                for rule in (EACH, SHARED)
            ]
            out += [
                ("block", scenario, seed, 8, rule, days, 1, blockers)
                for blockers in BLOCKERS
                for rule in JOB_RULES
            ]
            out += [
                ("block", scenario, seed, 8, rule, days, 1, 4, True)
                for rule in (LIMITED, EARNED, ENGINE)
            ]
    return out


def summarise(rows: list[dict], days: int) -> str:
    def cell(found: list[dict], key: str) -> str:
        values = [r[key] for r in found]
        return f"{st.median(values):g} ({min(values):g} to {max(values):g})"

    seeds = len({r["seed"] for r in rows})
    lines = [
        "# Many players in one town",
        "",
        f"Median (range) over {seeds} seeds, {days} days. Towns have 100 people unless a table",
        "says otherwise. Generated by `experiments/many_players.py`. A town can tip either way",
        "after a small change, so read large differences only.",
    ]
    for scenario in SCENARIOS:
        mine = [r for r in rows if r["scenario"] == scenario]
        lines += ["", f"## {scenario.replace('_', ' ').capitalize()}"]
        lines += [
            "",
            "**Honest players**",
            "",
            "| Players | Jobs posted | Delivered | Players with any work | Median gain in coin "
            "| Hungry days |",
            "|---|---|---|---|---|---|",
        ]
        for n in CROWDS:
            found = [r for r in mine if r["case"] == "crowd" and r["players"] == n]
            keys = ("posted", "delivered", "with_work", "median_income", "hungry_days")
            lines.append(f"| {n} | " + " | ".join(cell(found, k) for k in keys) + " |")
        lines += [
            "",
            "**Eight honest players in a bigger town**",
            "",
            "| People | Jobs posted | Delivered | Players with any work | Median gain in coin |",
            "|---|---|---|---|---|",
        ]
        for size in SIZES:
            found = [r for r in mine if r["case"] == "size" and r["people"] == 100 * size]
            keys = ("posted", "delivered", "with_work", "median_income")
            lines.append(f"| {100 * size} | " + " | ".join(cell(found, k) for k in keys) + " |")
        lines += [
            "",
            "**Friends who buy up the food**",
            "",
            "| Hoarders | Hungry days, a limit each | Hungry days, one shared limit "
            "| Top food price, a limit each | Top food price, one shared limit |",
            "|---|---|---|---|---|",
        ]
        for n in HOARDERS:
            by_rule = {
                rule: [
                    r for r in mine if (r["case"], r["players"], r["rule"]) == ("hoard", n, rule)
                ]
                for rule in (EACH, SHARED)
            }
            lines.append(
                f"| {n} | "
                + " | ".join(
                    cell(by_rule[rule], k)
                    for k in ("hungry_days", "top_food_price")
                    for rule in (EACH, SHARED)
                )
                + " |"
            )
        lines += [
            "",
            "**Jobs delivered by eight honest players, beside others who block jobs**",
            "",
            "| Blockers | " + " | ".join(JOB_RULES) + " |",
            "|---" * (len(JOB_RULES) + 1) + "|",
        ]
        for blockers, patient in [*((b, False) for b in BLOCKERS), (4, True)]:
            cells = [
                cell(
                    [
                        r
                        for r in mine
                        if (r["case"], r["blockers"], bool(r["patient"]), r["rule"])
                        == ("block", blockers, patient, rule)
                    ],
                    "delivered",
                )
                if not (patient and rule == OPEN)
                else "not run"
                for rule in JOB_RULES
            ]
            who = f"{blockers} patient" if patient else str(blockers)
            lines.append(f"| {who} | " + " | ".join(cells) + " |")
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--seeds", type=int, default=10)
    parser.add_argument("--days", type=int, default=120)
    args = parser.parse_args()
    with ProcessPoolExecutor() as pool:
        rows = list(pool.map(_play, jobs(args.seeds, args.days), chunksize=1))
    RESULTS.mkdir(exist_ok=True)
    with (RESULTS / "many_players.csv").open("w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    report = summarise(rows, args.days)
    (RESULTS / "many_players.md").write_text(report)
    print(report)


if __name__ == "__main__":
    main()

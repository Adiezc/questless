# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""Experiment: what can somebody with several accounts do once players may give each other things?

    uv run python experiments/giving.py               # 10 seeds, 120 days

Four honest players share a town with one more person, who has one, two or four accounts and works
with the first. Every day the others hand the first one all they are allowed to. They either

- ``quit``: join, hand over everything on the first day, and stop,
- ``work``: do jobs like anybody else, or
- ``trade``: do no jobs, buy what is below its usual price and sell what is above it.

Three rules are compared: no giving, giving anything, and the engine's rule (only what's been gained
since joining, with the starting coin kept as coin). These are three simple scripts, so what they
gain isn't the most that somebody could.

Outputs in experiments/results/: giving.csv (one row per run), giving.md.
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

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from questless.api import Seat, Simulation  # noqa: E402
from questless.bots import ScriptedPlayer  # noqa: E402
from questless.config import PlayersConfig, load_scenario  # noqa: E402
from questless.sim import players  # noqa: E402

RESULTS = ROOT / "experiments" / "results"
SCENARIOS = ("iron_shortage", "drought", "mine_disaster")
NONE, ANYTHING, GAINED = "No giving", "Anything", "What you've gained"
RULES = (NONE, ANYTHING, GAINED)
HONEST = 4
ACCOUNTS = (1, 2, 4)
QUIT, WORK, TRADE = STYLES = ("quit", "work", "trade")


def hand_over(seat: Seat, to: str) -> None:
    """Give away as much coin as the rules allow, then as many goods."""
    me = seat.player()
    ScriptedPlayer._try(seat.give, to, "coin", min(me["coin"], me["may_give"]))
    for good, qty in seat.player()["goods"].items():
        while qty and not ScriptedPlayer._try(seat.give, to, good, qty):
            qty //= 2


def trade(seat: Seat) -> None:
    """Sell everything that's at its usual price or above, and buy what is below it."""
    world = seat.world
    for good, config in world.config.goods.items():
        cheap = world.unit_price(good) < config.base_price
        ScriptedPlayer._try(seat.buy if cheap else seat.sell, str(good), 10**6)


def play(scenario: str, seed: int, accounts: int, rule: str, style: str, days: int = 120) -> dict:
    cfg = load_scenario(ROOT / "scenarios" / f"{scenario}.toml")
    ids = [f"p{i}" for i in range(HONEST)] + [f"x{i}" for i in range(accounts)]
    rules = PlayersConfig(places=len(ids), buy_share_each=cfg.max_buy_share, may_give=rule != NONE)
    sim = Simulation.from_scenario(replace(cfg, seed=seed, players=rules))
    seats = [sim.join(i) for i in ids]
    bots = [ScriptedPlayer(s, ("importer", "local")[i % 2]) for i, s in enumerate(seats)]
    main, extra = seats[HONEST], seats[HONEST + 1 :]
    if style != WORK:
        bots = bots[: HONEST + 1]

    usual = players.spare
    if rule == ANYTHING:
        players.spare = lambda *args: usual(*args) + cfg.player_wallet
    try:
        for day in range(days):
            for turn in range(len(bots)):
                bots[(turn + day) % len(bots)].act()
            for seat in extra:
                if style == TRADE:
                    trade(seat)
                if rule != NONE and (day == 0 or style != QUIT):
                    hand_over(seat, main.player()["id"])
            sim.step()
    finally:
        players.spare = usual

    sim.world.check_invariants()
    done = Counter(c.accepted_by for c in sim.contracts("fulfilled"))
    first = main.player()["coin"]
    return {
        "scenario": scenario,
        "seed": seed,
        "accounts": accounts,
        "rule": rule,
        "others": style,
        "first_account": first,
        "all_accounts": first + sum(s.player()["coin"] for s in extra),
        "honest_delivered": sum(done[players.account(i)] for i in ids[:HONEST]),
        "their_delivered": sum(done[players.account(i)] for i in ids[HONEST:]),
        "hungry_days": sum(s.hungry_npcs for s in sim.world.stats),
    }


def _play(job: tuple) -> dict:
    return play(*job)


def jobs(seeds: int, days: int) -> list[tuple]:
    return [
        (scenario, seed, accounts, rule, style, days)
        for scenario in SCENARIOS
        for seed in range(1, seeds + 1)
        for style in STYLES
        for accounts in ACCOUNTS
        for rule in RULES
        if accounts > 1 or (rule == NONE and style == WORK)
    ]


def summarise(rows: list[dict], days: int) -> str:
    def cell(found: list[dict], key: str) -> str:
        values = [r[key] for r in found]
        return f"{st.median(values):g} ({min(values):g} to {max(values):g})"

    lines = [
        "# Giving, and people with several accounts",
        "",
        f"Median (range) over {len({r['seed'] for r in rows})} seeds, {days} days, towns of 100 "
        "people.",
        f"{HONEST} honest players, and one person with one, two or four accounts. Generated by",
        "`experiments/giving.py`. A town can tip either way after a small change, so read large",
        "differences only.",
    ]
    for scenario in SCENARIOS:
        lines += [
            "",
            f"## {scenario.replace('_', ' ').capitalize()}",
            "",
            "| Accounts | Rule | Coin in the first account | Coin in all of them "
            "| Jobs they delivered | Jobs the honest four delivered | Hungry days |",
            "|---|---|---|---|---|---|---|",
        ]
        for accounts in ACCOUNTS:
            for style in STYLES:
                for rule in RULES:
                    found = [
                        r
                        for r in rows
                        if (r["scenario"], r["accounts"], r["rule"], r["others"])
                        == (scenario, accounts, rule, style)
                    ]
                    if not found:
                        continue
                    who = f"{accounts}, the others {style}" if accounts > 1 else "1"
                    keys = ("first_account", "all_accounts", "their_delivered")
                    keys += ("honest_delivered", "hungry_days")
                    cells = " | ".join(cell(found, k) for k in keys)
                    lines.append(f"| {who} | {rule if accounts > 1 else 'any'} | {cells} |")
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--seeds", type=int, default=10)
    parser.add_argument("--days", type=int, default=120)
    args = parser.parse_args()
    with ProcessPoolExecutor() as pool:
        rows = list(pool.map(_play, jobs(args.seeds, args.days), chunksize=1))
    RESULTS.mkdir(exist_ok=True)
    with (RESULTS / "giving.csv").open("w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    report = summarise(rows, args.days)
    (RESULTS / "giving.md").write_text(report)
    print(report)


if __name__ == "__main__":
    main()

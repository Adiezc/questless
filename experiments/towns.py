# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""Do towns do better when they trade, and does it last?

    uv run python experiments/towns.py            # writes experiments/results/towns.md

Runs both calm built-in realms three ways: their towns cut off from each other, joined by
roads, and joined by roads with a common fund. Every arm has the same people and seeds.
"""

from __future__ import annotations

import argparse
import dataclasses
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from statistics import median

from questless.bundled import realms
from questless.realm import FundConfig, Realm, RealmConfig, load_realm
from questless.sim.ledger import Asset

OUT = Path(__file__).parent / "results" / "towns.md"
REALMS = ("three_valleys", "two_stations")  # the calm ones
ARMS = ("cut off", "roads", "roads and fund")
TAIL = 120  # the last days, to see where things settle


def arm(config: RealmConfig, name: str) -> RealmConfig:
    if name == "cut off":
        return dataclasses.replace(config, routes=(), shocks=(), fund=None)
    return dataclasses.replace(config, fund=FundConfig() if name == "roads and fund" else None)


def run(job: tuple[str, str, int, int]) -> dict:
    realm_name, arm_name, seed, days = job
    realm = Realm.from_file(arm(load_realm(realms()[realm_name]), arm_name), seed=seed)
    realm.step(days)
    towns = {}
    for town_id, town in realm.towns.items():
        world = town.world
        coin = world.ledger.total(Asset.COIN)
        towns[town_id] = {
            "early": sum(s.hungry_npcs for s in world.stats[:TAIL]),
            "late": sum(s.hungry_npcs for s in world.stats[-TAIL:]),
            "coin": coin / (coin - _gained(town)),
            "unpaid": sum(s.wages_unpaid for s in world.stats),
            "quests": len(town.contracts()),
        }
    return {"job": job, "towns": towns}


def _gained(town) -> int:
    crossed = town.world.ledger.crossings()
    return crossed["arrived"].get(Asset.COIN, 0) - crossed["left"].get(Asset.COIN, 0)


def table(results: list[dict], realm_name: str) -> list[str]:
    lines = [
        "| Town | Roads | Hungry days, first 120 | Hungry days, last 120 | Coin left | "
        "Lowest coin left | Wages unpaid | Quests |",
        "|---|---|---|---|---|---|---|---|",
    ]
    mine = [r for r in results if r["job"][0] == realm_name]
    for town_id in mine[0]["towns"]:
        for name in ARMS:
            rows = [r["towns"][town_id] for r in mine if r["job"][1] == name]
            mid = {k: median(r[k] for r in rows) for k in rows[0]}
            low = min(r["coin"] for r in rows)
            lines.append(
                f"| {town_id} | {name} | {mid['early']:g} | {mid['late']:g} | {mid['coin']:.0%} | "
                f"{low:.0%} | {mid['unpaid']:g} | {mid['quests']:g} |"
            )
    return lines


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seeds", type=int, default=10)
    parser.add_argument("--days", type=int, default=730)
    parser.add_argument("--jobs", type=int, default=None, help="processes (default: every core)")
    args = parser.parse_args()
    jobs = [
        (realm, name, seed, args.days)
        for realm in REALMS
        for name in ARMS
        for seed in range(1, args.seeds + 1)
    ]
    with ProcessPoolExecutor(args.jobs) as pool:
        results = list(pool.map(run, jobs))
    lines = [
        "# Towns cut off, trading, and sharing taxes",
        "",
        f"`uv run python experiments/towns.py --seeds {args.seeds} --days {args.days}`. Medians "
        f"over {args.seeds} seeds. A hungry day is one person going without for over two days. "
        "Coin left is the coin in the town at the end, as a share of what it began with.",
    ]
    for realm in REALMS:
        lines += ["", f"## {load_realm(realms()[realm]).name}", "", *table(results, realm)]
    OUT.write_text("\n".join(lines) + "\n")
    print("\n".join(lines))


if __name__ == "__main__":
    main()

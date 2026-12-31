# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""What does knowing the other side's books buy a go-between? One scripted player takes every truce
job in ``uneasy_truce.toml`` for 200 days and works out what toll to name in one of three ways, from
public records only. Compared, seed by seed, with nobody brokering anything.

    uv run python experiments/truces.py --seeds 20
"""

from __future__ import annotations

import argparse
import dataclasses
from concurrent.futures import ProcessPoolExecutor
from statistics import fmean, stdev

from questless import Simulation
from questless.config import load_scenario
from questless.contracts.model import ContractKind, Status

DAYS = 200
VERSIONS = {  # the first toll to name, as a share of what the crew made a day last week
    "nobody brokers": None,
    "guesses, from 200 down": 0.0,
    "reads the books, drives it hard": 0.62,
    "reads the books, goes halfway": 0.8,
}


def play_a_day(sim: Simulation, start: float, made: list[int]) -> None:
    for c in sim.contracts():
        if c.kind is not ContractKind.TRUCE or not c.live or "agreed" in c.progress:
            continue
        if c.status is Status.OPEN:
            sim.accept(c.id)
        offers = c.progress["offers"]
        low = max((o["toll"] for o in offers if not o["crew"]), default=0)
        high = min((o["toll"] for o in offers if not o["owners"]), default=None)
        if high is not None:
            toll = (low + high) // 2
        elif low:
            toll = round(low * 1.15)
        else:
            toll = round(start * fmean(made[-7:])) if start else 200
        sim.propose_toll(c.id, max(toll, 1))


def run(task: tuple[str, int]) -> dict[str, float]:
    version, seed = task
    cfg = dataclasses.replace(load_scenario("scenarios/uneasy_truce.toml"), seed=seed)
    sim, start, made = Simulation.from_scenario(cfg), VERSIONS[version], []
    for _ in range(DAYS):
        if start is not None:
            play_a_day(sim, start, made)
        sim.step()
        made.append(sim.institutions()["crew"]["books"]["income"])
    jobs = [c for c in sim.contracts() if c.kind is ContractKind.TRUCE]
    done = [c for c in jobs if "held" in c.outcome]
    stats = sim.world.stats
    return {
        "hungry days": sum(s.hungry_npcs for s in stats),
        "carried off": sum(sum(s.transport.robbed.values()) for s in stats),
        "paid to crew": sum(made),
        "truces": len(done),
        "cut short": sum(e["type"] == "institution.truce_broken" for e in sim.events()),
        "days of truce": sum(c.outcome["held"] for c in done),
        "talks failed": sum("talks" in c.outcome for c in jobs),
        "tolls named": sum(len(c.progress["offers"]) for c in jobs) / max(len(jobs), 1),
        "player earned": sum(c.outcome["paid"] for c in done),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seeds", type=int, default=20)
    args = parser.parse_args()
    tasks = [(v, seed) for v in VERSIONS for seed in range(1, args.seeds + 1)]
    with ProcessPoolExecutor() as pool:
        results = list(pool.map(run, tasks))
    for v in VERSIONS:
        rows = [r for (version, _), r in zip(tasks, results, strict=True) if version == v]
        print(v)
        for key in rows[0]:
            values = [r[key] for r in rows]
            print(f"  {key:<14} {fmean(values):>9.1f}  (se {stdev(values) / len(rows) ** 0.5:.1f})")


if __name__ == "__main__":
    main()

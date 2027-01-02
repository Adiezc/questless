# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""How sure is sure enough? One scripted player takes every investigation in
``hungry_thieves.toml`` for 150 days and either asks everything, asks until one suspect is left, or
names somebody after one lead. Compared, seed by seed, with nobody looking into anything.

    uv run python experiments/investigating.py --seeds 20
"""

from __future__ import annotations

import argparse
import dataclasses
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from statistics import fmean, stdev

from questless import Simulation
from questless.config import load_scenario
from questless.contracts.cases import LEADS
from questless.contracts.model import ContractKind

DAYS = 150
VERSIONS = {  # how many leads to follow at most, and whether to stop once one suspect is left
    "nobody investigates": (0, False),
    "follows all five leads": (5, False),
    "asks until one is left": (5, True),
    "names one after one lead": (1, True),
}


def best_lead(left: list[dict], asked: dict) -> str:
    """The one that leaves fewest suspects, on average over who might have done it."""

    def remain(lead: str) -> int:
        return sum(n * n for n in Counter(s[lead] for s in left).values())

    return min((lead for lead in LEADS if lead not in asked), key=remain)


def play_a_day(sim: Simulation, most: int, stop_early: bool) -> None:
    for c in sim.contracts():
        if c.kind is not ContractKind.INVESTIGATE or not c.live:
            continue
        if c.accepted_by is None:
            sim.accept(c.id)
        left, asked = sim.suspects(c.id), c.progress["leads"]
        if len(asked) == most or (stop_early and len(left) == 1):
            sim.accuse(c.id, left[0]["id"])  # the first of those left: they fit equally well
        else:
            sim.look_into(c.id, best_lead(left, asked))


def run(task: tuple[str, int]) -> dict[str, float]:
    version, seed = task
    cfg = dataclasses.replace(load_scenario("scenarios/hungry_thieves.toml"), seed=seed)
    sim = Simulation.from_scenario(cfg)
    most, stop_early = VERSIONS[version]
    for _ in range(DAYS):
        if most:
            play_a_day(sim, most, stop_early)
        sim.step()
    done = [c for c in sim.contracts() if c.kind is ContractKind.INVESTIGATE and not c.live]
    right = [c for c in done if "named" in c.outcome]
    return {
        "thefts": sum(len(s.stolen) for s in sim.world.stats),
        "hungry days": sum(s.hungry_npcs for s in sim.world.stats),
        "right": len(right),
        "wrong": sum("accused" in c.outcome for c in done),
        "earned": sum(c.outcome["paid"] for c in right),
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

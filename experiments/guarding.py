# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""Does guarding the road help the town, and does it pay? One scripted player takes every guard job
in ``guarded_road.toml`` for 200 days. Compared, seed by seed, with nobody taking any and with no
crew at all.

    uv run python experiments/guarding.py --seeds 20
"""

from __future__ import annotations

import argparse
import contextlib
import dataclasses
from concurrent.futures import ProcessPoolExecutor
from statistics import fmean, stdev

from questless import Simulation
from questless.config import load_scenario
from questless.contracts.model import ContractKind
from questless.player import ActionError

DAYS = 200
VERSIONS = ("no crew", "nobody guards", "one player guards")


def play_a_day(sim: Simulation) -> None:
    """Take every guard job, keep two days of food and five weapons in stock, and lead five hands,
    split between the jobs."""
    for c in sim.contracts("open"):
        if c.kind is ContractKind.GUARD:
            sim.accept(c.id)
    jobs = sim.player()["accepted"]
    if not jobs:
        return
    held = sim.player()["goods"]
    for good, want in (("food", 10), ("weapons", 5)):
        if held.get(good, 0) < want:
            with contextlib.suppress(ActionError):
                sim.buy(good, want - held.get(good, 0))
    split = {1: [5], 2: [3, 2]}[len(jobs)]
    for hands in ([0] * len(jobs), split):  # stand everybody down, then share them out again
        for job, n in zip(jobs, hands, strict=True):
            with contextlib.suppress(ActionError):
                sim.guard(job, n)


def run(task: tuple[str, int]) -> dict[str, float]:
    version, seed = task
    cfg = dataclasses.replace(load_scenario("scenarios/guarded_road.toml"), seed=seed)
    if version == "no crew":
        cfg = dataclasses.replace(cfg, institutions={})
    sim = Simulation.from_scenario(cfg)
    for _ in range(DAYS):
        if version == "one player guards":
            play_a_day(sim)
        sim.step()
    stats, crew = sim.world.stats, sim.world.institutions.get("crew")
    jobs = [c for c in sim.contracts() if c.kind is ContractKind.GUARD]
    goods = sum(
        q * sim.world.unit_price(g)
        for g, q in sim.world.ledger.holdings("player").items()
        if g != "coin"
    )
    return {
        "hungry days": sum(s.hungry_npcs for s in stats),
        "carried off": sum(sum(s.transport.robbed.values()) for s in stats),
        "ransom": sum(b.ransoms for s in stats if (b := s.institutions.get("crew"))),
        "kept safe": sum(sum(s.transport.kept.values()) for s in stats),
        "jobs": len(jobs),
        "player gained": sim.player()["coin"] + goods - cfg.player_wallet,
        "crew gone": float(crew is not None and not crew.is_open),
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

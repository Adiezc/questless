# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""How close do quiet towns stay to towns run in full, and how much time do they save?

    uv run python experiments/quiet_towns.py close --seeds 8     # about 5 minutes on 4 cores
    uv run python experiments/quiet_towns.py speed --towns 300

``close`` runs each realm twice from the same seeds: once in full, once with every town but the
player's quiet from ``--after`` on. It prints means over the days after that, beside how much the
full runs differ from seed to seed, because a quiet town can't be closer than chance.
``speed`` times a ring of towns with one player, in full and with quiet towns.
"""

import argparse
import dataclasses
import statistics
import time
from concurrent.futures import ProcessPoolExecutor

from questless import Realm
from questless.bundled import realms
from questless.realm import QuietConfig, load_realm, parse_realm, realm_dict
from questless.sim.ledger import Asset

REALMS = ("three_valleys", "hard_winter", "two_stations")
SETTLE = 30  # days after falling quiet that aren't counted


def measure(job: tuple[str, int, int, int, bool]) -> dict[str, dict[str, float]]:
    name, seed, after, days, quiet = job
    cfg = load_realm(realms()[name])
    rules = QuietConfig(after, near=0) if quiet else None
    realm = Realm.from_file(dataclasses.replace(cfg, quiet=rules), seed=seed)
    realm.step(days)
    out = {}
    for town_id, town in realm.towns.items():
        if town_id == cfg.start:
            continue
        world = town.world
        rows = world.stats[after + SETTLE :]
        found = {"hungry a day": sum(s.hungry_npcs for s in rows) / len(rows)}
        for good in world.goods:
            for label, field in (
                ("made", "produced"),
                ("used", "consumed"),
                ("came in", "came_in"),
                ("went out", "went_out"),
                ("price", "prices"),
            ):
                total = sum(getattr(s, field)[good] for s in rows)
                found[f"{good} {label}"] = total / len(rows)
        ledger = world.ledger
        found["coin"] = sum(ledger.balance(a, Asset.COIN) for a in ledger.accounts())
        out[town_id] = found
    return out


def close(seeds: int, after: int, days: int) -> None:
    jobs = [(n, s, after, days, q) for n in REALMS for s in range(1, seeds + 1) for q in (0, 1)]
    with ProcessPoolExecutor() as pool:
        found = dict(zip(jobs, pool.map(measure, jobs), strict=True))
    for name in REALMS:
        for town_id in found[name, 1, after, days, 0]:
            full, quiet = (
                [found[name, s, after, days, q][town_id] for s in range(1, seeds + 1)]
                for q in (0, 1)
            )
            print(f"\n{name}, {town_id}: {'in full':>18} {'quiet':>9} {'seed to seed':>13}")
            for what in full[0]:
                a, b = [f[what] for f in full], [q[what] for q in quiet]
                if max(statistics.mean(a), statistics.mean(b)) < 0.05:
                    continue
                spread = statistics.stdev(a) if seeds > 1 else 0
                print(
                    f"  {what:<24} {statistics.mean(a):>10.2f} {statistics.mean(b):>9.2f} "
                    f"{'±':>5} {spread:.2f}"
                )


def ring(towns: int, quiet: bool) -> Realm:
    data = realm_dict(load_realm(realms()["three_valleys"]))
    kinds = list(data["towns"].values())
    ids = [f"t{i}" for i in range(towns)]
    data["towns"] = {t: kinds[i % 3] | {"name": f"Town {i}"} for i, t in enumerate(ids)}
    data["routes"] = [
        {"between": [t, ids[(i + 1) % towns]], "days": 2, "carries": 60} for i, t in enumerate(ids)
    ]
    data["realm"]["start"] = ids[0]
    if quiet:
        data["quiet"] = {"after": 30, "near": 1}
    return Realm(parse_realm(data))


def speed(towns: int) -> None:
    for quiet in (False, True):
        realm = ring(towns, quiet)
        realm.step(31)
        asleep = sum(t.world.quiet is not None for t in realm.towns.values())
        start = time.perf_counter()
        realm.step(20)
        a_day = (time.perf_counter() - start) / 20
        print(f"{towns} towns, {asleep} quiet: {a_day * 1000:.0f} ms a day")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("what", choices=("close", "speed"))
    parser.add_argument("--seeds", type=int, default=8)
    parser.add_argument("--after", type=int, default=120)
    parser.add_argument("--days", type=int, default=480)
    parser.add_argument("--towns", type=int, default=300)
    args = parser.parse_args()
    if args.what == "close":
        close(args.seeds, args.after, args.days)
    else:
        speed(args.towns)

# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""What thousands of towns cost, and how a town made on the first visit differs from one that was
there all along.

    uv run python experiments/wilds.py speed                 # about a minute
    uv run python experiments/wilds.py past --seeds 8        # about four minutes on 4 cores

``speed`` opens The Open Country with more and more towns, lets a traveller walk outwards, and times
it. ``past`` runs a small country twice from the same seeds for ``--days``: once with every town in
full and trading from the first day, and once with each town of the wilds made on the last day, with
the past it had on its own. It prints means over the last 30 days, and the quests open at the end.
"""

import argparse
import dataclasses
import json
import statistics
import time
from concurrent.futures import ProcessPoolExecutor

from questless import Realm
from questless.bundled import realms
from questless.realm import QuietConfig, RealmConfig, load_realm
from questless.sim.ledger import Asset
from questless.wilds import lay_out

LAST = 30


def country(towns: int, **rules: object) -> RealmConfig:
    cfg = load_realm(realms()["open_country"])
    assert cfg.wilds is not None
    wilds = dataclasses.replace(cfg.wilds, towns=towns)
    return dataclasses.replace(cfg, wilds=wilds, **rules)


def walk(realm: Realm, towns: int) -> float:
    """Go to towns not seen before. Returns the longest that a day took, in seconds."""
    been, longest = {realm.here}, 0.0
    for _ in range(towns):
        ahead = [r.other(realm.here) for r in realm._routes_of(realm.here)]
        new = [t for t in ahead if t not in been and t in realm.config.wild]
        if not new:
            break
        realm.travel(new[0])
        been.add(new[0])
        while realm.here is None:
            start = time.perf_counter()
            realm.step()
            longest = max(longest, time.perf_counter() - start)
    return longest


def speed() -> None:
    for towns in (100, 1_000, 10_000, 100_000):
        start = time.perf_counter()
        realm = Realm(country(towns))
        opened = time.perf_counter() - start
        size = len(json.dumps(realm.to_save()))
        realm.step(3)
        start = time.perf_counter()
        realm.step(20)
        a_day = (time.perf_counter() - start) / 20
        print(
            f"{towns:>7,} towns beyond: opens in {opened:.2f} s, save {size / 1024:.0f} KB, "
            f"{len(realm.towns)} made, {a_day * 1000:.0f} ms a day"
        )
    for before in (0, 180, 1_000):
        realm = Realm(country(5_000))
        realm.step(before)
        made = len(realm.towns)
        longest = walk(realm, 5)
        print(
            f"from day {before}: {len(realm.towns) - made} towns made on the way through 5, "
            f"slowest day {longest:.1f} s"
        )


def past(job: tuple[int, int, int, bool]) -> dict[str, list[dict[str, float]]]:
    """For each kind of town, what each such town was like."""
    seed, towns, days, late = job
    near = 0 if late else 10 * towns
    realm = Realm.from_file(country(towns, quiet=QuietConfig(120, near=near)), seed=seed)
    realm.step(days)
    wilds = realm.config.wilds
    assert wilds is not None
    for town_id in sorted(realm.config.wild) if late else ():
        realm._make(town_id)
    places, _ = lay_out(wilds, seed, realm.config.towns.keys() - realm.config.wild)
    out: dict[str, list[dict[str, float]]] = {k: [] for k in wilds.kinds}
    for place in places:
        town = realm.towns[place.id]
        world = town.world
        rows = world.stats[-LAST:]
        found = {
            "hungry a day": statistics.mean(s.hungry_npcs for s in rows),
            "quests open": float(len(town.contracts("open"))),
            "coin": float(
                sum(world.ledger.balance(a, Asset.COIN) for a in world.ledger.accounts())
            ),
        }
        for good in world.goods:
            found[f"{good} price"] = statistics.mean(s.prices[good] for s in rows)
        out[place.kind].append(found)
    return out


def compare(seeds: int, towns: int, days: int) -> None:
    jobs = [(s, towns, days, late) for s in range(1, seeds + 1) for late in (False, True)]
    with ProcessPoolExecutor() as pool:
        found = dict(zip(jobs, pool.map(past, jobs), strict=True))
    for kind in found[jobs[0]]:
        lived, late = (
            [t for s in range(1, seeds + 1) for t in found[s, towns, days, how][kind]]
            for how in (False, True)
        )
        print(f"\n{kind} ({len(lived)} towns){'':>10} {'all along':>10} {'made late':>10}")
        for what in lived[0] if lived else ():
            a, b = (statistics.mean(t[what] for t in ts) for ts in (lived, late))
            print(f"  {what:<24} {a:>10.2f} {b:>10.2f}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("what", choices=("speed", "past"))
    parser.add_argument("--seeds", type=int, default=8)
    parser.add_argument("--towns", type=int, default=20)
    parser.add_argument("--days", type=int, default=240)
    args = parser.parse_args()
    if args.what == "speed":
        speed()
    else:
        compare(args.seeds, args.towns, args.days)

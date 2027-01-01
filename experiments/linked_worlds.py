# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""Experiment: can two worlds trade without either one being able to break the other?

    uv run python experiments/linked_worlds.py               # 10 seeds, 240 days, about a minute

Harbour and Valley are two towns with their own seeds, each with a ``[port]``. They open a link on
day 60, and a drought hits Valley on day 90 (docs/LINKED_WORLDS.md). Every case is compared with the
same Valley on its own.

"nudge" has no link: a player buys one unit of food on day 60 and keeps it. A town's prices wander
off after any change at all, so this shows how much of a difference means nothing.

Outputs in experiments/results/: linked_worlds.csv (one row per seed and case), linked_worlds.md.
"""

from __future__ import annotations

import argparse
import contextlib
import csv
import hashlib
import json
import sys
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
from itertools import pairwise
from pathlib import Path
from statistics import median
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from questless import Simulation, link  # noqa: E402
from questless.config import load_scenario  # noqa: E402
from questless.persistence import replay  # noqa: E402
from questless.player import ActionError  # noqa: E402
from questless.sim.ledger import Asset  # noqa: E402
from questless.sim.port import PortConfig  # noqa: E402

RESULTS = ROOT / "experiments" / "results"
GOODS = ["food", "iron_ore", "tools", "weapons"]
OPENS, DROUGHT = 60, 90
CUT = 120  # plus the seed: the day the link is cut in "cut"
LINE = PortConfig("x").brake
KEY = link.new_key()
WIDE = {"share": 1.0, "trust": 100_000, "coin": 5_000, "trial_share": 1.0}

CASES: dict[str, tuple[str, dict[str, Any]]] = {  # name -> how the partner behaves, and the rules
    "alone": ("none", {}),
    "nudge": ("none", {}),
    "port, no link": ("none", {}),
    "honest": ("honest", {}),
    "cut": ("honest", {}),
    "takes and never sends": ("taker", {}),
    "sends what doesn't exist": ("faker", {}),
    "no limits, brake on": ("honest", WIDE),
    "no limits, no brake": ("honest", {**WIDE, "brake": 1.0}),
    "no limits, brake on, faker": ("faker", WIDE),
    "no limits, no brake, faker": ("faker", {**WIDE, "brake": 1.0}),
}


def town(name: str, seed: int, rules: dict[str, Any] | None) -> Simulation:
    cfg = load_scenario(
        ROOT / "scenarios" / f"{'drought' if name == 'valley' else 'baseline'}.toml"
    )
    shocks = tuple(replace(s, start=DROUGHT) for s in cfg.shocks)
    port = None if rules is None else PortConfig(name, **rules)
    return Simulation.from_scenario(replace(cfg, shocks=shocks, port=port), seed=seed)


class Attacker:
    """A partner with a real key and no world behind it. It answers every letter at once."""

    def __init__(self, kind: str) -> None:
        self.kind, self.fake = kind, 0

    def answer(self, valley: Simulation) -> None:
        mine = link.read(link.outgoing(valley, "harbour", KEY), "harbour", "valley", KEY)
        here = valley.prices()
        number = mine["number"] + 1 if mine else 1
        # Whatever it wants looks like a bargain for Valley, and so does whatever it brings.
        wants = {g: 1_000_000 for g in GOODS[1:]} if self.kind == "taker" else {}
        goods = mine["asks"] if mine and self.kind == "faker" else {}
        prices = {g: here[g] * (0.01 if g == "food" else 100) for g in GOODS}
        letter = {"series": 1, "number": number, "goods": goods, "asks": wants}
        letter["prices"] = {g: min(max(p, 0.01), 1e6) for g, p in prices.items()}
        for _ in range(2):  # every letter comes twice
            envelope = link.seal("harbour", "valley", letter, KEY)
            link.receive(valley, "harbour", envelope, KEY)
        forged = link.seal("harbour", "valley", {**letter, "number": number + 1}, "x" * 64)
        try:
            link.receive(valley, "harbour", forged, KEY)
            raise AssertionError("a forged letter was taken")
        except link.LinkError:
            pass


def run(case: str, seed: int, days: int) -> dict[str, Any]:
    partner, rules = CASES[case]
    valley = town("valley", seed, None if case in ("alone", "nudge") else rules)
    harbour = town("harbour", seed + 1000, rules) if partner == "honest" else None
    attacker = Attacker(partner) if partner in ("taker", "faker") else None
    most_out = most_ahead = 0
    for day in range(days):
        if day == OPENS and case == "nudge":
            valley.buy("food", 1)
        if day == OPENS and partner != "none":
            valley.act("open_link", partner="harbour", goods=GOODS)
            if harbour:
                harbour.act("open_link", partner="valley", goods=GOODS)
        for sim, other in ((valley, "harbour"), (harbour, "valley")):
            if sim and case == "cut" and day == CUT + seed:
                sim.act("close_link", partner=other, why="a storm")
            if sim and partner != "none" and day == OPENS + 30 and case != "cut":
                # If goods haven't gone both ways it stays on trial.
                with contextlib.suppress(ActionError):
                    sim.act("trust_link", partner=other)
        valley.step()
        if harbour:
            harbour.step()
            if day >= OPENS:
                link.exchange(harbour, valley, KEY)
        if attacker and day >= OPENS and valley.world.port.links["harbour"].number % 2 == 0:
            attacker.answer(valley)
        if partner != "none" and day >= OPENS:
            x = valley.world.port.links["harbour"]
            most_out, most_ahead = max(most_out, x.gave - x.got), max(most_ahead, x.got - x.gave)
    known = valley.world.port.links["harbour"] if partner != "none" else None
    after = valley.world.stats[OPENS:]
    return {
        "case": case,
        "seed": seed,
        "sent": sum(known.sent.values()) if known else 0,
        "taken": sum(known.taken.values()) if known else 0,
        "most_out": most_out,
        "most_ahead": most_ahead,
        "past_the_line": past_the_line(valley),
        "hungry_days": sum(s.hungry_npcs for s in after),
        "conserved": all(conserved(s) for s in (valley, harbour) if s),
        "replays_alone": all(replays(s) for s in (valley, harbour) if s),
        "people": people(valley),
        "prices": {g: [s.prices[Asset(g)] for s in after] for g in GOODS},
    }


def past_the_line(sim: Simulation) -> int:
    """Units sold here while the good cost over ``LINE`` less than normal, or bought while it cost
    that much more: trade that made a price go further wrong."""
    port, units = sim.world.port, 0
    if port is None or port.measured is None:
        return 0
    for before, s in pairwise(sim.world.stats[OPENS - 1 :]):
        for g in sim.world.goods:
            off = before.prices[g] / port.normal[str(g)] - 1
            units += s.came_in[g] * (off < -LINE) + s.went_out[g] * (off > LINE)
    return units


def conserved(sim: Simulation) -> bool:
    sim.world.check_invariants()
    crossed = sim.world.ledger.crossings()
    return not crossed["left"].get(Asset.COIN) and not crossed["arrived"].get(Asset.COIN)


def replays(sim: Simulation) -> bool:
    world = sim.world
    return replay(world.original, world.actions, world.tick).state_hash() == world.state_hash()


def people(sim: Simulation) -> str:
    """Everything the town's people hold, plus prices: the world minus its port."""
    held = {n.id: sim.world.ledger.holdings(n.account) for n in sim.world.npcs_in_order()}
    text = json.dumps([held, sim.world.prices], sort_keys=True)
    return hashlib.sha256(text.encode()).hexdigest()[:12]


def compare(row: dict[str, Any], alone: dict[str, Any]) -> None:
    """How far prices were from the same town on its own."""
    prices, usual = row.pop("prices"), alone["prices"]
    for key, goods in (("food", ["food"]), ("others", GOODS[1:])):
        gaps = [a / b - 1 for g in goods for a, b in zip(prices[g], usual[g], strict=True)]
        row[f"{key}_gap_most"] = round(100 * max(abs(x) for x in gaps))
        row[f"{key}_gap_mean"] = round(100 * sum(gaps) / len(gaps), 1)
    row["same_people"] = row["people"] == alone["people"]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--seeds", type=int, default=10)
    parser.add_argument("--days", type=int, default=240)
    args = parser.parse_args()
    jobs = [(case, seed, args.days) for seed in range(1, args.seeds + 1) for case in CASES]
    with ProcessPoolExecutor() as pool:  # runs are independent and deterministic
        rows = list(pool.map(run, *zip(*jobs, strict=True)))
    alone = {r["seed"]: dict(r) for r in rows if r["case"] == "alone"}
    for r in rows:
        compare(r, alone[r["seed"]])
    RESULTS.mkdir(exist_ok=True)
    with (RESULTS / "linked_worlds.csv").open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    n = args.seeds
    lines = [
        "# Linked worlds: results",
        "",
        f"Generated by `experiments/linked_worlds.py`: {n} seeds, {args.days} days, a link from "
        f"day {OPENS}, a drought in Valley from day {DROUGHT}. All figures are Valley's, and "
        "medians unless they say otherwise. Gaps are from the same town on its own.",
        "",
        "| Case | Units sent | Units taken | Most coin's worth out (any seed) | Most coin's worth "
        "ahead (any seed) | Units traded past the 15% line | Hungry days | Food price: average "
        "change | Food price: largest gap on a day, median seed | and worst seed | "
        "Other goods: largest gap, median seed | Conserved | "
        "Replays alone | People same as alone |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for case in CASES:
        rs = [r for r in rows if r["case"] == case]

        def mid(key: str, rs: list[dict[str, Any]] = rs) -> float:
            return round(median(r[key] for r in rs), 1)

        lines.append(
            f"| {case} | {mid('sent'):g} | {mid('taken'):g} | {max(r['most_out'] for r in rs)} "
            f"| {max(r['most_ahead'] for r in rs)} | {mid('past_the_line'):g} "
            f"| {mid('hungry_days'):g} "
            f"| {mid('food_gap_mean'):+g}% | {mid('food_gap_most'):g}% "
            f"| {max(r['food_gap_most'] for r in rs)}% | {mid('others_gap_most'):g}% "
            f"| {sum(r['conserved'] for r in rs)}/{n} | {sum(r['replays_alone'] for r in rs)}/{n} "
            f"| {sum(r['same_people'] for r in rs)}/{n} |"
        )
    (RESULTS / "linked_worlds.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines))


if __name__ == "__main__":
    main()

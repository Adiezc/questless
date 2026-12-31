# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""Experiment: what happens to one town when several people play in it?

    uv run python experiments/many_players.py               # 10 seeds, 120 days

A paper prototype for docs/SHARED_WORLDS.md on the unmodified engine, which has a single player
account. Here each scripted player gets an account of their own in the world's ledger, and the
player actions are pointed at it while that player has their turn. Everyone starts with the usual
wallet. Who goes first changes every day, except that a blocker is always quickest.

Three questions:

- ``crowd``: how many honest players can one town of 100 keep busy, and does a bigger town keep
  more of them busy? Half look for goods in town first, half import them.
- ``hoard``: today a player may buy a quarter of a day's sellable stock. If that stays a limit for
  each person, what can a group of friends do to a hungry town? Compared with one limit they share.
- ``block``: eight honest players and one who takes every job and never delivers. Compared with a
  limit on jobs held at once, and with guilds that also stop hiring somebody who lets them down.

Outputs in experiments/results/: many_players.csv (one row per run), many_players.md.
"""

from __future__ import annotations

import argparse
import csv
import statistics as st
import sys
from collections.abc import Iterator
from concurrent.futures import ProcessPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from questless import api, player  # noqa: E402
from questless.api import Simulation  # noqa: E402
from questless.bots import ScriptedPlayer  # noqa: E402
from questless.config import ScenarioConfig, load_scenario  # noqa: E402
from questless.contracts.model import Status  # noqa: E402
from questless.sim.entities import PLAYER  # noqa: E402
from questless.sim.ledger import Asset  # noqa: E402

RESULTS = ROOT / "experiments" / "results"
SCENARIOS = ("iron_shortage", "drought", "mine_disaster")
CROWDS = (0, 1, 2, 4, 8, 16)
SIZES = (1, 2, 4)  # times 100 people
HOARDERS = (0, 1, 4, 8)
EACH, SHARED = "each", "shared"
JOB_LIMIT = 3
FIRED_AT = -50  # a guild stops hiring somebody at this reputation
OPEN, LIMITED, FIRED = "no rule", "3 jobs at once", "3 jobs at once, guilds stop hiring"
BLOCKS = (None, OPEN, LIMITED, FIRED)  # None: the ninth player isn't there


@contextmanager
def acting(account: str) -> Iterator[None]:
    """Point the player actions at one player's account."""
    player.PLAYER = api.PLAYER = account
    try:
        yield
    finally:
        player.PLAYER = api.PLAYER = PLAYER


def shared_allowance(world, asset, asks) -> int:
    """``player._buy_allowance`` with everyone's purchases today counted together."""
    on_offer = sum(units for _, units in asks)
    bought = sum(
        e.qty
        for e in world.ledger.journal
        if e.tick == world.tick and e.asset is asset and e.reason == "sale to player"
    )
    cap = max(int(world.config.max_buy_share * (on_offer + bought)), 1)
    return max(cap - bought, 0)


class Seat:
    """The simulation as one player sees it: accepted jobs are their own."""

    def __init__(self, sim: Simulation, account: str) -> None:
        self.sim, self.account = sim, account

    def __getattr__(self, name: str) -> Any:
        return getattr(self.sim, name)

    def contracts(self, status: str | None = None) -> list:
        found = self.sim.contracts(status)
        if status != "accepted":
            return found
        return [c for c in found if c.accepted_by == self.account]


class Hoarder:
    """Buys as much of the staple as it is allowed to every day, and keeps it."""

    def __init__(self, seat: Seat) -> None:
        self.seat = seat

    def act(self) -> None:
        staple = str(self.seat.config.needs.staple)
        ScriptedPlayer._try(self.seat.buy, staple, 10**6)


class Blocker:
    """Takes every job it is allowed to and never delivers one."""

    def __init__(self, seat: Seat, rule: str) -> None:
        self.seat, self.rule = seat, rule

    def act(self) -> None:
        for c in sorted(self.seat.contracts("open"), key=lambda c: -c.reward):
            held = len(self.seat.contracts("accepted"))
            if self.rule != OPEN and held >= JOB_LIMIT:
                return
            guild = self.seat.world.guilds.get(c.funder.removeprefix("guild:"))
            if (
                self.rule == FIRED
                and guild
                and guild.reputation.get(self.seat.account, 0) <= (FIRED_AT)
            ):
                continue
            ScriptedPlayer._try(self.seat.accept, c.id)


def grown(cfg: ScenarioConfig, size: int) -> ScenarioConfig:
    """The same town with ``size`` times the people and public money."""
    return replace(
        cfg,
        professions={k: replace(p, count=p.count * size) for k, p in cfg.professions.items()},
        guilds={k: replace(g, treasury=g.treasury * size) for k, g in cfg.guilds.items()},
        town=replace(cfg.town, treasury=cfg.town.treasury * size),
        outside={k: v * size for k, v in cfg.outside.items()},
    )


def turn_of(turn: int, day: int, n: int, blocker: bool) -> int:
    """Whose turn it is: the blocker's first, then the others', starting one later each day."""
    if blocker and turn == 0:
        return n
    return (turn - blocker + day) % n


def play(
    case: str, scenario: str, seed: int, n: int, rule: str, days: int = 120, size: int = 1
) -> dict:
    """One world with ``n`` honest players or hoarders, and in ``block`` one blocker as well."""
    cfg = load_scenario(ROOT / "scenarios" / f"{scenario}.toml")
    if size > 1:
        cfg = grown(cfg, size)
    wallet = cfg.player_wallet
    blocker = case == "block" and rule != "nobody"
    accounts = [f"player:p{i:02d}" for i in range(n + blocker)]
    sim = Simulation.from_scenario(
        replace(cfg, seed=seed, player_wallet=wallet * max(len(accounts), 1))
    )
    ledger = sim.world.ledger
    for account in accounts:
        ledger.add_empty_account(account)
        ledger.transfer(PLAYER, account, Asset.COIN, wallet, tick=0, reason="starting coin")
    seats = [Seat(sim, a) for a in accounts]
    bots: list[Any] = [
        Hoarder(s) if case == "hoard" else ScriptedPlayer(s, ("local", "importer")[i % 2])  # type: ignore[arg-type]
        for i, s in enumerate(seats[:n])
    ]
    if blocker:
        bots.append(Blocker(seats[n], rule))

    waiting: list[tuple[int, str, int, str]] = []  # caravans: arrival, good, qty, whose
    usual = player._buy_allowance
    if rule == SHARED:
        player._buy_allowance = shared_allowance
    try:
        for day in range(days):
            for turn in range(len(bots)):
                i = turn_of(turn, day, n, blocker)
                before = len(sim.world.pending_caravans)
                with acting(accounts[i]):
                    bots[i].act()
                for ordered in sim.world.pending_caravans[before:]:
                    waiting.append((*ordered, accounts[i]))
            sim.step()
            for arrives, good, qty, account in waiting:
                if arrives == sim.day:  # it unloaded into the engine's one account
                    ledger.transfer(
                        PLAYER, account, Asset(good), qty, tick=sim.day, reason="caravan"
                    )
    finally:
        player._buy_allowance = usual

    sim.world.check_invariants()
    honest = accounts[:n]
    done = [c for c in sim.contracts() if c.status is Status.FULFILLED]
    delivered = [sum(c.accepted_by == a for c in done) for a in honest]
    income = [ledger.balance(a, Asset.COIN) - wallet for a in honest]
    staple = cfg.needs.staple
    return {
        "case": case,
        "scenario": scenario,
        "seed": seed,
        "people": len(sim.world.npcs),
        "players": n,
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
            out += [("block", scenario, seed, 8, rule or "nobody", days) for rule in BLOCKS]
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
            "**Eight honest players and one who blocks jobs**",
            "",
            "| The ninth player | Delivered by the eight | Their median gain in coin "
            "| Hungry days |",
            "|---|---|---|---|",
        ]
        for rule in BLOCKS:
            found = [r for r in mine if r["case"] == "block" and r["rule"] == (rule or "nobody")]
            name = "isn't there" if rule is None else f"blocks: {rule}"
            keys = ("delivered", "median_income", "hungry_days")
            lines.append(f"| {name} | " + " | ".join(cell(found, k) for k in keys) + " |")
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

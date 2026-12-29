# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""Experiment: can two worlds trade without either one being able to break the other?

    uv run python experiments/linked_worlds.py               # 5 seeds, 120 days

Tests the "port" design in docs/LINKED_WORLDS.md on two unmodified Questless worlds: Harbour (the
baseline scenario) sends food to Valley (the drought scenario). It's a paper prototype. The port
lives in this file, not in the engine, and there is no network.

The rule under test: each world keeps a *port* account in its own ledger, stocked in advance from
goods it already had. Goods sent abroad wait in a *hold* until the partner's receipt arrives, then
join the sender's port. If the link closes first, they go back to the sender. An arriving message
can only ask the other port to release goods it already holds. No message can create anything.

Outputs in experiments/results/: linked_worlds.csv (one row per seed and case), linked_worlds.md.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import hmac
import json
import sys
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from questless.config import load_scenario  # noqa: E402
from questless.contracts.model import Status  # noqa: E402
from questless.player import ActionError, apply_action  # noqa: E402
from questless.sim.entities import OUTSIDE, PLAYER  # noqa: E402
from questless.sim.ledger import Asset  # noqa: E402
from questless.sim.world import build_world  # noqa: E402

FOOD = Asset.FOOD
PORT = "port:partner"
HOLD = "hold:partner"  # sent, but no receipt yet, so still refundable
PORT_STOCK = 200  # food each world sets aside for the link: the most a partner can ever take
DAILY_CAP = 40  # food the port may release in one day
SAIL_DAYS = 3
SHIP_PER_DAY = 20
FIRST_DAY = 15  # Harbour starts sending on the day the drought hits Valley
CUT_AFTER = 1  # the "cut" case closes the link this many days, plus the seed, after FIRST_DAY
KEY = b"demo key shared by Harbour and Valley"
CUT = "cut mid-voyage"
RESULTS = ROOT / "experiments" / "results"


def sign(body: dict[str, Any], key: bytes = KEY) -> dict[str, Any]:
    text = json.dumps(body, sort_keys=True).encode()
    return {**body, "sig": hmac.new(key, text, hashlib.sha256).hexdigest()}


class LinkedWorld:
    """A world, its port, and a log of everything that reached it from outside a tick."""

    def __init__(self, scenario: str, seed: int, port: bool = True) -> None:
        self.args = (scenario, seed, port)
        self.world = build_world(
            replace(load_scenario(ROOT / "scenarios" / f"{scenario}.toml"), seed=seed)
        )
        self.log: list[tuple[int, str, dict[str, Any]]] = []
        self.seen: set[int] = set()
        self.released: dict[int, int] = {}
        self.refused: dict[str, int] = {}
        self.genesis = self.world.ledger.totals()
        if port:
            self.world.ledger.add_empty_account(PORT)
            self.world.ledger.add_empty_account(HOLD)
            self._move(OUTSIDE, PORT, PORT_STOCK, "stock the port")

    def _move(self, src: str, dst: str, qty: int, reason: str) -> None:
        self.world.ledger.transfer(src, dst, FOOD, qty, tick=self.world.tick, reason=reason)

    def do(self, event: str, **args: Any) -> Any:
        """Apply one outside event. Logged, so the world can be replayed without its partner."""
        self.log.append((self.world.tick, event, args))
        if event == "send":
            return self._move(PLAYER, HOLD, args["qty"], "sent abroad")
        if event == "receipt":
            return self._move(HOLD, PORT, args["qty"], "partner confirmed arrival")
        if event == "close":
            return self._move(HOLD, PLAYER, self.food(HOLD), "link closed, returned to sender")
        if event == "receive":
            return self._receive(args["message"])
        try:
            return apply_action(self.world, event, **args)
        except ActionError:
            return None

    def _receive(self, message: dict[str, Any]) -> int:
        body = {k: v for k, v in message.items() if k != "sig"}
        today = self.world.tick
        room = DAILY_CAP - self.released.get(today, 0)
        qty = body["qty"]
        why = None
        if not hmac.compare_digest(sign(body)["sig"], message["sig"]):
            why = "forged"
        elif body["seq"] in self.seen:
            why = "repeated"
        elif body["good"] != "food":
            why = "not an approved good"
        elif not 0 < qty <= min(room, self.food(PORT)):
            why = "over the limit"
        if why:
            self.refused[why] = self.refused.get(why, 0) + 1
            return 0
        self.seen.add(body["seq"])
        self.released[today] = self.released.get(today, 0) + qty
        self._move(PORT, PLAYER, qty, "arrived from abroad")
        return qty

    def food(self, account: str) -> int:
        return self.world.ledger.balance(account, FOOD)

    def intact(self) -> bool:
        """Every total still equals genesis + produced - consumed, and no coin was made or lost."""
        self.world.check_invariants()
        return self.world.ledger.total(Asset.COIN) == self.genesis[Asset.COIN]

    def replay_alone(self) -> str:
        """Rebuild this world from its own log only, and return its state hash."""
        twin = LinkedWorld(*self.args)
        for tick, event, args in self.log:
            twin.world.step(tick - twin.world.tick)
            twin.do(event, **args)
        twin.world.step(self.world.tick - twin.world.tick)
        return twin.world.state_hash()

    def use_food(self) -> None:
        """Valley's player: fill food contracts first, then sell what's left to hungry NPCs."""
        for c in list(self.world.contracts.contracts.values()):
            wants_food = c.status is Status.OPEN and c.good is FOOD
            if wants_food and c.kind.value != "transport" and self.food(PLAYER) >= c.qty:
                self.do("accept", contract_id=c.id)
                self.do("deliver", contract_id=c.id)
        if self.food(PLAYER):
            self.do("sell", good="food", qty=self.food(PLAYER))


def run(case: str, seed: int, days: int) -> dict[str, Any]:
    harbour = LinkedWorld("baseline", seed)
    valley = LinkedWorld("drought", seed, port=case != "no port")
    at_sea: list[tuple[int, dict[str, Any]]] = []
    seq = 0
    arrived = 0
    cut_day = FIRST_DAY + CUT_AFTER + seed  # a different day on each seed
    for day in range(days):
        if case == CUT and day == cut_day:
            harbour.do("close")
        trading = case == "honest" or (case == CUT and day < cut_day)
        if trading and day >= FIRST_DAY:
            harbour.do("buy", good="food", qty=SHIP_PER_DAY)
            if qty := harbour.food(PLAYER):
                harbour.do("send", qty=qty)
                seq += 1
                at_sea.append((day + SAIL_DAYS, {"seq": seq, "good": "food", "qty": qty}))
        elif case in ("liar", "forger"):  # an attacker: sends nothing and claims plenty
            for good, qty in (("food", 1_000_000), ("coin", 10), ("food", DAILY_CAP)):
                seq += 1
                at_sea.append((day, {"seq": seq, "good": good, "qty": qty}))
        for body in [b for due, b in at_sea if due == day and (trading or case != CUT)]:
            message = sign(body, b"wrong key" if case == "forger" else KEY)
            got = valley.do("receive", message=message)
            arrived += got
            valley.do("receive", message=message)  # every message is also sent twice
            if got and trading:
                harbour.do("receipt", qty=got)
        if case != "no port":
            valley.use_food()
        harbour.world.step()
        valley.world.step()
    return {
        "case": case,
        "seed": seed,
        "food_sent": sum(a["qty"] for _, e, a in harbour.log if e == "send"),
        "food_released": arrived,
        "returned_to_sender": harbour.food(PLAYER) if case == CUT else 0,
        "left_in_hold": harbour.food(HOLD),
        "port_left": valley.food(PORT) if case != "no port" else "",
        "hungry_npc_days": sum(s.hungry_npcs for s in valley.world.stats),
        "refused": json.dumps(valley.refused, sort_keys=True),
        "both_conserved": harbour.intact() and valley.intact(),
        "each_replays_alone": all(
            w.replay_alone() == w.world.state_hash() for w in (harbour, valley)
        ),
        "npc_state": npc_fingerprint(valley),
        "prices": [s.prices[FOOD] for s in valley.world.stats],
    }


def npc_fingerprint(w: LinkedWorld) -> str:
    """Everything the town's people hold, plus prices: the world minus its port."""
    held = {n.id: w.world.ledger.holdings(n.account) for n in w.world.npcs_in_order()}
    text = json.dumps([held, w.world.prices], sort_keys=True)
    return hashlib.sha256(text.encode()).hexdigest()[:12]


CASES = ("no port", "silent", "honest", CUT, "liar", "forger")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--seeds", type=int, default=5)
    parser.add_argument("--days", type=int, default=120)
    args = parser.parse_args()
    jobs = [(case, seed, args.days) for case in CASES for seed in range(1, args.seeds + 1)]
    with ProcessPoolExecutor() as pool:  # runs are independent and deterministic
        rows = list(pool.map(run, *zip(*jobs, strict=True)))
    normal = {r["seed"]: r["prices"] for r in rows if r["case"] == "no port"}
    for r in rows:  # the biggest gap, on any day, from the same town with no port
        pairs = zip(r.pop("prices"), normal[r["seed"]], strict=True)
        r["max_price_gap_pct"] = round(max(abs(a / b - 1) for a, b in pairs) * 100)
    RESULTS.mkdir(exist_ok=True)
    with (RESULTS / "linked_worlds.csv").open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    alone = {r["seed"]: r["npc_state"] for r in rows if r["case"] == "no port"}
    lines = [
        "# Linked worlds: results",
        "",
        f"Generated by `experiments/linked_worlds.py`: {args.seeds} seeds, {args.days} days, "
        f"{PORT_STOCK} food in each port. Averages per run unless it says otherwise.",
        "",
        "| Case | Sent by Harbour | Released in Valley | Returned to sender | Most ever released "
        "| Hungry NPC-days in Valley | Largest food price gap on any day | Conserved "
        "| Replays alone | Townspeople same as with no port |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for case in CASES:
        rs = [r for r in rows if r["case"] == case]
        n = len(rs)
        mean = {
            k: sum(r[k] for r in rs) / n
            for k in ("food_sent", "food_released", "returned_to_sender", "hungry_npc_days")
        }
        same = sum(r["npc_state"] == alone[r["seed"]] for r in rs)
        lines.append(
            f"| {case} | {mean['food_sent']:.0f} | {mean['food_released']:.0f} "
            f"| {mean['returned_to_sender']:.0f} "
            f"| {max(r['food_released'] for r in rs)} | {mean['hungry_npc_days']:.0f} "
            f"| {max(r['max_price_gap_pct'] for r in rs)}% "
            f"| {sum(r['both_conserved'] for r in rs)}/{n} "
            f"| {sum(r['each_replays_alone'] for r in rs)}/{n} | {same}/{n} |"
        )
    (RESULTS / "linked_worlds.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines))


if __name__ == "__main__":
    main()

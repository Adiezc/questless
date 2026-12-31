# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""The many-players prototype repeats exactly, and its two limits do what the design says."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "experiments"))

from many_players import EACH, EARNED, LIMITED, OPEN, SHARED, play  # noqa: E402

from questless import player  # noqa: E402


def test_players_have_their_own_accounts_and_the_run_repeats():
    first = play("crowd", "mine_disaster", seed=1, n=4, rule=EACH, days=60)
    assert first["with_work"] > 1  # more than one of them was paid from their own account
    assert play("crowd", "mine_disaster", seed=1, n=4, rule=EACH, days=60) == first
    assert player.PLAYER == "player"  # the engine is left as it was


def test_blockers_get_round_a_fixed_job_limit_but_not_an_earned_one():
    def delivered(rule: str, blockers: int) -> int:
        run = play("block", "mine_disaster", seed=1, n=4, rule=rule, days=60, blockers=blockers)
        return run["delivered"]

    assert delivered(OPEN, 1) == 0 < delivered(LIMITED, 1)
    assert delivered(LIMITED, 4) == 0 < delivered(EARNED, 4)


def test_one_shared_buying_limit_holds_however_many_players_there_are():
    def food_price(n: int, rule: str) -> float:
        return play("hoard", "drought", seed=1, n=n, rule=rule, days=60)["top_food_price"]

    assert food_price(8, EACH) > food_price(8, SHARED)

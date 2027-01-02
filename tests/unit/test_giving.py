# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""Players giving each other coin and goods (docs/SHARED_WORLDS.md section 5)."""

import json
import random
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "experiments"))

from giving import ANYTHING, GAINED, NONE, QUIT, play  # noqa: E402

from questless import Simulation, persistence  # noqa: E402
from questless.bots import ScriptedPlayer  # noqa: E402
from questless.config import ConfigError, load_scenario, parse_scenario, to_dict  # noqa: E402
from questless.player import ActionError  # noqa: E402
from questless.sim import players  # noqa: E402
from questless.sim.entities import TOWN  # noqa: E402
from questless.sim.ledger import Asset  # noqa: E402
from tests.conftest import SCENARIOS  # noqa: E402
from tests.unit.test_shared_worlds import shared  # noqa: E402


def two(**rules):
    sim = shared("drought", may_give=True, **rules)
    return sim, sim.join("ada"), sim.join("ben")


def earn(sim, who, coin):
    """Coin from the town, as if for a job."""
    sim.world.ledger.transfer(
        TOWN, players.account(who), Asset.COIN, coin, tick=sim.day, reason="test"
    )


def test_you_can_give_what_you_have_gained_and_no_more():
    sim, ada, ben = two()
    start = sim.config.player_wallet
    with pytest.raises(ActionError, match="1 coin short"):
        ada.give("ben", "coin", 1)
    earn(sim, "ada", 50)
    assert ada.player()["may_give"] == 50 and ben.player()["may_give"] == 0
    with pytest.raises(ActionError, match="1 coin short"):
        ada.give("ben", "coin", 51)
    assert ada.player()["coin"] == start + 50 and ben.player()["coin"] == start
    assert ada.give("ben", "coin", 50) == 50
    assert (ada.player()["coin"], ben.player()["coin"]) == (start, start + 50)
    assert ben.give("ada", "coin", 50) == 50  # a gift can be passed on


def test_goods_do_not_stand_in_for_starting_coin():
    """An account could otherwise keep goods nobody will buy, and pass its free coin on."""
    sim, ada, ben = two()
    got = ada.buy("food", 10)
    with pytest.raises(ActionError, match="short"):
        ada.give("ben", "food", got)
    assert ada.player()["may_give"] == 0
    earn(sim, "ada", 500)
    assert ada.give("ben", "food", got) == got
    assert ben.player()["goods"] == {"food": got}
    # a new account can't swap goods it is given for its coin
    assert ben.player()["may_give"] == 0
    with pytest.raises(ActionError, match="short"):
        ben.give("ada", "coin", 1)
    # with less than its starting coin it can't give goods back either
    ben.buy("tools", 1)
    with pytest.raises(ActionError, match="short"):
        ben.give("ada", "food", 1)


def test_accounts_that_only_buy_and_give_pass_nothing_on():
    """From the review: in the iron shortage this took the first account from 600 to 889 coin."""
    sim = shared("iron_shortage", seed=2, may_give=True)
    main, extra = sim.join("main"), [sim.join(f"x{i}") for i in range(3)]
    for _ in range(100):
        for seat in extra:
            for good, config in sim.config.goods.items():
                if sim.world.unit_price(good) < config.base_price:
                    ScriptedPlayer._try(seat.buy, str(good), 10**6)
            for good, qty in seat.player()["goods"].items():
                assert not ScriptedPlayer._try(seat.give, "main", good, qty)
        sim.step()
    assert main.player()["coin"] == sim.config.player_wallet
    assert main.player()["goods"] == {}


@pytest.mark.parametrize(
    "args",
    [
        ("zed", "coin", 1),
        ("ada", "coin", 1),
        ("player:ben", "coin", 1),
        (None, "coin", 1),
        (["ben"], "coin", 1),
        ("ben", "gold", 1),
        ("ben", None, 1),
        ("ben", "coin", 0),
        ("ben", "coin", -5),
        ("ben", "coin", True),
        ("ben", "coin", 1.5),
        ("ben", "coin", 10**9),
        ("ben", "food", 1),
    ],
)
def test_odd_gifts_change_nothing(args):
    sim, ada, _ = two()
    earn(sim, "ada", 100)
    before = sim.world.state_hash()
    with pytest.raises(ActionError):
        ada.give(*args)
    assert sim.world.state_hash() == before


def test_giving_is_off_unless_the_world_allows_it():
    sim = shared()
    ada, _ = sim.join("ada"), sim.join("ben")
    earn(sim, "ada", 100)
    with pytest.raises(ActionError, match="doesn't let"):
        ada.give("ben", "coin", 1)
    assert "may_give" not in ada.player()
    with pytest.raises(ActionError, match="one player"):
        Simulation.from_scenario("baseline").give("ben", "coin", 1)
    data = to_dict(load_scenario(SCENARIOS / "shared_town.toml"))
    assert data["players"]["may_give"] is True
    data["players"]["may_give"] = 1
    with pytest.raises(ConfigError, match="may_give"):
        parse_scenario(data)
    del data["players"]["may_give"]  # as in saves from before
    assert parse_scenario(data).players.may_give is False


def test_everyone_sees_a_gift_and_a_save_keeps_it():
    sim = shared("mine_disaster", may_give=True)
    ada, _, cy = sim.join("ada"), sim.join("ben"), sim.join("cy")
    worker = ScriptedPlayer(ada, "local")
    while not ada.player()["may_give"]:  # a real gain, so it replays
        worker.act()
        sim.step()
        assert sim.day < 120
    ada.give("ben", "coin", ada.player()["may_give"])
    (told,) = [e for e in cy.events() if e["type"] == "player.gave"]
    assert (told["player"], told["subject"], told["data"]["to"]) == ("ada", "coin", "ben")
    again = persistence.from_save(json.loads(json.dumps(persistence.to_save(sim.world))))
    assert again.state_hash() == sim.world.state_hash()


def test_no_mixture_of_trades_and_gifts_passes_on_starting_coin():
    """Ada only trades and gives. After any gift she still has the coin she started with."""
    for seed in range(4):
        rng = random.Random(seed)
        sim, ada, ben = two()
        start = sim.config.player_wallet
        for _ in range(40):
            for _ in range(4):
                good = rng.choice([str(g) for g in sim.world.goods])
                what = rng.choice(["coin", good])
                move, args = rng.choice(
                    [
                        (ada.buy, (good, rng.randint(1, 30))),
                        (ada.sell, (good, rng.randint(1, 30))),
                        (ada.caravan, (good, rng.randint(1, 5))),
                        (ada.give, ("ben", what, rng.randint(1, 60))),
                    ]
                )
                try:
                    move(*args)
                except ActionError:
                    continue
                if move == ada.give:
                    assert ada.player()["coin"] >= start
                    assert ben.player()["coin"] >= start
            sim.step()
        sim.world.check_invariants()


def test_a_second_account_that_only_joins_is_worth_nothing():
    def first(rule):
        return play("drought", 1, 2, rule, QUIT, days=40)["first_account"]

    assert first(GAINED) == first(NONE) < first(ANYTHING)

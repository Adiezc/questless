# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""Guard jobs: what they ask for, a day on the road, how they end and who is paid."""

import pytest

from questless import Realm, Simulation
from questless.config import ConfigError, load_raw, parse_scenario, to_dict
from questless.contracts import guarding
from questless.contracts.model import ContractKind
from questless.persistence import from_save, to_save
from questless.player import ActionError
from questless.realm import load_realm, parse_realm, realm_dict
from questless.sim.ledger import Asset
from tests.conftest import SCENARIOS

FOOD, WEAPONS = Asset.FOOD, Asset.WEAPONS


def road(seed=42, players=None, law=None, **terms) -> Simulation:
    raw = load_raw(SCENARIOS / "guarded_road.toml")
    raw["scenario"]["seed"] = seed
    raw["quests"]["guard"].update(terms)
    raw["chartering"].update(law or {})
    if players is not None:
        raw["players"] = {"places": 5, "buy_share_each": 0.1, **players}
    return Simulation.from_scenario(parse_scenario(raw))


def first_job(sim: Simulation, good="food"):
    for _ in range(30):
        for c in sim.contracts("open"):
            if c.kind is ContractKind.GUARD and c.good == good:
                return c
        sim.step()
    raise AssertionError("no guard job")


def supply(sim, food=50, weapons=5, who="player"):
    """Goods out of thin air, so these runs don't replay."""
    ledger = sim.world.ledger
    ledger.transfer("outside", who, FOOD, food, tick=sim.day, reason="test")
    ledger.transfer("outside", who, WEAPONS, weapons, tick=sim.day, reason="test")


def test_a_job_is_posted_for_what_the_crew_holds_up_and_says_why():
    sim = road()
    c = first_job(sim)
    assert c.requester == "guild:merchants" and c.funder == "town"
    assert sum(c.beneficiaries.values()) == c.qty and c.reward >= 60
    assert "The Black Lantern" in c.reason
    why = " ".join(sim.explain(c.id))
    assert "raiders held up" in why and "coin on the road in 3 days" in why
    assert "guard" not in {str(k.kind) for k in road_without().contracts()}
    sim.step(40)
    assert not any(sim.audit().values())
    assert "to keep" in sim.summarise(c.id)


def road_without() -> Simulation:
    sim = Simulation.from_scenario("pirate_road")
    sim.step(20)
    return sim


def test_the_whole_job_from_the_market_to_the_pay_replays():
    sim = road()
    c = first_job(sim)
    sim.accept(c.id)
    sim.buy("food", 12)
    sim.buy("weapons", 5)
    sim.guard(c.id, 5)
    while c.live:
        if sim.player()["goods"].get("food", 0) < 5:
            sim.buy("food", 10)
        coin = sim.player()["coin"]
        sim.step()
    assert str(c.status) == "fulfilled"
    assert c.outcome["paid"] == c.reward * min(c.outcome["kept"], c.qty) // c.qty
    assert sim.player()["coin"] == coin + c.outcome["paid"]
    told = next(e for e in sim.events() if e["type"] == "contract.delivered")
    assert told["data"]["paid"] == c.outcome["paid"] and "guarding" in told["text"]
    assert from_save(to_save(sim.world)).state_hash() == sim.world.state_hash()
    assert not any(sim.audit().values())


def test_hands_eat_wear_out_weapons_and_hold_only_so_much():
    sim = road(hold=1)
    c = first_job(sim)
    sim.accept(c.id)
    supply(sim)
    assert sim.guard(c.id, 5) == 5
    sim.step()
    goods = sim.player()["goods"]
    assert goods == {"food": 45, "weapons": 4}  # the first weapon is in use from the first day
    assert c.progress["kept"] == 5 == sim.world.stats[-1].transport.kept[FOOD]
    sim.step(3)
    assert sim.player()["goods"] == {"food": 30, "weapons": 4}  # 20 days' work for one hand each
    sim.step()
    # Only four could be armed, with the one they shared worn out.
    assert sim.player()["goods"] == {"food": 26, "weapons": 3}


def test_hands_without_food_or_weapons_stay_home():
    sim = road()
    c = first_job(sim)
    with pytest.raises(ActionError, match="accept it first"):
        sim.guard(c.id, 1)
    sim.accept(c.id)
    with pytest.raises(ActionError, match="to carry"):
        sim.guard(c.id, 1)
    supply(sim, food=3, weapons=2)
    assert sim.guard(c.id, 5) == 2
    for bad in (-1, 6, True, 1.5, "2"):
        with pytest.raises(ActionError, match="whole number"):
            sim.guard(c.id, bad)
    sim.step()
    assert c.progress["out"] == 2
    sim.step(2)
    assert c.progress["out"] == 0 and c.progress["days"] == 2 - (sim.player()["goods"] == {})


def test_more_kept_safe_means_less_taken():
    held = {}
    for lead in (0, 5):
        sim = road(seed=3)
        c = first_job(sim)
        sim.accept(c.id)
        supply(sim)
        sim.guard(c.id, lead)
        sim.step()
        trip = sim.world.stats[-1].transport
        held[lead] = trip.robbed.get(FOOD, 0) + trip.ransomed.get(FOOD, 0)
        assert trip.kept.get(FOOD, 0) == c.progress.get("kept", 0)
    assert held[5] == max(held[0] - 25, 0)


def test_handing_in_early_pays_for_what_is_safe():
    sim = road()
    c = first_job(sim)
    sim.accept(c.id)
    with pytest.raises(ActionError, match="kept any food safe"):
        sim.deliver(c.id)
    supply(sim)
    sim.guard(c.id, 5)
    sim.step()
    coin, kept = sim.player()["coin"], c.progress["kept"]
    assert 0 < kept < c.qty
    sim.deliver(c.id)
    assert sim.player()["coin"] == coin + c.reward * kept // c.qty
    assert sim.world.ledger.balance("escrow", Asset.COIN) == sum(
        k.reward for k in sim.contracts() if k.live
    )


def test_a_job_given_back_starts_again_from_nothing():
    sim = road()
    c = first_job(sim)
    sim.accept(c.id)
    supply(sim)
    sim.guard(c.id, 5)
    sim.step()
    sim.abandon(c.id)
    assert c.progress == {} and c.live
    sim.accept(c.id)
    with pytest.raises(ActionError, match="safe yet"):
        sim.deliver(c.id)


def test_doing_nothing_costs_reputation_but_a_road_gone_quiet_does_not():
    sim = road()
    c = first_job(sim, "iron_ore")
    sim.accept(c.id)
    sim.step(c.deadline_tick - sim.day + 1)
    assert str(c.status) == "expired" and sim.player()["reputation"]["miners"] < 0

    sim = road()
    c = first_job(sim, "iron_ore")
    sim.accept(c.id)
    crew = sim.world.institutions["crew"]
    crew.staff.clear()
    crew.working = 0
    sim.world.stats[-1].transport.robbed.clear()
    for _ in range(sim.config.contracts.resolve_days + 1):
        crew.working = 0
        sim.step()
    if str(c.status) == "cancelled":
        assert sim.player()["reputation"]["miners"] == 0
    else:
        assert crew.working  # it hired again


def test_raiders_are_not_paid_to_guard():
    sim = road()
    c = first_job(sim)
    sim.take_post("crew")
    with pytest.raises(ActionError, match="with the raiders"):
        sim.accept(c.id)
    sim.leave_post()
    sim.accept(c.id)
    supply(sim)
    sim.guard(c.id, 5)
    sim.take_post("crew")
    sim.step()
    assert not c.progress["out"] and not c.progress.get("kept")


def test_two_players_guard_two_goods_and_a_token_effort_earns_no_standing():
    sim = road(players={})
    ada, ben = sim.join("ada"), sim.join("ben")
    food, ore = first_job(sim), first_job(sim, "iron_ore")
    ada.accept(food.id)
    ben.accept(ore.id)
    supply(sim, who="player:ada")
    supply(sim, who="player:ben")
    ada.guard(food.id, 1)
    ben.guard(ore.id, 5)
    with pytest.raises(ActionError, match="isn't your job"):
        ben.guard(food.id, 1)
    sim.step()
    assert sim.world.stats[-1].transport.kept.keys() == {"food", "iron_ore"}
    ada.deliver(food.id)  # five of some two hundred
    assert sim.world.players["ada"].jobs == 0
    while ore.live:
        sim.step()
    assert sim.world.players["ben"].jobs == 2


def test_the_hands_go_home_when_their_leader_leaves_town():
    data = realm_dict(load_realm(SCENARIOS / "realms" / "two_stations.toml"))
    for town in data["towns"].values():
        town["world"] = to_dict(road().world.original)
    realm = Realm(parse_realm(data))
    here, there = data["towns"]
    sim = realm.town(here)
    c = first_job_in(realm, sim)
    sim.accept(c.id)
    sim.buy("food", 20)
    sim.buy("weapons", 2)
    sim.guard(c.id, 2)
    realm.travel(there, {})
    realm.step()
    assert c.progress["hands"] == 0 and not c.progress.get("days")


def first_job_in(realm, sim):
    for _ in range(30):
        if jobs := [c for c in sim.contracts("open") if c.kind is ContractKind.GUARD]:
            return jobs[0]
        realm.step()
    raise AssertionError("no guard job")


def test_guild_moves_and_tales_ignore_guard_jobs():
    sim = road()
    first_job(sim)
    assert all(not t.good or sim.contract(q).kind != "guard" for t in sim.tales() for q in t.quests)
    from questless.sim import founded

    assert founded._waiting(sim.world) == set()


def test_what_the_job_costs_is_a_fair_guess():
    sim = road()
    c = first_job(sim)
    quote = sim.quote(c.id)
    assert quote.source == "guard" and quote.profit == c.reward - quote.cost
    assert quote.cost == guarding.cost(sim.world, c) > 0


@pytest.mark.parametrize(
    "bad",
    [
        {},
        {"guard": {"pay": 0}},
        {"guard": {"pay": 1.5}},
        {"guard": {"days": 31}},
        {"guard": {"hands": 0}},
        {"guard": {"hold": 1.5}},
        {"guard": {"extra": 1}},
        {"fly": {}},
    ],
)
def test_bad_terms_are_refused(bad):
    raw = load_raw(SCENARIOS / "guarded_road.toml")
    raw["quests"] = bad
    with pytest.raises(ConfigError, match="quests"):
        parse_scenario(raw)


def test_the_table_survives_a_save_and_is_absent_without_one():
    cfg = road().world.config
    assert parse_scenario(to_dict(cfg)) == cfg
    assert "quests" not in to_dict(road_without().world.config)

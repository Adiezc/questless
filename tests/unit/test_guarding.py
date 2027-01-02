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
from questless.sim.institutions import Standing
from questless.sim.ledger import Asset
from tests.conftest import SCENARIOS

FOOD, WEAPONS = Asset.FOOD, Asset.WEAPONS


def road(seed=42, players=None, law=None, wear=0.05, **terms) -> Simulation:
    raw = load_raw(SCENARIOS / "guarded_road.toml")
    raw["scenario"]["seed"] = seed
    raw["quests"]["guard"].update(terms)
    raw["professions"]["guard"]["wear"] = wear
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
    assert "raiders held up" in why and "food a day on the road" in why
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
    assert told["data"]["kept"] == c.outcome["kept"] and told["data"]["paid"] == c.outcome["paid"]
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
    assert c.progress["out"] == 0 and c.progress["hand_days"] == 3
    assert sim.player()["goods"] == {"weapons": 1}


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
        held[lead] = trip.held_up.get("crew", {}).get(FOOD, 0)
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


def test_doing_nothing_costs_reputation():
    sim = road()
    c = first_job(sim, "iron_ore")
    sim.accept(c.id)
    sim.step(c.deadline_tick - sim.day + 1)
    assert str(c.status) == "expired" and sim.player()["reputation"]["miners"] < 0


@pytest.mark.parametrize("went_out, ends, blamed", [(True, "fulfilled", 0), (False, "expired", 1)])
def test_a_crew_that_breaks_up_ends_the_job(went_out, ends, blamed):
    sim = road()
    c = first_job(sim, "iron_ore")
    sim.accept(c.id)
    if went_out:
        supply(sim)
        sim.guard(c.id, 5)
    sim.step()
    sim.world.institutions["crew"].standing = "closed"
    assert not sim.world.institutions["crew"].is_open
    sim.step(sim.config.contracts.resolve_days + 1)
    assert str(c.status) == ends and (sim.player()["reputation"]["miners"] < 0) == blamed


def test_a_token_effort_is_blamed_and_told_as_it_was():
    sim = road()
    c = first_job(sim)
    sim.accept(c.id)
    sim.events()  # from here on it follows the world, instead of replaying it
    supply(sim, food=1, weapons=1)
    sim.guard(c.id, 1)
    while c.live:
        sim.step()
    assert c.outcome["kept"] == 5 and sim.player()["reputation"]["merchants"] < 0
    told = next(e["text"] for e in sim.events() if e["type"] == "contract.delivered")
    assert f"kept 5 of {c.qty} food safe" in told


@pytest.mark.parametrize("wear", [0.05, 0.1, 0.15, 0.3, 0.4, 0.7, 1.0])
@pytest.mark.parametrize("hands", [1, 3])
def test_weapons_run_out_and_the_world_goes_on(wear, hands):
    sim = road(wear=wear)
    c = first_job(sim)
    sim.accept(c.id)
    supply(sim, weapons=hands)
    assert sim.guard(c.id, hands) == hands
    sim.step(9)
    used = c.progress.get("used", 0)
    assert sim.player()["goods"].get("weapons", 0) == hands - used
    assert used >= c.progress["hand_days"] * wear - 1e-9


def test_one_player_leads_five_in_all_and_no_weapon_is_carried_twice():
    sim = road()
    food, ore = first_job(sim), first_job(sim, "iron_ore")
    sim.accept(food.id)
    sim.accept(ore.id)
    supply(sim, weapons=3)
    assert sim.guard(food.id, 2) == 2
    before = sim.world.state_hash()
    with pytest.raises(ActionError, match="5 hands in all, and 2 are on another"):
        sim.guard(ore.id, 4)
    assert sim.world.state_hash() == before
    assert sim.guard(ore.id, 3) == 1
    sim.step()
    assert (food.progress["out"], ore.progress["out"]) == (2, 1)


def two_crews():
    raw = load_raw(SCENARIOS / "guarded_road.toml")
    one = raw["institutions"]["crew"]
    raw["institutions"]["ore_gang"] = {**one, "name": "The Ore Gang"}
    raw["player"]["wallet"] = 2000
    return raw


def test_only_crews_that_touched_the_good_are_blamed():
    sim = Simulation.from_scenario(parse_scenario(two_crews()))
    sim.step()
    sim.take_post("ore_gang")
    sim.world.contracts.contracts.clear()  # what was posted before it changed its ways
    sim.world.ledger.transfer("escrow", "town", Asset.COIN, escrow(sim), tick=1, reason="test")
    for _ in range(26):
        if any(q["id"] == "raid:food" for q in sim.agenda()):
            sim.decide("raid:food", "spare")
        sim.step()
    job = [c for c in sim.contracts() if c.kind == "guard" and c.good == "food"][-1]
    assert job.created_tick > 4
    assert "Black Lantern" in job.reason and "Ore Gang" not in job.reason
    assert not any("Ore Gang" in line for line in sim.explain(job.id))


def escrow(sim):
    return sim.world.ledger.balance("escrow", Asset.COIN)


def test_a_crew_nobody_can_pay_is_still_named():
    sim = road()
    for _ in range(4):
        for npc in sim.world.npcs:
            coin = sim.world.ledger.balance(npc, Asset.COIN)
            sim.world.ledger.transfer(npc, "town", Asset.COIN, coin, tick=sim.day, reason="test")
        sim.step()
    job = next(c for c in sim.contracts() if c.kind == "guard")
    assert job.reason.startswith("The Black Lantern is holding up")


def test_nobody_is_paid_to_stop_a_crew_a_player_founded():
    raw = load_raw(SCENARIOS / "guarded_road.toml")
    charter = raw["institutions"].pop("crew")
    raw["player"]["wallet"] = 2000
    sim = Simulation.from_scenario(parse_scenario(raw))
    sim.found("mine", {**charter, "name": "Mine"})
    sim.step(30)
    assert sum(sum(h.values()) for s in sim.world.stats for h in s.transport.held_up.values())
    assert not [c for c in sim.contracts() if c.kind is ContractKind.GUARD]


@pytest.mark.parametrize("founded", ["crew", "ore_gang"])
def test_hands_stand_aside_for_a_crew_a_player_founded(founded):
    """Whichever crew comes first, the hands keep their strength for the one they are paid for."""
    sim = Simulation.from_scenario(parse_scenario(two_crews()))
    job = first_job(sim)
    sim.accept(job.id)
    supply(sim)
    sim.guard(job.id, 1)
    sim.world.institutions[founded].founder = "player:friend"
    sim.step()
    today = sim.world.stats[-1].transport
    assert today.held_up[founded][FOOD] and job.progress["kept"] == 5 == today.kept[FOOD]


def test_a_crew_that_has_broken_up_is_not_named_in_a_new_job():
    sim = Simulation.from_scenario(parse_scenario(two_crews()))
    sim.step(3)
    before = guarding._busy_crews(sim.world, FOOD)
    assert before == ["crew", "ore_gang"]
    sim.world.institutions["ore_gang"].standing = Standing.WINDING_UP
    assert guarding._busy_crews(sim.world, FOOD) == ["crew"]


def test_the_news_says_who_kept_the_crew_off():
    sim = road(hold=60, law={"watch": 0.5})
    food, ore = first_job(sim), first_job(sim, "iron_ore")
    sim.accept(food.id)
    sim.accept(ore.id)
    supply(sim)
    sim.guard(food.id, 3)
    sim.guard(ore.id, 2)
    sim.step()
    told = [e.kind for e in sim.world.institution_events if e.tick == sim.day - 1]
    assert "raid_beaten" in told and "raid_stopped" not in told


def test_a_world_that_eats_its_weapons():
    raw = load_raw(SCENARIOS / "guarded_road.toml")
    raw["professions"]["guard"]["equipment"] = "food"
    sim = Simulation.from_scenario(parse_scenario(raw))
    c = first_job(sim)
    sim.accept(c.id)
    supply(sim, food=6, weapons=0)
    assert sim.guard(c.id, 5) == 3  # three to eat and three to carry
    sim.step(4)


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
    with pytest.raises(ActionError, match="who rob the road"):
        sim.guard(c.id, 3)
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


def test_guards_who_never_stop_raiders_are_not_blamed_for_raids():
    """A mine disaster leaves guards without weapons, which makes no difference to raids in a world
    whose guards don't watch the road."""

    def blamed(watch):
        raw = load_raw(SCENARIOS / "mine_disaster.toml")
        pirates = load_raw(SCENARIOS / "pirate_road.toml")
        raw["institutions"] = pirates["institutions"]
        raw["chartering"] = {**pirates["chartering"], "watch": watch}
        raw["quests"] = {"guard": {}}
        sim = Simulation.from_scenario(parse_scenario(raw))
        sim.step(76)
        jobs = [c for c in sim.contracts() if c.kind is ContractKind.GUARD]
        assert jobs and not any(sim.audit().values())
        return {e.kind for c in jobs for e in c.provenance.chain}

    assert "equipment_shortage" in blamed(0.5)
    never = blamed(0.0)
    assert "raiding" in never and not never & {"hunger", "equipment_shortage", "shock"}

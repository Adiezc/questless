# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""Several players in one world (docs/SHARED_WORLDS.md)."""

import dataclasses
import json

import pytest

from questless import persistence, web
from questless.api import Simulation
from questless.bots import ScriptedPlayer
from questless.config import ConfigError, PlayersConfig, load_scenario, parse_scenario, to_dict
from questless.export import export
from questless.player import ActionError, apply_action
from questless.sim.entities import NEWCOMERS, PLAYER, TOWN
from questless.sim.ledger import Asset
from tests.conftest import SCENARIOS

RULES = PlayersConfig(places=12, buy_share_each=0.1)


def shared(name: str = "mine_disaster", seed: int = 1, **rules) -> Simulation:
    cfg = load_scenario(SCENARIOS / f"{name}.toml")
    cfg = dataclasses.replace(cfg, seed=seed, players=dataclasses.replace(RULES, **rules))
    return Simulation.from_scenario(cfg)


def coin(sim: Simulation, account: str) -> int:
    return sim.world.ledger.balance(account, Asset.COIN)


def with_a_job(sim: Simulation):
    sim.run_until_contract()
    return sim.contracts("open")[0]


# --- joining -------------------------------------------------------------------------------------


def test_joining_moves_coin_and_never_makes_any():
    sim = shared(places=2)
    before = sim.world.ledger.totals()
    ada = sim.join("ada")
    assert ada.player()["coin"] == sim.config.player_wallet
    assert coin(sim, NEWCOMERS) == sim.config.player_wallet
    sim.join("ben")
    with pytest.raises(ActionError, match="full"):
        sim.join("cy")
    assert sim.world.ledger.totals() == before
    assert not sim.world.ledger.has_account(PLAYER)


@pytest.mark.parametrize("bad", ["Ada", "a:b", "", "chance", 7, None])
def test_an_id_must_be_usable(bad):
    with pytest.raises(ActionError):
        shared().join(bad)


def test_an_id_joins_once_and_a_role_has_to_be_meant():
    sim = Simulation.from_scenario(
        dataclasses.replace(load_scenario(SCENARIOS / "campaign_town.toml"), players=RULES)
    )
    sim.join("ada")
    with pytest.raises(ActionError, match="already"):
        sim.join("ada")
    with pytest.raises(ActionError, match="with_role"):
        sim.join("maren")
    maren = sim.join("maren", with_role=True)
    maren.press("hard_winter", 10, "Chapter one.")
    assert sim.story()[0]["by"] == "maren"


def test_a_solo_world_has_nobody_to_name():
    sim = Simulation.from_scenario("drought")
    with pytest.raises(ActionError, match="one player"):
        sim.join("ada")
    with pytest.raises(ActionError, match="one player"):
        apply_action(sim.world, "buy", player="ada", good="food", qty=1)
    sim.buy("food", 1)
    assert "player" not in sim.world.actions[-1]
    assert all("player" not in e for e in sim.events())


# --- who may do what -----------------------------------------------------------------------------


def test_the_host_and_players_each_have_their_own_actions():
    sim = shared()
    ada = sim.join("ada")
    with pytest.raises(ActionError, match="say which player"):
        sim.buy("food", 1)
    with pytest.raises(ActionError, match="sim.seat"):
        sim.player()
    with pytest.raises(ActionError, match="only whoever runs"):
        ada.join("ben")
    with pytest.raises(ActionError, match="only whoever runs"):
        ada.shock("site_output", 0.5, 3, "Mine", site="mine")
    with pytest.raises(ActionError, match="only whoever runs"):
        ada.step()
    sim.shock("site_output", 0.5, 3, "Mine", site="mine")


def test_nobody_can_act_as_somebody_else():
    sim = Simulation.from_scenario(
        dataclasses.replace(load_scenario(SCENARIOS / "voting_town.toml"), players=RULES)
    )
    ada, ben = sim.join("ada"), sim.join("ben")
    with pytest.raises(ActionError, match="no argument"):
        ada.act("buy", good="food", qty=1, player="ben")
    p = ada.propose_rule("ada", "town.market_tax", 0.1, "For the guards.")
    with pytest.raises(ActionError, match="you are 'ben'"):
        ben.vote("ada", p, True)
    ben.act("vote", proposal=p, yes=True)  # who is voting is filled in
    assert sim.world.proposals[0].ballots == {"ben": True}
    assert sim.world.actions[-1]["args"]["by"] == "ben"


def test_a_job_belongs_to_whoever_took_it():
    sim = shared()
    ada, ben = sim.join("ada"), sim.join("ben")
    job = with_a_job(sim)
    ada.accept(job.id)
    for theirs in (ben.accept, ben.deliver, ben.abandon):
        with pytest.raises(ActionError):
            theirs(job.id)
    assert ada.player()["accepted"] == [job.id]
    assert ben.player()["accepted"] == []
    before = sim.world.state_hash()
    job.accepted_by = "player:ben"
    assert sim.world.state_hash() != before


def test_a_caravan_comes_to_whoever_ordered_it():
    sim = shared()
    ada, ben = sim.join("ada"), sim.join("ben")
    ada.caravan("food", 5)
    assert ben.player()["caravans"] == []
    sim.step(sim.config.contracts.caravan_days)
    assert ada.player()["goods"] == {"food": 5}
    assert ben.player()["goods"] == {}


def test_one_player_at_a_time_holds_a_post_and_loses_it_when_away():
    sim = shared("chartered_town", idle_post_days=7)
    ada, ben = sim.join("ada"), sim.join("ben")
    ada.take_post("court")
    with pytest.raises(ActionError, match="another player"):
        ben.take_post("court")
    assert ada.institutions()["court"]["player_has_post"]
    assert not ben.institutions()["court"]["player_has_post"]
    assert sim.institutions()["court"]["post_holder"] == "ada"
    sim.step(7)
    assert sim.institutions()["court"]["post_holder"] == "ada"
    sim.step()
    assert sim.institutions()["court"]["post_holder"] is None
    ben.take_post("court")


# --- limits --------------------------------------------------------------------------------------


def test_holding_more_jobs_is_earned_and_lost():
    sim = shared(turn_days=0, second_chance_days=5)
    ada = sim.join("ada")
    assert ada.player()["may_hold"] == 1
    sim.step(40)
    first, second = sim.contracts("open")[:2]
    ada.accept(first.id)
    with pytest.raises(ActionError, match="hold 1 of the 1"):
        ada.accept(second.id)
    ada.abandon(first.id)
    assert ada.player()["may_hold"] == 0
    with pytest.raises(ActionError, match="before day"):
        ada.accept(second.id)
    sim.step(5)
    assert ada.player()["may_hold"] == 1


def test_a_delivery_earns_a_place_and_a_lapse_takes_one():
    sim = shared(turn_days=0)
    ada = sim.join("ada")
    bot = ScriptedPlayer(ada, "importer", max_live=1)
    while ada.player()["may_hold"] < 2:
        bot.act()
        sim.step()
        assert sim.day < 120
    while not sim.contracts("open"):
        sim.step()
    job = sim.contracts("open")[0]
    ada.accept(job.id)
    sim.step(job.deadline_tick - sim.day + 1)
    assert ada.player()["may_hold"] == 1


def test_others_go_first_on_a_jobs_first_day():
    sim = shared(turn_days=20)
    ada, ben = sim.join("ada"), sim.join("ben")
    job = with_a_job(sim)
    ada.accept(job.id)
    ada.abandon(job.id)
    sim.world.players["ada"].jobs = 3  # so only the turn matters below
    new = None
    while new is None:
        new = next((sim.contract(c) for c in sim.step() if sim.contract(c).live), None)
    with pytest.raises(ActionError, match="go first"):
        ada.accept(new.id)
    ben.accept(new.id)
    ben.abandon(new.id)
    sim.step()
    assert new.live
    ada.accept(new.id)  # by the second day, anyone can


def test_everyone_shares_one_buying_limit_and_has_a_smaller_one():
    sim = shared("drought")
    bought = [sim.join(f"p{i}").buy("food", 10**6) for i in range(3)]
    assert bought[0] == bought[1] > bought[2] > 0  # 10%, 10%, then what is left of 25%
    with pytest.raises(ActionError):
        sim.join("p3").buy("food", 5)


def test_a_friends_gift_never_reaches_the_founder():
    sim = shared("chartered_town")
    ada, alt = sim.join("ada"), sim.join("alt")
    charter = {
        "name": "Ada's Bank",
        "treasury": 600,
        "staff": {"title": "teller", "seats": 1, "wage": 1},
        "deposits": {"fee_share": 0.25},
        "if_it_fails": {"grace_days": 3, "pay_first": ["savers"], "remainder": "founder"},
    }
    ada.found("ada_bank", charter)
    town = coin(sim, TOWN)
    alt.support("ada_bank", 600)
    ada.close("ada_bank")
    assert ada.player()["coin"] == 600
    assert coin(sim, TOWN) == town + 600


# --- what each of them sees ----------------------------------------------------------------------


def test_trades_are_private_and_numbering_gives_nothing_away():
    sim = shared()
    ada, ben = sim.join("ada"), sim.join("ben")
    ada.buy("food", 3)
    ben.caravan("food", 2)
    sim.step(4)
    hers, his = ada.events(), ben.events()
    assert {e["type"] for e in hers if e.get("player") == "ada"} == {
        "player.joined",
        "player.bought",
    }
    assert not [e for e in hers if e["type"].startswith("caravan")]
    assert not [e for e in his if e["type"] == "player.bought"]
    assert [e["type"] for e in his if e["type"].startswith("caravan")] == [
        "caravan.ordered",
        "caravan.arrived",
    ]
    for seen, seat in ((hers, ada), (his, ben)):
        assert [e["seq"] for e in seen] == list(range(1, len(seen) + 1))
        assert seat.event_count() == len(seen)
        assert seat.events(since=3) == seen[3:]
    assert "ada bought 3 food" in next(e["text"] for e in hers if e["type"] == "player.bought")


def test_events_name_who_finished_or_gave_back_a_job():
    sim = shared()
    ada = sim.join("ada")
    job = with_a_job(sim)
    ada.accept(job.id)
    ada.abandon(job.id)
    told = [e for e in sim.events() if e["subject"] == job.id]
    assert [(e["type"], e.get("player")) for e in told] == [
        ("contract.posted", None),
        ("contract.accepted", "ada"),
        ("contract.abandoned", "ada"),
    ]
    assert told[-1]["text"].startswith("ada gave back")


def test_players_lists_what_anyone_may_know():
    sim = shared("chartered_town")
    ada = sim.join("ada")
    ada.take_post("court")
    (seen,) = sim.players()
    assert seen["post"] == "court"
    assert "coin" not in seen
    assert "goods" not in seen


def test_records_are_kept_for_each_holder():
    sim = shared("bank_run")
    ada, ben = sim.join("ada"), sim.join("ben")
    bank = next(i for i, inst in sim.institutions().items() if "loans" in inst["duties"])
    ada.take_post(bank)
    for _ in range(6):
        for q in ada.agenda():
            ada.decide(q["id"], q["usual"]["choice"])
        sim.step()
    ada.leave_post()
    ben.take_post(bank)
    sim.step()
    assert ada.post_record(bank).decisions == sim.post_record(bank).decisions
    assert ben.post_record(bank).decisions == 0


def test_help_is_counted_for_each_player():
    sim = shared("chartered_town")
    ada, ben = sim.join("ada"), sim.join("ben")
    ada.support("bank", 30)
    ben.support("bank", 10)
    assert (ada.helped("bank"), ben.helped("bank"), sim.helped("bank")) == (30, 10, 40)
    assert ada.without_help("bank").helped_with == 30


# --- a league of twelve --------------------------------------------------------------------------


def test_twelve_players_replay_exactly_and_their_quests_verify():
    sim = Simulation.from_scenario(SCENARIOS / "shared_town.toml")
    totals = sim.world.ledger.totals()[Asset.COIN]
    bots = [ScriptedPlayer(sim.join(f"p{i}"), ("importer", "local")[i % 2]) for i in range(12)]
    for day in range(60):
        for i in range(12):
            bots[(i + day) % 12].act()
        sim.step()
    assert len({c.accepted_by for c in sim.contracts("fulfilled")}) > 6
    assert sim.world.ledger.totals()[Asset.COIN] == totals
    again = persistence.from_save(json.loads(json.dumps(persistence.to_save(sim.world))))
    assert again.state_hash() == sim.world.state_hash()
    assert Simulation(again).events() == sim.events()
    assert not any(sim.audit().values())


# --- the world file ------------------------------------------------------------------------------


def test_players_table_survives_a_save():
    cfg = load_scenario(SCENARIOS / "shared_town.toml")
    assert parse_scenario(to_dict(cfg)) == cfg


@pytest.mark.parametrize(
    "change",
    [
        {"places": 0},
        {"buy_share_each": 0},
        {"buy_share_each": 2},
        {"max_jobs": 0},
        {"turn_days": -1},
        {"plaices": 3},
    ],
)
def test_a_wrong_players_table_is_refused(change):
    data = to_dict(load_scenario(SCENARIOS / "shared_town.toml"))
    data["players"] = {**data["players"], **change}
    with pytest.raises(ConfigError):
        parse_scenario(data)


def test_a_shared_world_needs_a_shared_buying_limit():
    data = to_dict(load_scenario(SCENARIOS / "shared_town.toml"))
    del data["player"]["max_buy_share"]
    with pytest.raises(ConfigError, match="max_buy_share"):
        parse_scenario(data)


def test_tools_for_one_player_say_so(tmp_path):
    game = tmp_path / "game"
    game.mkdir()
    (game / "index.html").write_text("<head></head>")
    with pytest.raises(ConfigError, match="several players"):
        web.build(SCENARIOS / "shared_town.toml", game, tmp_path / "web")
    with pytest.raises(ConfigError, match="several players"):
        export(SCENARIOS / "shared_town.toml", tmp_path, seeds=[1], days=1, player="local")


# --- found by the review --------------------------------------------------------------------------


def _school(**changes):
    charter = {
        "name": "The Pipe",
        "treasury": 600,
        "staff": {"title": "teacher", "seats": 1, "wage": 595},
        "courses": {
            "tuition": 1,
            "days": 20,
            "skill_gain": 0.1,
            "places": 1,
            "study_share": 0.25,
        },
        "if_it_fails": {"grace_days": 3, "pay_first": ["students"], "remainder": "founder"},
    }
    return {**charter, **changes}


def _work_a_day(sim, seat):
    asked = seat.agenda()
    assert asked
    for q in asked:
        seat.decide(q["id"], "admit")
    sim.step()


def test_support_in_a_solo_world_leaves_the_hash_it_always_had():
    sim = Simulation.from_scenario(SCENARIOS / "chartered_town.toml")
    sim.step(5)
    sim.support("bank", 20)
    sim.step(15)
    # Computed before there were shared worlds.
    assert sim.world.state_hash() == (
        "24e679e88fa4768f3e3ee224afd36f046e6de83d0b2d6b6b20ff8a125b7d0215"
    )


def test_a_post_cannot_carry_a_purse_to_a_friend():
    sim = shared("chartered_town")
    ada, alt = sim.join("ada"), sim.join("alt")
    alt.found("pipe", _school())
    ada.take_post("pipe")
    before = ada.player()["coin"]
    _work_a_day(sim, ada)
    assert 0 < ada.player()["coin"] - before <= sim.world.config.town.guard_wage


def test_a_founder_gets_no_wage_from_their_own_institution():
    sim = shared("chartered_town")
    ada, alt = sim.join("ada"), sim.join("alt")
    ada.found("pipe", _school(treasury=100, staff={"title": "teacher", "seats": 1, "wage": 550}))
    alt.support("pipe", 600)
    ada.take_post("pipe")
    before = ada.player()["coin"]
    _work_a_day(sim, ada)
    assert ada.player()["coin"] <= before


@pytest.mark.parametrize("wait", [6, 40])  # closing before, and after, a rescue is paid back
def test_a_gift_does_not_repay_a_founders_own_rescue(wait):
    ends = []
    for gift in (0, 600):
        sim = shared("chartered_town")
        ada, alt = sim.join("ada"), sim.join("alt")
        charter = {
            "name": "Ada's Bank",
            "treasury": 100,
            "staff": {"title": "teller", "seats": 1, "wage": 30},
            "deposits": {"fee_share": 0.25},
            "if_it_fails": {"grace_days": 10, "pay_first": ["savers"], "remainder": "founder"},
        }
        ada.found("ada_bank", charter)
        sim.step(4)
        ada.rescue("ada_bank-1", 500)
        if gift:
            alt.support("ada_bank", gift)
        sim.step(wait)
        if sim.institutions()["ada_bank"]["standing"] == "open":
            ada.close("ada_bank")
        ends.append(ada.player()["coin"])
    assert ends[1] <= ends[0]


def test_a_flood_of_transfers_does_not_reset_the_buying_limit():
    sim = shared("drought")
    ada, ben = sim.join("ada"), sim.join("ben")
    ada.buy("food", 10**6)
    sim.world.ledger.journal.clear()  # what 50,000 small transfers would do
    with pytest.raises(ActionError):
        ada.buy("food", 1)
    ben.buy("food", 10**6)
    sim.step()
    assert ada.buy("food", 1) == 1


def test_leaving_out_decisions_does_not_make_their_holder_look_away():
    sim = shared("bank_run")
    ada = sim.join("ada")
    bank = next(i for i, inst in sim.institutions().items() if "loans" in inst["duties"])
    ada.take_post(bank)
    for _ in range(12):
        for q in ada.agenda():
            ada.decide(q["id"], q["usual"]["choice"])
        sim.step()
    ada.leave_post()
    assert ada.post_record(bank).conclusive


def test_a_seat_cannot_reach_anybody_else(tmp_path):
    sim = shared()
    ada, _ = sim.join("ada"), sim.join("ben")
    for refused in (
        lambda: ada.seat("ben"),
        lambda: ada.join("cy"),
        lambda: ada.save(tmp_path / "s.json"),
        lambda: ada.bug_report("note"),
    ):
        with pytest.raises(ActionError):
            refused()
    assert not list(tmp_path.iterdir())


def test_a_founder_is_repaid_after_the_others_who_rescued_their_bank():
    sim = shared("chartered_town")
    ada, ben = sim.join("ada"), sim.join("ben")
    charter = {
        "name": "Ada's Bank",
        "treasury": 100,
        "staff": {"title": "teller", "seats": 1, "wage": 30},
        "deposits": {"fee_share": 0.25},
        "if_it_fails": {"grace_days": 10, "pay_first": ["savers"], "remainder": "founder"},
    }
    ada.found("ada_bank", charter)
    sim.step(4)
    ada.rescue("ada_bank-1", 500)
    sim.step(12)
    appeal = next(a for a in sim.appeals("open") if a.institution == "ada_bank")
    ben.rescue(appeal.id, 600)
    ada.close("ada_bank")
    assert ben.player()["coin"] == 600

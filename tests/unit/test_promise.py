# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""The founding promise: notice, signs of life, who may take a world over, and seals."""

import dataclasses
from datetime import date

import pytest

from questless import Simulation, promise, snapshot
from questless.cli import main
from questless.config import ConfigError, load_raw, load_scenario, parse_scenario, to_dict
from questless.persistence import from_save, replay, to_save
from questless.player import ActionError
from questless.realm import Realm
from tests.conftest import SCENARIOS

LASTING = SCENARIOS / "lasting_town.toml"


def key(sim: Simulation, secret: str = "ab" * 32) -> promise.SealKey:
    return dataclasses.replace(promise.SealKey.new(sim.world), key=secret)


def world(**changes) -> Simulation:
    raw = load_raw(LASTING)
    raw["promise"] = {k: v for k, v in (raw["promise"] | changes).items() if v is not None}
    return Simulation.from_scenario(parse_scenario(raw))


def again(sim: Simulation) -> Simulation:
    return Simulation(from_save(to_save(sim.world)))


# --- the table -----------------------------------------------------------------------------------


def test_a_promise_survives_a_save_and_changes_nothing_else():
    cfg = load_scenario(LASTING)
    assert parse_scenario(to_dict(cfg)) == cfg
    assert "promise" not in to_dict(load_scenario(SCENARIOS / "shared_town.toml"))


@pytest.mark.parametrize(
    ("changes", "says"),
    [
        ({"notice_days": 1}, "from 7 to 3650"),
        ({"silence_days": 9999}, "from 7 to 3650"),
        ({"notice_days": None}, "notice_days"),
        ({"licence": None}, "licence"),
        ({"licence": "  "}, "expected some text"),
        ({"copies": "nobody"}, "copies"),
        ({"successors": []}, "nobody would have a copy"),
        ({"successors": [], "copies": "players", "anyone_may_continue": False}, "nobody could"),
        ({"successors": ["mira", "mira"]}, "twice"),
        ({"keeps_name": "yes"}, "true or false"),
        ({"forever": True}, "forever"),
    ],
)
def test_an_empty_promise_is_refused(changes, says):
    with pytest.raises(ConfigError, match=says):
        world(**changes)


def test_players_can_only_be_given_power_they_have_a_way_to_use():
    raw = load_raw(SCENARIOS / "baseline.toml")
    raw["promise"] = load_raw(LASTING)["promise"]
    with pytest.raises(ConfigError, match="how they vote"):
        parse_scenario(raw)
    raw["promise"]["power_passes_to"] = "keeper"
    assert parse_scenario(raw).promise is not None


def test_a_town_in_a_realm_makes_no_promise_of_its_own():
    raw = load_raw(LASTING)
    del raw["players"]
    from questless.realm import parse_realm

    data = {
        "realm": {"name": "R", "seed": 1, "days": 5},
        "towns": {"a": {"world": raw}, "b": {"world": load_raw(SCENARIOS / "baseline.toml")}},
        "routes": [{"between": ["a", "b"], "days": 2}],
    }
    with pytest.raises(ConfigError, match="belongs in the realm file"):
        Realm(parse_realm(data))


# --- the end, and silence ------------------------------------------------------------------------


def test_the_end_needs_notice_and_never_comes_sooner():
    sim = world()
    with pytest.raises(ActionError, match="2032-04-01 at the soonest"):
        sim.act("announce_end", last="2032-03-31", why="Money.", today="2032-01-02")
    assert sim.world.standing.ending is None and not sim.world.actions
    sim.act("announce_end", last="2032-04-01", why="Money.", today="2032-01-02")
    with pytest.raises(ActionError, match="sooner"):
        sim.act("announce_end", last="2032-03-31", why="Money.", today="2032-01-02")
    sim.act("announce_end", last="2032-05-01", why="A month more.", today="2032-03-30")
    sim.act("call_off_end", today="2032-04-02")
    with pytest.raises(ActionError, match="at the soonest"):  # called off, so notice starts again
        sim.act("announce_end", last="2032-05-01", why="Money.", today="2032-04-02")
    with pytest.raises(ActionError, match="no end"):
        sim.act("call_off_end", today="2032-04-02")
    assert again(sim).world.standing == sim.world.standing
    types = [e["type"] for e in sim.events() if e["type"].startswith("world.")]
    assert types == ["world.closing", "world.closing", "world.stays"]
    assert again(sim).events() == sim.events()


@pytest.mark.parametrize("day", ["2032-2-1", "2032-02-30", "20320201", "soon", 7, None])
def test_a_date_must_be_a_date(day):
    with pytest.raises(ActionError):
        world().act("check_in", today=day)


def test_a_world_without_a_promise_has_none_of_it():
    sim = Simulation.from_scenario("shared_town")
    with pytest.raises(ActionError, match="no promise"):
        sim.act("check_in", today="2032-01-01")
    assert sim.promise() == {"promise": None, "text": [promise.NO_PROMISE]}
    assert not promise.may_copy(sim.world, "ada", date(2032, 1, 1))


def test_only_whoever_runs_it_can_do_any_of_this():
    sim = world()
    ada = sim.join("ada")
    for action in promise.ACTIONS:
        with pytest.raises(ActionError, match="only whoever runs"):
            ada.act(action, today="2032-01-01")


def test_who_may_take_a_copy():
    sim, day = world(), date(2032, 1, 20)
    sim.act("check_in", today="2032-01-01")

    def may(who, on=day):
        return promise.may_copy(sim.world, who, on)

    assert may(None) and may("mira") and not may("ada")
    assert not may("ada", date(2032, 2, 14)) and may("ada", date(2032, 2, 15))  # 45 days silent
    sim.act("announce_end", last="2032-05-01", why="Money.", today="2032-01-20")
    assert may("ada")
    sim = world(copies="players")
    sim.act("check_in", today="2032-01-01")
    assert may("ada")


def test_setting_the_clock_back_does_not_eat_up_the_notice():
    sim = world()
    sim.act("check_in", today="2032-01-01")
    sim.act("check_in", today="2031-01-01")
    with pytest.raises(ActionError, match="2032-03-31 at the soonest"):
        sim.act("announce_end", last="2031-04-01", why="Now.", today="2031-01-01")


def test_a_wrong_clock_grants_nothing():
    """A copy can't be taken back, so a server that starts with the wrong date mustn't give any."""
    sim = world()
    sim.act("check_in", today="2032-01-01")
    for day in (date(2031, 1, 1), date(1970, 1, 1)):
        assert not promise.may_copy(sim.world, "ada", day)
        assert "Check the clock" in promise.still_kept(sim.world, day)
        assert not promise.public(sim.world, day)["may_be_carried_on"]
    sim.act("check_in", today="9999-12-20")
    assert "9999" in promise.still_kept(sim.world, date(9999, 12, 21))
    sim.act("check_in", today="2032-06-02")  # put right
    assert promise.gone_silent(sim.world, date(2032, 8, 3))


def test_a_trusted_clock_still_waits_for_an_announced_end():
    def take(sim, today):
        sim.act("hand_over", keeper="mira", why="Gone", today=today, trust_clock=True)

    sim = world()
    sim.act("check_in", today="2032-01-01")
    sim.act("announce_end", last="2032-12-01", why="Money", today="2032-01-01")
    sim.act("check_in", today="2099-01-01")
    with pytest.raises(ActionError, match="until 2032-12-01"):
        take(sim, "2032-06-01")
    take(sim, "2032-12-02")
    assert sim.world.standing.latest == "2032-12-02"
    sim = world()  # an end that was announced on a wrong date doesn't lock everybody out
    sim.act("announce_end", last="2100-01-01", why="Money", today="2099-01-01")
    take(sim, "2032-06-01")


def test_the_last_day_is_still_the_keepers():
    sim = world()
    sim.act("announce_end", last="2032-04-01", why="Money.", today="2032-01-02")
    assert sim.world.standing.last_sign == "2032-01-02"  # saying so is a sign of life
    sim.act("check_in", today="2032-03-31")
    assert "from 2032-04-02" in promise.still_kept(sim.world, date(2032, 4, 1))
    assert promise.still_kept(sim.world, date(2032, 4, 2)) is None


# --- taking it over ------------------------------------------------------------------------------


def test_nobody_takes_over_a_world_that_is_kept():
    sim = world()
    take = {"keeper": "mira", "why": "It closed."}
    sim.act("check_in", today="2032-01-01")
    with pytest.raises(ActionError, match="from 2032-02-15"):
        sim.act("hand_over", today="2032-02-14", **take)
    sim.act("announce_end", last="2032-05-01", why="Money.", today="2032-01-20")
    with pytest.raises(ActionError, match="until 2032-05-01"):
        sim.act("hand_over", today="2032-02-01", **take)
    assert not sim.world.standing.keepers
    sim.act("hand_over", today="2032-05-02", **take)
    assert sim.world.standing.keepers[0].who == "mira"
    assert sim.world.standing.ending is None  # it goes on
    with pytest.raises(ActionError, match="sign of life on 2032-05-02"):  # the next one waits too
        sim.act("hand_over", today="2032-05-03", keeper="ben", why="Me too.")
    assert sim.promise(date(2032, 5, 3))["text"][0].startswith("mira promises")


def test_silence_is_enough_and_so_is_agreement():
    sim = world()
    sim.act("check_in", today="2032-01-01")
    sim.act("hand_over", keeper="ben", why="Agreed.", today="2032-01-02", agreed=True)
    sim.act("hand_over", keeper="zoe", why="Ben is gone.", today="2032-02-16")
    assert [k.who for k in sim.world.standing.keepers] == ["ben", "zoe"]


def test_only_successors_where_the_promise_says_so():
    sim = world(anyone_may_continue=False)
    with pytest.raises(ActionError, match="only mira"):
        sim.act("hand_over", keeper="ben", why="Me.", today="2032-01-02", agreed=True)
    sim.act("hand_over", keeper="mira", why="Me.", today="2032-01-02", agreed=True)


def test_the_studio_loses_its_power_and_the_players_gain_it():
    sim = world()
    sim.press("hard_winter", 10, "The studio's idea.", by="harbour_games")
    sim.step(2)
    sim.act("hand_over", keeper="mira", why="It closed.", today="2032-01-02")
    for who in ("harbour_games", "mira"):
        with pytest.raises(ActionError, match="can't start a pressure"):
            sim.press("good_harvest", 10, "Mine.", by=who)
    assert sim.world.original.steering.studio is not None  # what it began with is kept
    seats = [sim.join(p) for p in ("ada", "ben", "zed")]
    asked = seats[0].propose("ada", "good_harvest", 10, "We need one.")
    for seat, name in zip(seats, ("ada", "ben", "zed"), strict=True):
        seat.vote(name, asked, True)
    sim.step(5)
    assert [p.how for p in sim.world.pressures] == ["studio", "vote"]
    assert again(sim).world.state_hash() == sim.world.state_hash()
    assert sim.story_effect()["without"]  # what-if replays still work across a handover


def test_or_the_new_keeper_takes_the_studios_place():
    sim = world(power_passes_to="keeper")
    sim.act("hand_over", keeper="mira", why="It closed.", today="2032-01-02")
    with pytest.raises(ActionError):
        sim.press("hard_winter", 10, "The studio's idea.", by="harbour_games")
    sim.press("hard_winter", 10, "Mine.", by="mira")


def test_votes_that_changed_rules_still_hold_after_a_handover():
    sim = world()
    seats = {p: sim.join(p) for p in ("ada", "ben", "zed")}
    asked = seats["ada"].propose_rule("ada", "town.market_tax", 0.1, "For the walls.")
    for name, seat in seats.items():
        seat.vote(name, asked, True)
    sim.step(5)
    sim.act("hand_over", keeper="mira", why="It closed.", today="2032-01-02")
    assert sim.config.town.market_tax == 0.1
    sim.step(2)
    assert again(sim).config == sim.config


def test_a_successors_id_is_not_given_away():
    sim = world()
    with pytest.raises(ActionError, match="with_role"):
        sim.join("mira")
    sim.join("mira", with_role=True)


def test_a_game_master_goes_and_the_vote_opens_early():
    raw = load_raw(LASTING)
    raw["steering"] |= {"campaign": {"game_masters": ["gm"], "dice": "pass_or_fail"}}
    raw["steering"]["vote"]["first_day"] = 100
    sim = Simulation.from_scenario(parse_scenario(raw))
    ada = sim.join("ada")
    with pytest.raises(ActionError, match="today"):
        ada.propose("ada", "good_harvest", 10, "Please.")
    sim.press("hard_winter", 10, "Mine.", by="gm")
    sim.act("hand_over", keeper="mira", why="It closed.", today="2032-01-02")
    with pytest.raises(ActionError, match="can't start"):
        sim.press("good_harvest", 10, "Mine.", by="gm")
    ada.propose("ada", "good_harvest", 10, "Please.")


def test_a_snapshot_keeps_how_the_promise_stands(tmp_path):
    sim = world()
    sim.act("announce_end", last="2032-04-01", why="Money.", today="2032-01-02")
    sim.act("hand_over", keeper="mira", why="Agreed.", today="2032-01-03", agreed=True)
    sim.act("announce_end", last="2032-06-01", why="Money.", today="2032-01-04")
    sim.step(2)
    save = sim.save(tmp_path / "s.json", quick=True)
    found = snapshot.read(save, to_save(sim.world))
    assert found is not None and found[0].standing == sim.world.standing


# --- seals ---------------------------------------------------------------------------------------


def played(buys: int = 3) -> Simulation:
    sim = world()
    ada = sim.join("ada")
    sim.step(3)
    ada.buy("food", buys)
    sim.step(3)
    return sim


def test_a_seal_fits_its_own_history_only():
    sim = played()
    k = key(sim)
    early, late = (promise.seal(sim.world, day, k) for day in (3, 5))
    sim.step(4)
    later = again(sim).world
    assert promise.seal_matches(later, early, k) and promise.seal_matches(later, late, k)
    other = played(buys=2).world  # somebody rewrote one private purchase
    assert promise.seal_matches(other, early, k)  # which was after this one
    assert not promise.seal_matches(other, late, k)
    assert not promise.seal_matches(later, late, key(sim, "cd" * 32))


@pytest.mark.parametrize(
    ("table", "changes"),
    [
        ("promise", {"notice_days": 7}),
        ("player", {"wallet": 9000}),
        ("scenario", {"name": "Another Town"}),
        ("players", {"places": 2}),
        ("steering", {"studio": {"who": ["evil_corp"]}}),
        ("steering", {"anyone": {"wait_days": 1}}),
    ],
)
def test_a_seal_notices_every_changed_rule(table, changes):
    sim = played()
    k = key(sim)
    sealed = promise.seal(sim.world, 5, k)
    raw = to_save(sim.world)
    raw["scenario"][table] |= changes
    other = replay(parse_scenario(raw["scenario"]), raw["actions"], raw["tick"])
    assert not promise.seal_matches(other, sealed, k)  # with the true rules alongside
    swapped = dataclasses.replace(k, founding=to_dict(other.original))
    assert not promise.seal_matches(other, sealed, swapped)  # or with the changed ones


def test_a_seal_outlives_an_engine_that_writes_rules_differently():
    sim = played()
    k = key(sim)
    del k.founding["mobility"]  # as if an older engine had never heard of it
    assert k.fits(sim.world) and promise.seal_matches(sim.world, promise.seal(sim.world, 5, k), k)


def test_what_happens_today_is_not_sealed_yet():
    sim = played()
    before = promise.seal(sim.world, sim.day, key(sim))
    sim.seat("ada").buy("food", 1)
    assert promise.seal(sim.world, sim.day, key(sim)) == before


@pytest.mark.parametrize("bad", ["", "3", "3:xyz", f"x:{'a' * 40}", f"99:{'a' * 40}"])
def test_nonsense_is_not_a_seal(bad):
    sim = played()
    with pytest.raises(ValueError):
        promise.seal_matches(sim.world, bad, key(sim))


# --- in words ------------------------------------------------------------------------------------


def test_the_promise_in_words(capsys):
    assert main(["promise", "lasting_town"]) == 0
    text = capsys.readouterr().out
    for part in ("90 days", "45 days", "mira", "private trades and votes", "CC-BY-4.0"):
        assert part in text
    assert main(["promise", "baseline"]) == 0
    assert "no promise" in capsys.readouterr().out
    assert main(["promise", "nowhere"]) == 2


def test_a_changed_promise_has_another_id():
    ids = {sim.promise()["id"] for sim in (world(), world(), world(notice_days=30))}
    assert len(ids) == 2

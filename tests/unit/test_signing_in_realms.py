# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""Signing what you do in a world of several towns: one key for all of them and for the road."""

import json

import pytest

from questless import persistence, signing
from questless.bundled import find_realm
from questless.player import ActionError
from questless.realm import Realm
from tests.unit.test_server import serving
from tests.unit.test_shared_server import HOST, Table
from tests.unit.test_signing import FRESH, OTHER, PUBLIC, RFC, SECRET

AGAIN = "fedcba9876543210" * 2


def realm(name="shared_valleys", lock=True):
    made = Realm.from_file(find_realm(name))
    if made.config.promise is not None:
        made.act("check_in", today="2032-01-01")
    for p in ("ada", "ben"):
        made.join(p)
    if lock:
        made.seat("ada").sign_with(PUBLIC, FRESH)
    return made


def signed(r, action, secret=SECRET, player="ada", day=None, chain=None, **args):
    chain = r.people[player].chain if chain is None else chain
    text = signing.write(player, r.day if day is None else day, chain, action, args)
    return signing.sealed(secret, text)


def unchanged(r, refused, match):
    before = r.state_hash(), len(r.actions), r.people["ada"].chain
    with pytest.raises(ActionError, match=match):
        refused()
    assert (r.state_hash(), len(r.actions), r.people["ada"].chain) == before


def travelled():
    """Ada buys in one town, walks to the next with some of it, and trades there."""
    r = realm()
    ada = r.seat("ada")
    ada.act_signed(signed(r, "buy", good="food", qty=5))
    arrives = ada.act_signed(signed(r, "travel", to="stonepit", goods={"food": 3}))
    r.step(arrives - r.day)
    ada.act_signed(signed(r, "buy", good="food", qty=1))
    return r


def test_one_key_counts_in_every_town_and_on_the_way():
    r = travelled()
    assert r.seat("ada").here == "stonepit"
    assert sum("signed" in a for a in r.actions) == 3
    here = r.seat("ada").town()
    assert here._signing() == {"public": PUBLIC, "chain": r.people["ada"].chain}
    assert {p["id"]: p["signs"] for p in r.town("harrow").players()} == {"ada": True, "ben": False}
    assert r.player("ada")["signing"] == here._signing() and r.player("ben")["signing"] is None


def test_nobody_else_can_act_as_them():
    r = realm()
    ada, town = r.seat("ada"), r.town("harrow")
    right = signed(r, "buy", good="food", qty=1)
    unchanged(r, lambda: ada.town().act("buy", good="food", qty=1), "nothing else counts")
    unchanged(r, lambda: town._act("ada", "buy", {"good": "food", "qty": 1}), "nothing else")
    unchanged(r, lambda: ada.travel("stonepit"), "nothing else counts")
    unchanged(r, lambda: r.travel("stonepit", player="ada"), "nothing else counts")
    unchanged(r, lambda: ada.sign_with(RFC[1][1], AGAIN), "nothing else counts")
    unchanged(r, lambda: r.seat("ben").act_signed(right), "key to sign with")
    wrong = signed(r, "buy", secret=OTHER, good="food", qty=1)
    unchanged(r, lambda: ada.act_signed(wrong), "signature")
    later = signed(r, "buy", day=1, good="food", qty=1)
    unchanged(r, lambda: ada.act_signed(later), "signed for day 1")
    unchanged(r, lambda: town._act("ada", "buy", {"good": "food", "qty": 2}, right), "else")
    unchanged(r, lambda: town._act(None, "buy", {"good": "food", "qty": 1}, right), "only a player")
    ada.act_signed(right)
    unchanged(r, lambda: ada.act_signed(right), "chain")


def test_a_journey_is_the_one_they_signed():
    r = realm()
    ada = r.seat("ada")
    ada.act_signed(signed(r, "buy", good="food", qty=3))
    go = signed(r, "travel", to="stonepit", goods={"food": 2}, coin=50)
    for args in (
        ("anvil", {"food": 2}, 50),
        ("stonepit", {"food": 3}, 50),
        ("stonepit", None, 50),
        ("stonepit", {"food": 2}, 49),
        ("stonepit", {"food": 2}, None),
    ):
        unchanged(r, lambda args=args: r.travel(*args, player="ada", signed=go), "something else")
    odd = signed(r, "travel", to="stonepit", player="ben")
    unchanged(r, lambda: ada.act_signed(odd), "something else")
    more = signed(r, "travel", to="stonepit", how="fast")
    unchanged(r, lambda: ada.act_signed(more), "travel takes")
    unchanged(r, lambda: r.travel("stonepit", player="ada", signed=more), "something else")
    ada.act_signed(go)
    unchanged(r, lambda: ada.act_signed(go), "on the road")


@pytest.mark.parametrize("args", [{}, {"goods": None}, {"goods": {}, "coin": None}])
def test_what_is_left_out_of_a_journey_may_be_written_or_not(args):
    r = realm()
    r.seat("ada").act_signed(signed(r, "travel", to="stonepit", **args))
    assert Realm.from_save(r.to_save()).state_hash() == r.state_hash()


def test_a_key_can_be_changed_on_the_road_and_never_starts_again():
    r = realm()
    ada, (_, new, *_rest) = r.seat("ada"), RFC[1]
    ada.act_signed(signed(r, "travel", to="stonepit"))
    again = signed(r, "sign_with", public=new, fresh=FRESH)
    unchanged(r, lambda: ada.act_signed(again), "used before")
    ada.act_signed(signed(r, "sign_with", public=new, fresh=AGAIN))
    old = signed(r, "sign_with", public=PUBLIC, fresh="ab" * 16)
    unchanged(r, lambda: ada.act_signed(old), "signature")
    unchanged(r, lambda: r.seat("ben").sign_with(PUBLIC, FRESH), "used before")
    assert Realm.from_save(r.to_save()).people["ada"].public == new


def test_a_lost_key_is_given_up_in_the_open():
    r = realm()
    r.follow()
    for who in ("ben", "zoe", None, ["ada"]):
        with pytest.raises(ActionError):
            r.act("unlock", who=who, why="they lost it")
    for why in ("", 3, None, "x" * 5000):
        unchanged(r, lambda why=why: r.act("unlock", who="ada", why=why), "why")
    unchanged(r, lambda: r.town("harrow").act("unlock", who="ada", why="lost"), "whole realm")
    unchanged(
        r, lambda: r.seat("ada").act_signed(signed(r, "unlock", who="ada", why="x")), "run|host"
    )
    r.act("unlock", who="ada", why="they lost it")
    r.seat("ada").town().act("buy", good="food", qty=1)
    for who in (None, "ben"):
        told = [e for e in r.events(player=who) if e["type"] in ("player.signs", "player.unlocked")]
        assert [(e["type"], e["town"]) for e in told] == [
            ("player.signs", None),
            ("player.unlocked", None),
        ]
        assert "they lost it" in told[1]["text"]
    again = Realm.from_save(r.to_save())
    assert again.events() == r.events()


def test_whoever_runs_it_cannot_vote_for_them():
    r = realm()
    town = r.town("harrow")
    for name in ("ada", " ada", "ada "):
        unchanged(r, lambda name=name: town.act("vote", by=name, motion="m", choice="yes"), "signs")


def test_signatures_are_checked_again_whenever_it_is_opened(tmp_path):
    r = travelled()
    data = r.to_save()
    assert Realm.from_save(data).state_hash() == r.state_hash()
    r.save(tmp_path / "r.json")
    assert Realm.load(tmp_path / "r.json").people == r.people

    def edited(change):
        signing._seen.clear()
        copy = json.loads(json.dumps(data))
        mine = [a for a in copy["actions"] if "signed" in a]
        change(copy["actions"], mine)
        with pytest.raises((ActionError, persistence.ReplayMismatch, ValueError)):
            Realm.from_save(copy)

    edited(lambda all_, mine: mine[0].pop("signed"))
    edited(lambda all_, mine: mine[0]["args"].update(qty=4))
    edited(lambda all_, mine: mine[1].pop("signed"))
    edited(lambda all_, mine: mine[1]["args"].update(coin=1))
    edited(lambda all_, mine: all_.remove(mine[0]))
    edited(lambda all_, mine: all_.remove(mine[2]))


def test_a_quick_copy_keeps_the_keys(tmp_path):
    r = travelled()
    path = tmp_path / "r.json"
    r.save(path)
    r.save_snapshot(path)
    quick = Realm.load(path, quick=True)
    assert quick.people["ada"].public == PUBLIC
    assert quick.people["ada"].chain == r.people["ada"].chain
    unchanged(quick, lambda: quick.seat("ada").town().act("buy", good="food", qty=1), "nothing")
    quick.seat("ada").act_signed(signed(quick, "buy", good="food", qty=1))
    assert Realm.from_save(quick.to_save()).state_hash() == quick.state_hash()


def test_after_a_handover_signatures_differ():
    r = realm("lasting_valleys")
    before = signed(r, "buy", good="food", qty=1)
    original = Realm.from_save(r.to_save())
    r.act("hand_over", keeper="ben", why="Agreed.", today="2032-01-02", agreed=True)
    unchanged(r, lambda: r.seat("ada").act_signed(before), "chain")
    original.seat("ada").act_signed(before)
    r.seat("ada").act_signed(signed(r, "buy", good="food", qty=1))
    assert Realm.from_save(r.to_save()).state_hash() == r.state_hash()


def test_nothing_changes_for_those_who_do_not_sign():
    r = realm(lock=False)
    r.seat("ada").travel("stonepit")
    assert not any("signed" in a for a in r.actions)
    assert all(p.public is None and p.chain == "" for p in r.people.values())


def test_a_name_is_looked_up_as_before():
    """Saves from before signing have to open still, odd names and all."""
    r = Realm.from_file(find_realm("shared_valleys"))
    r.join("ada")
    r.seat("ada").travel("stonepit")
    for by, why in ((" ada", "votes|steer"), ("ada", "on the road")):
        with pytest.raises(ActionError, match=why):
            r.town("harrow").act("vote", by=by, proposal="P-0001", yes=True)


# --- over HTTP ----------------------------------------------------------------------------------


@pytest.fixture
def table():
    with serving("shared_valleys", token=HOST) as client:
        yield Table(client)


def test_signing_shows_that_somebody_is_busy(table):
    table.post("ada", "/v1/ready")
    players = table.get("ada", "/v1/realm")[1]["players"]
    assert players[0] == {"id": "ada", "ready": True}
    table.act("ada", "sign_with", public=PUBLIC, fresh=FRESH)
    assert table.get("ada", "/v1/realm")[1]["players"][0]["ready"] is False


def test_over_http_with_one_player():
    with serving("three_valleys") as client:
        said = {"action": "sign_with", "args": {"public": PUBLIC, "fresh": FRESH}}
        status, body = client.post("/v1/actions", said)
        assert status == 409 and "one player" in body["error"]["message"]


def test_over_http(table):
    name = table.get("ada", "/v1/realm")[1]["name"]
    status, said = table.act("ada", "sign_with", public=PUBLIC, fresh=FRESH)
    chain = signing.first_link(name, "ada", PUBLIC, FRESH)
    assert status == 200 and said["player"]["signing"] == {"public": PUBLIC, "chain": chain}
    buy = {"action": "buy", "args": {"good": "food", "qty": 1}}
    for path in ("/v1/actions", "/v1/actions?town=harrow"):
        assert table.post("ada", path, buy)[0] == 409
    assert table.post("host", "/v1/actions?as=ada", buy)[0] == 409
    for who, path in (("ada", "/v1/travel"), ("host", "/v1/travel?as=ada")):
        assert table.post(who, path, {"to": "stonepit"})[0] == 409

    day = said["day"]

    def envelope(action, **args):
        text = signing.write("ada", day, chain, action, args)
        return {"signed": signing.sealed(SECRET, text)}

    first = envelope("buy", good="food", qty=2)
    assert table.post("ben", "/v1/actions", first)[0] == 403
    status, done = table.post("ada", "/v1/actions", first)
    assert status == 200 and done["player"]["goods"] == {"food": 2}
    chain = signing.next_link(first["signed"]["text"])
    assert table.get("ada", "/v1/player")[1]["signing"]["chain"] == chain
    for bad in ({}, {"to": 3}, {"to": "nowhere"}, {"to": "stonepit", "x": 1}):
        assert table.post("ada", "/v1/actions", envelope("travel", **bad))[0] in (400, 404, 409)
    go = envelope("travel", to="stonepit", goods={"food": 1})
    status, left = table.post("ada", "/v1/actions", go)
    assert status == 200 and left["journey"]["to"] == "stonepit"
    chain = signing.next_link(go["signed"]["text"])
    assert left["journey"]["signing"]["chain"] == chain
    other = envelope("sign_with", public=RFC[1][1], fresh=AGAIN)
    assert table.post("ada", "/v1/actions", other)[0] == 200  # on the road
    assert table.post("ada", "/v1/ready")[0] == 200

    unlock = {"action": "unlock", "args": {"who": "ada", "why": "they lost it"}}
    assert table.post("ben", "/v1/actions", unlock)[0] == 403
    assert table.post("host", "/v1/actions", {"action": "unlock", "args": {}})[0] == 400
    assert table.post("host", "/v1/actions", {"action": "unlock", "args": []})[0] == 400
    assert table.post("host", "/v1/actions", {**unlock, "args": {"who": 1, "why": "x"}})[0] in (
        400,
        409,
    )
    assert table.post("host", "/v1/actions", unlock)[0] == 200
    assert table.get("ada", "/v1/realm")[1]["journey"]["signing"] is None

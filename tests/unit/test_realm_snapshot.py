# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""Realms that open fast, and that get far towns ready beforehand (docs/REALMS.md)."""

import json
import time

import pytest

from questless import Realm, persistence, snapshot
from questless.bundled import realms
from questless.realm import load_realm, parse_realm, realm_dict
from questless.server import SNAPSHOT_FROM, RealmGame, Server


@pytest.fixture(scope="module")
def data():
    """A small country whose far towns soon fall asleep, for three players."""
    out = realm_dict(load_realm(realms()["open_country"]))
    out["wilds"] |= {"towns": 30}
    return out | {
        "quiet": {"after": 31, "near": 1, "asleep": 34},
        "players": {"places": 3, "buy_share_each": 0.1},
    }


@pytest.fixture
def replays(monkeypatch):
    """How often a whole save has been played again."""
    seen = []
    real = Realm.from_save.__func__

    def from_save(cls, *args, **kwargs):
        seen.append(1)
        return real(cls, *args, **kwargs)

    monkeypatch.setattr(Realm, "from_save", classmethod(from_save))
    return seen


def wild(realm, been=()):
    """A town of the wilds beside Ada's."""
    here = realm.people["ada"].here
    return min(({r.other(here) for r in realm._routes_of(here)} & realm.config.wild) - set(been))


def played(data):
    """Ada goes two towns into the wilds and comes back. What she left behind falls asleep."""
    realm = Realm(parse_realm(data))
    realm.follow()
    realm.join("ada"), realm.join("ben")
    path = ["harrow"]
    for _ in range(2):
        path.append(wild(realm, path))
        go(realm, path[-1])
    realm.seat("ada").town().buy("food", 1)
    for town_id in reversed(path[:-1]):
        go(realm, town_id)
    realm.step(40)
    assert realm.asleep and realm.on_the_road
    return realm, path


def go(realm, to):
    realm.step(realm.travel(to, player="ada") - realm.day)


def same(a, b):
    return (
        a.state_hash() == b.state_hash()
        and a.events() == b.events()
        and a.summary() == b.summary()
        and (a.slept, a.near, a.asleep, list(a.towns)) == (b.slept, b.near, b.asleep, list(b.towns))
    )


def test_it_opens_without_a_replay_and_carries_on_the_same(data, tmp_path, replays):
    realm, path = played(data)
    realm.travel(path[1], player="ada")  # on the road
    save = realm.save(tmp_path / "r.json", quick=True)
    again = Realm.load(save, quick=True)
    assert same(realm, again) and not replays
    for r in (realm, again):
        r.step(4)
        go(r, path[2])
        assert r.seat("ada").player()["with_you"]["food"] == 1
        r.step(40)
    assert same(realm, again) and not replays
    assert again.to_save() == realm.to_save()
    assert realm.slept  # not in the state's hash, so a lost one would go unnoticed
    assert same(Realm.load(realm.save(save, quick=True), quick=True), realm) and not replays
    assert again.town("harrow").world.actions == realm.town("harrow").world.actions


def test_only_what_came_after_the_copy_is_played(data, tmp_path, replays):
    realm, _ = played(data)
    save = tmp_path / "r.json"
    realm.save(save, quick=True)
    realm.seat("ben").town().buy("food", 1)
    realm.step(3)
    realm.save(save)
    assert same(Realm.load(save, quick=True), realm) and not replays


def test_writing_a_copy_changes_nothing(data, tmp_path):
    realm, _ = played(data)
    before, kept = realm.state_hash(), len(realm.town("harrow").world.ledger.journal)
    realm.save(tmp_path / "r.json", quick=True)
    assert realm.state_hash() == before
    assert kept and len(realm.town("harrow").world.ledger.journal) == kept


def test_a_copy_that_does_not_fit_is_ignored(data, tmp_path, replays):
    realm, _ = played(data)
    save = realm.save(tmp_path / "r.json", quick=True)
    copy = snapshot.beside(save)
    good = copy.read_bytes()
    first, body = good.split(b"\n", 1)
    header = json.loads(first)
    wrong = {
        "damaged": first + b"\n" + body[:-9],
        "another realm's": json.dumps(header | {"scenario": "0"}).encode() + b"\n" + body,
        "another state": json.dumps(header | {"state_hash": "0"}).encode() + b"\n" + body,
        "another engine's": json.dumps(header | {"code": "0"}).encode() + b"\n" + body,
    }
    for number, blob in enumerate(wrong.values(), 1):
        copy.write_bytes(blob)
        assert Realm.load(save, quick=True).state_hash() == realm.state_hash()
        assert len(replays) == number
    copy.write_bytes(good)
    replays.clear()
    Realm.load(save)
    assert replays, "opening a save the sure way never reads the copy"


def test_events_followed_late_go_into_the_copy(data, tmp_path, replays):
    followed, _ = played(data)
    late = Realm.from_save(followed.to_save())
    save = late.save(tmp_path / "r.json", quick=True)
    replays.clear()
    again = Realm.load(save, quick=True)
    assert same(again, followed)
    for town_id in again.towns:
        assert again.town(town_id).events() == followed.town(town_id).events()
    assert not replays


def test_a_server_keeps_a_copy_and_opens_from_it(data, tmp_path, replays):
    save = tmp_path / "r.json"
    game = RealmGame(parse_realm(data), save=save)
    game.step(SNAPSHOT_FROM)
    assert snapshot.beside(save).exists()
    game.step(5)
    left = game.realm
    game.close()
    replays.clear()
    again = RealmGame(None, save=save)
    assert same(again.realm, left) and not replays
    assert persistence.read_save(save)["tick"] == SNAPSHOT_FROM + 5


def test_working_ahead_changes_nothing_but_the_wait(data):
    slow, fast = (Realm(parse_realm(data)) for _ in range(2))
    fast.follow()
    ready = []
    for realm in (slow, fast):
        realm.join("ada")
        path = ["harrow"]
        realm.step(60)
        for _ in range(3):
            if realm is fast:
                before = realm.state_hash(), realm.events(), realm.known(), set(realm.towns)
                while realm.work_ahead():
                    pass
                assert before == (
                    realm.state_hash(),
                    realm.events(),
                    realm.known(),
                    set(realm.towns),
                )
                ready.append({t: p.day for t, p in realm._drafts.items()})
                assert all(day == realm.day - 30 for day in ready[-1].values())
            path.append(wild(realm, path))
            realm.travel(path[-1], player="ada")
            realm.step()
            if realm is fast:
                assert not ready[-1].keys() & realm._drafts.keys() & realm.towns.keys()
            while realm.people["ada"].here is None:
                realm.step()
    assert any(ready)
    assert same(slow, fast)


def test_half_finished_work_ahead_is_used_or_dropped(data):
    slow, fast = (Realm(parse_realm(data)) for _ in range(2))
    for realm in (slow, fast):
        realm.join("ada")
        realm.step(60)
        go(realm, wild(realm))
        if realm is fast:
            assert all(realm.work_ahead() for _ in range(3)) and realm._drafts
        go(realm, "harrow")
        if realm is fast:
            realm.work_ahead()
    assert same(slow, fast)
    near = {r.other(t) for t in fast._around(1) for r in fast._routes_of(t)}
    assert fast._drafts.keys() <= near - fast.towns.keys()


def test_nothing_to_do_ahead_without_wilds_or_days(data):
    assert not Realm(parse_realm(data)).work_ahead()
    realm = Realm.from_file("long_road")
    realm.step(40)
    assert not realm.work_ahead()


def test_a_server_works_ahead_by_itself(data):
    game = RealmGame(parse_realm(data))
    game.realm.join("ada")
    game.step(40)
    before = game.realm.state_hash()
    server = Server(game, port=0)
    try:
        until = time.monotonic() + 30
        while not game.realm._drafts and time.monotonic() < until:
            time.sleep(0.05)
        assert game.realm._drafts
    finally:
        server.server_close()
    with game.lock:
        assert game.realm.state_hash() == before


@pytest.mark.parametrize("wrong", [MemoryError, KeyboardInterrupt])
def test_work_ahead_that_was_cut_off_is_never_used(data, monkeypatch, wrong):
    slow, fast = (Realm(parse_realm(data)) for _ in range(2))
    for realm in (slow, fast):
        realm.join("ada")
        realm.step(60)
    fast.work_ahead()
    past = next(iter(fast._drafts.values()))
    left = [200]
    real = past.world.ledger.transfer

    def transfer(*args, **kwargs):
        left[0] -= 1
        if not left[0]:
            raise wrong
        return real(*args, **kwargs)

    monkeypatch.setattr(past.world.ledger, "transfer", transfer)
    with pytest.raises(wrong):
        while fast.work_ahead():
            pass
    monkeypatch.undo()
    assert past not in fast._drafts.values()
    for realm in (slow, fast):
        go(realm, wild(realm))
    assert same(slow, fast)


def test_work_ahead_needs_a_day(data):
    with pytest.raises(ValueError, match="at least 1"):
        Realm(parse_realm(data)).work_ahead(0)


def test_a_promise_comes_back_too(tmp_path, replays):
    rules = realm_dict(load_realm(realms()["lasting_valleys"]))
    realm = Realm(parse_realm(rules | {"quiet": {"after": 31, "near": 0}}))
    realm.follow()
    realm.act("check_in", today="2032-01-01")
    realm.join("ada")
    realm.step(50)
    again = Realm.load(realm.save(tmp_path / "r.json", quick=True), quick=True)
    assert same(realm, again) and again.standing == realm.standing and not replays


def test_a_game_goes_on_when_its_copy_cannot_be_made(data, tmp_path, monkeypatch, capsys):
    def fail(*_):
        raise MemoryError

    monkeypatch.setattr(Realm, "save_snapshot", fail)
    game = RealmGame(parse_realm(data), save=tmp_path / "r.json")
    game.step(SNAPSHOT_FROM)
    game.close()
    assert "could not write" in capsys.readouterr().err
    assert persistence.read_save(tmp_path / "r.json")["tick"] == SNAPSHOT_FROM

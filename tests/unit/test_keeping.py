# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""Players keep a fresh copy of the world they play in, and see when its history was changed."""

import contextlib
import json
import threading
from datetime import date, timedelta

import pytest

from questless import Simulation, ark, keeping, persistence, promise
from questless.cli import main
from questless.config import load_raw, parse_scenario, to_dict
from questless.player import ActionError
from questless.server import ApiError, Game, Server
from tests.conftest import SCENARIOS
from tests.unit.test_ark import HOST, START, Day, rewrite


def config(**changes):
    raw = load_raw(SCENARIOS / "lasting_town.toml")
    raw["promise"] |= changes
    return parse_scenario(raw)


@contextlib.contextmanager
def served(game, **options):
    server = Server(game, port=0, token=HOST, **options)
    threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True).start()
    try:
        yield server.url.replace("localhost", "127.0.0.1")
    finally:
        server.shutdown()
        server.server_close()


@pytest.fixture
def kept():
    """A world that promises a copy is never older than 30 days. Ada and Ben play in it."""
    day = Day()
    game = Game(config(fresh_copy_days=30), today=day)
    keys = {p: game.join(p)["key"] for p in ("ada", "ben")}
    game.advance(2)
    return game, keys, day


# --- the promise ---------------------------------------------------------------------------------


def test_older_promises_keep_their_id_and_their_hashes():
    plain, fresh = config(), config(fresh_copy_days=30)
    assert "fresh_copy_days" not in to_dict(plain)["promise"]
    assert promise.promise_id(plain.promise) != promise.promise_id(fresh.promise)
    assert parse_scenario(to_dict(fresh)) == fresh
    assert "copies" not in promise.standing_dict(Simulation.from_scenario(plain).world.standing)
    for days in (1, 9999, True, "30"):
        with pytest.raises(ValueError, match="fresh_copy_days"):
            config(fresh_copy_days=days)


def test_every_player_may_copy_while_none_has_a_fresh_one(kept):
    game, _, day = kept
    assert game.promise("ada")["copy_overdue"] and game.promise("ada")["you_may_copy"]
    assert game.copy("ada")
    assert game.promise("ben")["you_may_copy"]  # nothing counts until it has been sent
    game.copy_sent("ada")
    assert not game.promise("ben")["you_may_copy"]
    with pytest.raises(ApiError):
        game.copy("ben")
    day.now = START + timedelta(days=30)
    game.keep_promise("check-in", {})
    assert not game.promise("ben")["you_may_copy"]
    day.now = START + timedelta(days=31)
    assert game.promise("ben")["you_may_copy"]
    assert game.promise()["copies"] == {"ada": str(START)}


def test_who_has_a_copy_is_part_of_the_history(kept):
    game, _, _ = kept
    game.copy_sent("ada")
    game.copy_sent("ada")
    game.copy_sent(None)  # whoever runs it has the world anyway
    taken = [a for a in game.whole.actions if a["action"] == "copy_taken"]
    assert len(taken) == 1
    again = persistence.from_save(json.loads(json.dumps(persistence.to_save(game.whole))))
    assert again.standing == game.whole.standing
    with pytest.raises(ActionError, match="no player"):
        game.sim.act("copy_taken", who="zoe", today="2032-01-01")
    with pytest.raises(ActionError, match="only whoever runs"):
        game.sim.seat("ada").act("copy_taken", who="ada", today="2032-01-01")


def test_taking_a_copy_is_no_sign_of_life(kept):
    game, _, day = kept
    day.now = START + timedelta(days=50)
    game.copy_sent("ada")
    assert promise.gone_silent(game.whole, day.now)


def test_a_world_without_a_promise_says_so():
    text = Simulation.from_scenario(SCENARIOS / "shared_town.toml").promise()["text"]
    assert "no promise" in text[0]


# --- keeping one ---------------------------------------------------------------------------------


def test_a_player_keeps_a_fresh_copy(kept, tmp_path, capsys):
    game, keys, _ = kept
    out = tmp_path / "mine" / "harbour.ark"
    with served(game) as url:
        assert main(["ark", "keep", url, "--out", str(out), f"--key={keys['ada']}"]) == 0
        said = capsys.readouterr().out
        assert "adds up" in said and "opens ada's place" in said
        game.act("buy", {"good": "food", "qty": 2}, "ben")
        game.copy_sent("ada")
        game.keep_promise("end", {"last": "2032-12-01", "why": "Money."})
        game._copy = None  # it is handed out for a minute
        kept_now = keeping.keep(url, out, key=keys["ada"])
        assert kept_now.before == 2 and kept_now.checked.ark.path == out
    assert game.whole.standing.copies == {"ada": str(START)}
    assert [p.name for p in out.parent.iterdir()] == ["harbour.ark"]
    assert ark.check(out).world.state_hash() == ark.check(out).ark.manifest["state_hash"]


def test_a_refusal_leaves_the_last_copy(kept, tmp_path):
    game, keys, day = kept
    out = tmp_path / "h.ark"
    with served(game) as url:
        keeping.keep(url, out, key=keys["ada"])
        before = out.read_bytes()
        with pytest.raises(ark.ArkError, match="403.*doesn't let you"):
            keeping.keep(url, out, key=keys["ben"])
        with pytest.raises(ark.ArkError, match="401"):
            keeping.keep(url, out, key="wrong")
    with pytest.raises(ark.ArkError, match="no copy came"):
        keeping.keep(url, out, key=keys["ada"])
    with pytest.raises(ark.ArkError, match="give the address"):
        keeping.keep("harbour", out)
    (tmp_path / "other.txt").write_text("mine")
    with pytest.raises(ark.ArkError):  # never over some other file
        keeping.keep(url, tmp_path / "other.txt")
    assert out.read_bytes() == before
    assert sorted(p.name for p in tmp_path.iterdir()) == ["h.ark", "other.txt"]


def history(actions, tick, cfg=None):
    """A world in which exactly this happened, as whoever runs it could make one up."""
    world = persistence.replay(cfg or config(), actions, tick)
    return json.dumps(persistence.to_save(world)).encode()


def made(path, save):
    source = path.with_suffix(".json")
    source.write_bytes(save)
    ark.make(source, path)
    source.unlink()
    return ark.read(path)


def test_a_changed_history_shows(tmp_path):
    join = {"tick": 0, "action": "join", "args": {"player_id": "ada"}}
    buy = {"tick": 1, "action": "buy", "args": {"good": "food", "qty": 2}, "player": "ada"}
    more = {**buy, "args": {"good": "food", "qty": 3}}
    old = made(tmp_path / "old.ark", history([join, buy], 4))

    def departs(actions, tick, cfg=None):
        return ark.departs(old, made(tmp_path / "new.ark", history(actions, tick, cfg)))

    assert departs([join, buy], 4) is None
    assert departs([join, buy, {**buy, "tick": 4}], 6) is None
    assert "day 1 is different" in departs([join, more], 6)
    assert "day 1 is different" in departs([join], 6)
    assert "added to day 2, which was over" in departs([join, buy, {**buy, "tick": 2}], 6)
    assert "before the older one" in departs([join, buy], 3)
    assert "other rules" in departs([join, buy], 6, config(silence_days=400))
    (tmp_path / "x").mkdir()
    made(tmp_path / "x" / "forged.ark", history([join, more], 6))
    forged, older = str(tmp_path / "x" / "forged.ark"), str(tmp_path / "old.ark")
    assert main(["ark", "check", forged]) == 0  # alone, it holds up
    assert main(["ark", "check", forged, "--since", older]) == 1
    assert main(["ark", "check", older, "--since", older]) == 0


def test_a_copy_that_differs_is_set_aside(kept, tmp_path, monkeypatch):
    game, keys, _ = kept
    out = tmp_path / "h.ark"
    other = Game(config(fresh_copy_days=30), today=game.today)
    other.join("ada")
    other.advance(1)
    other.join("ben")
    other.advance(3)
    with served(game) as url:
        keeping.keep(url, out, key=keys["ada"])
    before = out.read_bytes()
    with served(other) as url:
        for name in ("h.differs.ark", "h.differs-2.ark"):
            with pytest.raises(ark.ArkError, match="isn't the one in the older copy"):
                keeping.keep(url, out, key=HOST)
            assert ark.check(tmp_path / name).world.tick == 4
    assert out.read_bytes() == before


def test_a_copy_this_engine_cannot_check_is_set_aside(kept, tmp_path, monkeypatch):
    game, keys, _ = kept
    out = tmp_path / "h.ark"
    whole = game.copy("ada")
    (tmp_path / "t.ark").write_bytes(whole)
    save = json.loads(game_save(whole, tmp_path))
    save["state_hash"] = "0" * 64
    manifest = {**ark.read(tmp_path / "t.ark").manifest, "state_hash": "0" * 64}
    changed = {ark.WORLD: json.dumps(save).encode(), ark.MANIFEST: json.dumps(manifest).encode()}
    rewrite(tmp_path / "t.ark", {**changed, "engine/new.py": b"1"})
    monkeypatch.setattr(game, "copy", lambda who=None: (tmp_path / "t.ark").read_bytes())
    with served(game) as url, pytest.raises(ark.ArkError, match="another engine"):
        keeping.keep(url, out, key=keys["ada"])
    assert not out.exists() and (tmp_path / "h.unchecked.ark").exists()


def game_save(whole, tmp_path):
    import io
    import zipfile

    with zipfile.ZipFile(io.BytesIO(whole)) as inside:
        return inside.read(ark.WORLD)


# --- a game that needs its studio ----------------------------------------------------------------


def test_a_game_that_calls_home_is_pointed_out(kept, tmp_path):
    game, _, _ = kept
    folder = tmp_path / "game"
    folder.mkdir()
    (folder / "index.html").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg"></svg><script src="//cdn.example.com/x.js">'
        '<a href="/v1/world"> // just.a.comment http://localhost:8777 http://127.0.0.1/'
    )
    (folder / "game.js").write_text("fetch('https://api.harbour.example/login') // see notes.txt")
    (folder / "big.png").write_bytes(b"https://not.text.example")
    game.game_dir = folder
    (tmp_path / "g.ark").write_bytes(game.copy())
    checked = ark.check(tmp_path / "g.ark")
    assert ark.addresses(checked.ark) == ["api.harbour.example", "cdn.example.com"]
    assert any("name other computers: api.harbour.example" in n for n in checked.notes)


def test_dates_stay_the_servers(kept):
    game, _, day = kept
    assert day.now == date(2032, 1, 1)
    with pytest.raises(ApiError, match="action must be one of"):
        game.act("copy_taken", {"who": "ada", "today": "2099-01-01"}, None)

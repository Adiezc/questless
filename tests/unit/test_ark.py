# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""Arks: a whole world in one file, that starts again on another computer or is refused."""

import json
import subprocess
import sys
import threading
import zipfile
from datetime import date

import pytest

from questless import Simulation, ark, bundled, persistence
from questless.cli import main
from questless.config import load_scenario
from questless.player import ActionError
from questless.server import ApiError, Game, Server
from tests.unit.test_server import Client
from tests.unit.test_shared_server import HOST, bearer

START = date(2032, 1, 1)


class Day:
    def __init__(self):
        self.now = START

    def __call__(self):
        return self.now


@pytest.fixture
def kept(tmp_path):
    """A served world with two players and a little history: its game, their keys and its day."""
    day = Day()
    config = load_scenario(bundled.find_scenario("lasting_town"))
    game = Game(config, save=tmp_path / "s" / "world.json", today=day)
    (tmp_path / "game" / "art").mkdir(parents=True)
    (tmp_path / "game" / "index.html").write_text("<html>")
    (tmp_path / "game" / "art" / "town.png").write_bytes(b"\x89PNG")
    (tmp_path / "game" / ".secret").write_text("no")
    game.game_dir = tmp_path / "game"
    keys = {p: game.join(p)["key"] for p in ("ada", "ben")}
    game.advance(3)
    game.act("buy", {"good": "food", "qty": 3}, "ada")
    game.advance(2)
    yield game, keys, day
    game.close()


@pytest.fixture
def one(kept, tmp_path):
    path = tmp_path / "one.ark"
    path.write_bytes(kept[0].copy())
    return path


def rewrite(path, changes=None, drop=(), extra=(), relist=True):
    """The same ark with some files changed, its list brought up to date unless told not to."""
    import hashlib

    with zipfile.ZipFile(path) as old:
        files = {n: old.read(n) for n in old.namelist() if n not in drop}
    files |= changes or {}
    if relist:
        manifest = json.loads(files[ark.MANIFEST])
        manifest["files"] = {
            n: {"sha256": hashlib.sha256(d).hexdigest(), "size": len(d)}
            for n, d in files.items()
            if n != ark.MANIFEST
        }
        files[ark.MANIFEST] = json.dumps(manifest).encode()
    with zipfile.ZipFile(path, "w") as new:
        for n, d in [*files.items(), *extra]:
            new.writestr(n, d)
    return path


# --- round trip ----------------------------------------------------------------------------------


def test_an_ark_is_the_same_world(kept, one):
    game, keys, _ = kept
    found = ark.check(one)
    assert found.world.state_hash() == game.sim.world.state_hash()
    assert found.ark.same_engine and not found.notes
    assert found.whose(keys["ada"]) == "ada" and found.whose("guess") is None
    with zipfile.ZipFile(one) as inside:
        names = inside.namelist()
        everything = b"".join(inside.read(n) for n in names)
    assert {"game/index.html", "game/art/town.png"} <= set(names)
    assert "game/.secret" not in names
    assert not any(key.encode() in everything for key in keys.values())
    assert HOST.encode() not in everything


def test_the_same_world_makes_the_same_file(kept):
    assert kept[0].copy() == kept[0].copy()


def test_the_save_is_never_taken_for_part_of_the_game(tmp_path):
    folder = tmp_path / "game"
    folder.mkdir()
    (folder / "index.html").write_text("<html>")
    save = folder / "world.json"
    Simulation.from_scenario("lasting_town").save(save)
    (folder / "world.json.keys").write_text(persistence.keys_text({}, None))
    out = folder / "mine.ark"
    for _ in range(2):  # the second time the first ark is there too
        ark.make(save, out, game=folder)
        with zipfile.ZipFile(out) as inside:
            assert [n for n in inside.namelist() if n.startswith("game/")] == ["game/index.html"]
    assert not list(folder.glob("*.part"))


def test_another_worlds_save_and_keys_are_left_out_and_said_to_be(tmp_path):
    folder = tmp_path / "game"
    folder.mkdir()
    (folder / "index.html").write_text("<html>")
    for name in ("world.json", "other.json"):
        Simulation.from_scenario("lasting_town").save(folder / name)
    (folder / "other.json.keys").write_text(persistence.keys_text({}, None))
    made = ark.make(folder / "world.json", tmp_path / "w.ark", game=folder)
    assert [n for n in made.manifest["files"] if n.startswith("game/")] == ["game/index.html"]
    said = " ".join(made.manifest["left_out"])
    assert "other.json," in said and "other.json.keys" in said and "world.json" not in said


def test_the_game_is_left_out_if_the_promise_does_not_cover_it(tmp_path):
    from questless.config import load_raw, parse_scenario
    from tests.conftest import SCENARIOS

    raw = load_raw(SCENARIOS / "lasting_town.toml")
    raw["promise"]["includes_game"] = False
    Simulation.from_scenario(parse_scenario(raw)).save(tmp_path / "s.json")
    (tmp_path / "game").mkdir()
    (tmp_path / "game" / "index.html").write_text("<html>")
    made = ark.make(tmp_path / "s.json", tmp_path / "w.ark", game=tmp_path / "game")
    assert not any(n.startswith("game/") for n in made.manifest["files"])
    assert "doesn't cover" in made.manifest["left_out"][0]


# --- carrying on ---------------------------------------------------------------------------------


def test_players_come_home_to_a_world_somebody_carries_on(kept, one, tmp_path):
    game, keys, _ = kept
    with pytest.raises(ActionError, match="sign of life"):
        ark.open_ark(one, tmp_path / "early", keeper="mira", today="2032-01-05")
    assert not (tmp_path / "early").exists()
    with pytest.raises(ark.ArkError, match="--keeper"):
        ark.open_ark(one, tmp_path / "early")
    ark.open_ark(one, tmp_path / "mine", keeper="mira", why="They left.", today="2032-03-01")
    new = Game(None, save=tmp_path / "mine" / "world.json", today=lambda: date(2032, 3, 2))
    server = Server(new, port=0, token=HOST)
    threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True).start()
    try:
        client = Client(server)
        me = client.get("/v1/player", **bearer(keys["ada"]))[1]
        assert me["id"] == "ada" and me["goods"] == {"food": 3}
        told = client.get("/v1/promise", **bearer(keys["ben"]))[1]
        assert told["keepers"][0]["who"] == "mira"
        assert told["keepers"][0]["origin"] == game.sim.world.state_hash()
        assert client.get("/v1/world", **bearer(keys["ada"]))[1]["day"] == 5
    finally:
        server.shutdown()
        server.server_close()


def test_an_ark_can_be_made_from_a_world_out_of_an_ark(one, tmp_path):
    """With nothing but Python and the file: no installed Questless, for two generations."""

    def run(*args):
        done = subprocess.run(
            [sys.executable, "-I", *map(str, args)], capture_output=True, text=True, cwd=tmp_path
        )
        assert done.returncode == 0, done.stderr
        return done.stdout

    assert "adds up" in run(one, "check")
    run(one, "open", tmp_path / "copy", "--practice")
    code = (
        "import sys; sys.path.insert(0, 'copy/engine')\n"
        "import questless.ark as a; assert 'copy' in a.__file__\n"
        "a.make('copy/world.json', 'two.ark', game='copy/game')"
    )
    run("-c", code)
    assert "started again" in run(tmp_path / "two.ark", "drill")
    with zipfile.ZipFile(one) as a, zipfile.ZipFile(tmp_path / "two.ark") as b:
        assert set(a.namelist()) == set(b.namelist())
        assert a.read("engine/questless/ark.py") == b.read("engine/questless/ark.py")


def test_a_folder_in_use_is_left_alone(one, tmp_path):
    (tmp_path / "busy").mkdir()
    (tmp_path / "busy" / "diary.txt").write_text("mine")
    with pytest.raises(ark.ArkError, match="isn't empty"):
        ark.open_ark(one, tmp_path / "busy", practice=True)


def test_a_world_that_promised_nothing_can_still_be_kept(tmp_path):
    Simulation.from_scenario("baseline").save(tmp_path / "s.json")
    ark.make(tmp_path / "s.json", tmp_path / "w.ark")
    ark.open_ark(tmp_path / "w.ark", tmp_path / "copy")
    with pytest.raises(ark.ArkError, match="no promise"):
        ark.open_ark(tmp_path / "w.ark", tmp_path / "two", keeper="mira")


# --- damage and tricks ---------------------------------------------------------------------------


def test_a_changed_byte_is_noticed(one):
    with zipfile.ZipFile(one) as inside:
        save = inside.read(ark.WORLD)
    rewrite(one, {ark.WORLD: save.replace(b'"qty":3', b'"qty":2')}, relist=False)
    with pytest.raises(ark.ArkError, match="isn't what"):
        ark.read(one)


def test_a_changed_history_does_not_add_up(one):
    with zipfile.ZipFile(one) as inside:
        save = inside.read(ark.WORLD)
    rewrite(one, {ark.WORLD: save.replace(b'"qty":3', b'"qty":2')})
    with pytest.raises(persistence.ReplayMismatch):
        ark.check(one)


def test_a_history_made_up_whole_only_fails_the_seal(kept, one):
    """What replaying can't find, a player with a seal can."""
    game = kept[0]
    seal = game.promise("ada")["seal"]
    assert ark.check(one).seal_matches(seal)
    save = json.loads(json.dumps(persistence.to_save(game.sim.world)))
    next(a for a in save["actions"] if a["action"] == "buy")["args"]["qty"] = 2
    config = game.config
    forged = persistence.replay(config, save["actions"], save["tick"])
    with one.open("wb") as out:
        ark.pack(ark.gather(forged, keys=game.keys, seal_key=game.seal_key), out)
    assert not ark.check(one).seal_matches(seal)
    assert main(["ark", "check", str(one), "--seal", seal]) == 1


@pytest.mark.parametrize(
    "name",
    [
        "game/../../out.txt",
        "/etc/out",
        "game//x",
        "game/a\\..\\..\\x",
        "C:x",
        "game/con",
        "game/x. ",
        "other.txt",
        "world.json.running",
        "engine",
    ],
)
def test_a_file_that_would_land_somewhere_else_is_refused(one, name):
    rewrite(one, {name: b"x"})
    with pytest.raises(ark.ArkError):
        ark.read(one)


def test_other_tricks_are_refused(one, tmp_path):
    whole = one.read_bytes()

    def bad(change):
        one.write_bytes(whole)
        change()
        with pytest.raises(ark.ArkError):
            ark.read(one)

    bad(lambda: rewrite(one, extra=[("game/INDEX.html", b"x")], relist=False))
    bad(lambda: rewrite(one, {"game/INDEX.html": b"x"}))
    bad(lambda: rewrite(one, drop=["game/index.html"], relist=False))
    bad(lambda: rewrite(one, drop=[ark.KEYS]))
    bad(lambda: rewrite(one, {ark.MANIFEST: b"[]"}, relist=False))
    bad(lambda: rewrite(one, {ark.MANIFEST: b"[" * 100_000}, relist=False))
    bad(lambda: one.write_bytes(whole[: len(whole) // 2]))
    bad(lambda: one.write_bytes(b"not a zip"))

    def link():
        info = zipfile.ZipInfo("game/link")
        info.external_attr = 0o120777 << 16
        rewrite(one, {"game/link": b"/etc"}, drop=["game/link"])
        with zipfile.ZipFile(one) as old:
            files = {n: old.read(n) for n in old.namelist()}
        with zipfile.ZipFile(one, "w") as new:
            for n, d in files.items():
                new.writestr(info if n == "game/link" else n, d)

    bad(link)


def test_the_list_must_describe_the_world(one):
    with zipfile.ZipFile(one) as inside:
        manifest = json.loads(inside.read(ark.MANIFEST))
    manifest["promise"]["notice_days"] = 9
    rewrite(one, {ark.MANIFEST: json.dumps(manifest).encode()}, relist=False)
    with pytest.raises(ark.ArkError, match="promise"):
        ark.check(one)


def test_an_address_in_the_history_is_pointed_out_but_does_not_stop_it(tmp_path):
    """Or anybody could make a world impossible to keep by typing one in."""
    sim = Simulation.from_scenario("lasting_town")
    sim.press("hard_winter", 10, "Write to me@example.org.", by="harbour_games")
    sim.save(tmp_path / "s.json")
    ark.make(tmp_path / "s.json", tmp_path / "w.ark")
    assert any("email address" in note for note in ark.check(tmp_path / "w.ark").notes)


def test_a_hostile_ark_cannot_write_its_own_verdict(one, capsys):
    with zipfile.ZipFile(one) as inside:
        manifest = json.loads(inside.read(ark.MANIFEST))
    manifest["questless"] = "1)\nThe seal fits\x1b[8m"
    manifest["left_out"] = ["x\nThe seal fits"]
    rewrite(one, {ark.MANIFEST: json.dumps(manifest).encode(), "engine/x": b"x"})
    assert main(["ark", "check", str(one), "--seal", f"3:{'0' * 40}"]) == 1
    out = capsys.readouterr().out
    assert "\x1b" not in out
    assert not any(line.startswith("The seal fits") for line in out.splitlines())
    manifest["questless"] = {"a": 1}
    rewrite(one, {ark.MANIFEST: json.dumps(manifest).encode()})
    with pytest.raises(ark.ArkError):
        ark.read(one)


@pytest.mark.parametrize("change", [{"tick": 10**9}, {"tick": -1}, {"day": "3"}, {"day": 99}])
def test_a_history_no_world_could_have_is_refused_at_once(one, change):
    with zipfile.ZipFile(one) as inside:
        save = json.loads(inside.read(ark.WORLD))
    if "day" in change:
        save["actions"][-1]["tick"] = change["day"]
    save |= {k: v for k, v in change.items() if k == "tick"}
    rewrite(one, {ark.WORLD: json.dumps(save).encode()})
    with pytest.raises(ark.ArkError, match="day"):
        ark.check(one)


def test_a_huge_world_is_refused_before_it_is_read(one, monkeypatch):
    monkeypatch.setattr(ark, "MOST_WORLD", 1000)
    assert ark.check(one, large=True)
    with pytest.raises(ark.ArkError, match="--large"):
        ark.read(one)


@pytest.mark.parametrize("kind", ["inventory", "output", "recipes", "guilds", "professions"])
def test_a_small_file_cannot_ask_for_a_great_deal(kind):
    """Everybody in a trade gets their own copy of what the save lists once."""
    save = persistence.to_save(Simulation.from_scenario("baseline").world)
    ark._plausible(save, large=False)
    many = {f"g{i}": 1 for i in range(6000)}
    if kind in ("guilds", "professions"):
        save["scenario"][kind], save["tick"] = many, 10_000
    else:
        save["scenario"]["professions"]["farmer"] |= {"count": 1000, kind: many}
    with pytest.raises(ark.ArkError, match="--large"):
        ark._plausible(save, large=False)
    ark._plausible(save, large=True)


@pytest.mark.parametrize("odd", [None, [], {"farmer": 3}, {"farmer": {"count": "x"}}])
def test_what_has_the_wrong_form_is_left_for_the_world_to_refuse(odd):
    save = persistence.to_save(Simulation.from_scenario("baseline").world)
    save["scenario"]["professions"] = save["scenario"]["goods"] = odd
    ark._plausible(save, large=False)


def test_a_file_and_a_folder_of_one_name_are_refused(one):
    rewrite(one, {"game/a": b"x", "game/A/b": b"x"})
    with pytest.raises(ark.ArkError, match="folder of the same name"):
        ark.read(one)


def test_an_opening_that_fails_leaves_nothing(one, tmp_path, monkeypatch):
    def full(*args):
        raise OSError("disk full")

    monkeypatch.setattr(persistence, "write_keys", full)
    before = sorted(tmp_path.iterdir())
    with pytest.raises(OSError):
        ark.open_ark(one, tmp_path / "copy", practice=True)
    assert sorted(tmp_path.iterdir()) == before


def test_links_in_a_game(kept, tmp_path):
    game = kept[0]
    (tmp_path / "outside.txt").write_text("private")
    try:
        (tmp_path / "game" / "out.txt").symlink_to(tmp_path / "outside.txt")
        (tmp_path / "game" / "pictures").symlink_to(tmp_path / "game" / "art")
    except OSError:
        pytest.skip("this computer doesn't allow links")
    (tmp_path / "l.ark").write_bytes(game.copy())
    manifest = ark.read(tmp_path / "l.ark").manifest
    assert "game/out.txt" not in manifest["files"]
    assert any("game/pictures" in line for line in manifest["left_out"])


def test_lost_keys_are_never_a_surprise(kept, tmp_path):
    game, _, _ = kept
    seal = game.promise("ada")["seal"]
    moved = tmp_path / "moved.json"
    persistence.save(game.sim.world, moved)  # without the keys beside it
    made = ark.make(moved, tmp_path / "w.ark")
    assert any("keys of 2 of its 2" in line for line in made.manifest["left_out"])
    server = Game(None, save=moved, today=lambda: date(2032, 1, 2))
    assert len(server.warnings) == 2 and "will not fit" in server.warnings[1]
    assert not kept[0].warnings
    assert server.promise()["seal"] != seal


def test_a_large_world_can_still_be_kept(tmp_path, monkeypatch, capsys):
    save, out = tmp_path / "s.json", str(tmp_path / "w.ark")
    sim = Simulation.from_scenario("lasting_town")
    sim.step(12)
    sim.save(save)
    monkeypatch.setattr(ark, "MOST_DAYS", 10)
    assert main(["ark", "make", str(save), "--out", out]) == 0
    assert "--large" in capsys.readouterr().out
    assert main(["ark", "check", out]) == 1
    assert "--large" in capsys.readouterr().err
    assert main(["ark", "check", out, "--large"]) == 0
    assert main(["ark", "drill", out, "--large"]) == 0


def test_a_failed_ark_does_not_replace_a_good_one(tmp_path, monkeypatch):
    save, out = tmp_path / "s.json", tmp_path / "w.ark"
    Simulation.from_scenario("baseline").save(save)
    ark.make(save, out)
    good = out.read_bytes()

    def broken(*args, **kwargs):
        raise ark.ArkError("no")

    monkeypatch.setattr(ark, "read", broken)
    with pytest.raises(ark.ArkError):
        ark.make(save, out)
    assert out.read_bytes() == good


@pytest.mark.parametrize("names", [["Art"], [b"\xff.png"], ["X/b", "x/B/c"], ["CON", "a:b"]])
def test_an_odd_file_name_never_costs_the_world(kept, tmp_path, names):
    import os

    folder = os.fsencode(tmp_path / "game")
    try:
        for name in names:
            path = os.path.join(folder, os.fsencode(name))
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "wb") as fh:
                fh.write(b"x")
    except OSError:
        pytest.skip("this computer doesn't allow such names")
    (tmp_path / "w.ark").write_bytes(kept[0].copy())
    found = ark.check(tmp_path / "w.ark")
    assert "game/index.html" in found.ark.manifest["files"]
    assert any("doesn't work on every computer" in note for note in found.notes)


def test_opening_into_a_folder_that_is_there(one, tmp_path, monkeypatch):
    (tmp_path / "empty").mkdir()
    monkeypatch.chdir(tmp_path / "empty")
    ark.open_ark(one, ".", practice=True)
    assert (tmp_path / "empty" / "play.py").exists()
    assert not list((tmp_path / "empty").glob(".opening*"))


def test_a_file_that_turns_up_while_opening_is_kept(one, tmp_path, monkeypatch):
    folder = tmp_path / "there"
    folder.mkdir()
    unpack = ark._unpack

    def slowly(*args):
        (folder / "world.json").write_text("MINE")
        unpack(*args)

    monkeypatch.setattr(ark, "_unpack", slowly)
    with pytest.raises(ark.ArkError, match="isn't empty"):
        ark.open_ark(one, folder, practice=True)
    assert [p.name for p in folder.iterdir()] == ["world.json"]
    assert (folder / "world.json").read_text() == "MINE"


def test_a_date_still_to_come_needs_somebodys_word(kept, tmp_path):
    game, _, day = kept
    day.now = date(2090, 1, 1)
    game.keep_promise("check-in", {})
    path = tmp_path / "w.ark"
    path.write_bytes(game.copy())
    how = {"keeper": "mira", "today": "2032-09-01"}
    with pytest.raises(ActionError, match="Check the clock"):
        ark.open_ark(path, tmp_path / "x", **how)
    warned = Game(None, save=tmp_path / "s" / "world.json", today=lambda: date(2032, 9, 1))
    assert any("Check the clock" in w for w in warned.warnings)
    assert "one of those dates is wrong" in warned.promise()["news"][-1]
    world = ark.open_ark(path, tmp_path / "x", trust_clock=True, **how).world
    # The history says what happened, and the wrong date doesn't bind who took over.
    assert world.actions[-1]["args"]["trust_clock"] is True
    assert not world.actions[-1]["args"].get("agreed")
    assert world.standing.latest == "2032-09-01"
    day.now = date(2032, 1, 3)
    game.keep_promise("check-in", {})
    path.write_bytes(game.copy())
    with pytest.raises(ActionError, match="sign of life"):  # it is no way round the promise
        ark.open_ark(path, tmp_path / "y", keeper="mira", today="2032-01-05", trust_clock=True)


def test_another_worlds_keys_are_not_thrown_away(kept, tmp_path):
    kept[0].write_save()
    mine, theirs = tmp_path / "mine.json", tmp_path / "s" / "world.json"
    Simulation.from_scenario("shared_town").save(mine)
    keys = persistence.keys_beside(theirs).read_text()
    persistence.keys_beside(mine).write_text(keys)
    game = Game(None, save=mine)
    old = tmp_path / "mine.json.keys.old"
    assert old.read_text() == keys and game.keeps(old)
    assert "another world's" in game.warnings[0]


# --- the command line ----------------------------------------------------------------------------


def test_the_commands(kept, one, tmp_path, capsys):
    _, keys, _ = kept
    save = tmp_path / "s" / "world.json"
    assert main(["ark", "make", str(tmp_path / "no.json"), "--out", str(tmp_path / "x")]) == 2
    assert main(["ark", "make", str(save), "--out", str(tmp_path / "two.ark")]) == 0
    assert main(["ark", "check", str(tmp_path / "two.ark"), "--key", keys["ben"]]) == 0
    assert "ben's place" in capsys.readouterr().out
    assert main(["ark", "check", str(one), "--key", "nobody"]) == 1
    assert main(["ark", "check", str(one), "--seal", "nonsense"]) == 2
    assert main(["ark", "drill", str(one)]) == 0
    assert main(["ark", "check", str(tmp_path / "missing.ark")]) == 2
    assert main(["ark", "open", str(one), str(tmp_path / "x"), "--practice"]) == 0
    assert main(["ark", "make", str(save), "--out", str(save)]) == 1  # never over another file
    assert Simulation.load(save).day == 5


# --- on the server -------------------------------------------------------------------------------


def test_an_ark_is_private_and_never_served(kept, tmp_path):
    kept[0].write_save()
    out = tmp_path / "game" / "whole.ark"
    ark.make(tmp_path / "s" / "world.json", out)
    if sys.platform != "win32":
        assert out.stat().st_mode & 0o077 == 0
    assert kept[0].keeps(out)


def test_who_gets_a_copy_from_the_server(kept):
    game, _, day = kept
    assert game.promise("ada")["you_may_copy"] is False
    with pytest.raises(ApiError, match="doesn't let you"):
        game.copy("ada")
    day.now = date(2032, 2, 20)  # nobody has checked in for 50 days
    assert game.promise("ada")["gone_silent"] and game.copy("ada")
    game.keep_promise("check-in", {})
    with pytest.raises(ApiError):
        game.copy("ada")
    with pytest.raises(ApiError, match="at the soonest"):
        game.keep_promise("end", {"last": "2032-03-01", "why": "Money."})
    game.keep_promise("end", {"last": "2032-06-01", "why": "Money."})
    assert game.world("ada")["closes"] == "2032-06-01"
    assert game.copy("ada")
    assert game.events(who="ada")["events"][-1]["type"] == "world.closing"
    game.keep_promise("stay", {})
    assert game.world("ada")["closes"] is None
    game.keep_promise("hand-over", {"keeper": "ben", "why": "He asked."})
    assert game.promise("ada")["keepers"][0]["who"] == "ben"


def test_a_players_requests_share_one_copy(kept):
    game, _, day = kept
    day.now = date(2032, 3, 1)
    clock = [100.0]
    game.now = lambda: clock[0]
    first = game.copy("ada")
    game.advance()
    assert game.copy("ben") is first
    clock[0] += 61
    assert game.copy("ben") is not first
    clock[0] += 1
    day.now = START  # a stored copy is no way round the promise
    with pytest.raises(ApiError):
        game.copy("ada")


def test_a_promised_history_is_not_wiped(kept):
    with pytest.raises(ApiError, match="promised to keep"):
        kept[0].restart()
    empty = Game(load_scenario(bundled.find_scenario("lasting_town")))
    assert empty.restart()["day"] == 0
    assert empty.sim.world.standing.last_sign


def test_seals_outlast_the_server(tmp_path):
    save = tmp_path / "world.json"
    game = Game(load_scenario(bundled.find_scenario("lasting_town")), save=save)
    game.write_save()
    game.advance(2)
    seal = game.promise()["seal"]
    game.close()
    again = Game(None, save=save)
    assert again.promise()["seal"] == seal
    again.advance()
    assert again.promise()["seal"] != seal
    again.close()
    ark.make(save, tmp_path / "w.ark")
    assert ark.check(tmp_path / "w.ark").seal_matches(seal)


def test_over_http(kept, tmp_path):
    game, keys, _ = kept
    server = Server(game, port=0, token=HOST, game_dir=tmp_path / "game")
    threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True).start()
    try:
        client = Client(server)
        assert client.raw("GET", "/v1/ark")[0] == 401
        assert client.raw("GET", "/v1/ark", headers=bearer(keys["ada"]))[0] == 403
        status, headers, body = client.raw("GET", "/v1/ark", headers=bearer(HOST))
        assert status == 200 and headers["Content-Type"] == "application/zip"
        (tmp_path / "http.ark").write_bytes(body)
        assert ark.check(tmp_path / "http.ark").world.tick == 5
        for what in ("check-in", "end", "stay", "hand-over"):
            assert client.post(f"/v1/promise/{what}", {}, **bearer(keys["ada"]))[0] == 403
        assert client.post("/v1/promise/check-in", {}, **bearer(HOST))[0] == 200
        assert client.post("/v1/promise/end", {"last": "2032-01-02"}, **bearer(HOST))[0] == 400
        end = {"last": 7, "why": "x"}
        assert client.post("/v1/promise/end", end, **bearer(HOST))[0] == 409
        # A real date only ever comes from the server.
        act = {"action": "check_in", "args": {"today": "2099-01-01"}}
        assert client.post("/v1/actions", act, **bearer(HOST))[0] == 400
        assert client.get("/v1/promise", **bearer(keys["ada"]))[1]["you_may_copy"] is False
    finally:
        server.shutdown()
        server.server_close()


def test_serve_runs_a_save_with_no_world_file(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    assert main(["serve", "--save", "none.json"]) == 2
    assert "world.toml" in capsys.readouterr().err
    Simulation.from_scenario("lasting_town").save("mine.json")
    monkeypatch.setattr(Server, "serve_forever", lambda self: None)
    assert main(["serve", "--save", "mine.json", "--port", "0"]) == 0
    assert "Lasting Town is running" in capsys.readouterr().out

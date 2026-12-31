# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""Saving a served world one line at a time (``persistence.RunningFile``)."""

import json
import os
import signal
import subprocess
import sys

import pytest

from questless import Simulation, bundled, persistence
from questless.config import load_scenario
from questless.server import Game
from tests.unit.test_server import Client, serving


def town(save):
    game = Game(load_scenario(bundled.find_scenario("shared_town")), save=save)
    game.join("ada")
    return game


def hash_of(save):
    return Simulation.load(save).world.state_hash()


def buy(game, qty=1):
    game.act("buy", {"good": "food", "qty": qty}, "ada")


@pytest.fixture
def save(tmp_path):
    return tmp_path / "world.json"


@pytest.fixture
def log(tmp_path):
    return tmp_path / "world.json.running"


def test_every_change_can_be_loaded_at_once(save, log):
    game = town(save)
    whole = save.read_bytes()
    for change in (buy, lambda g: g.advance(3), buy, lambda g: g.advance(1), buy, buy):
        change(game)
        assert hash_of(save) == game.sim.world.state_hash()
    assert save.read_bytes() == whole  # only lines were added
    assert len(log.read_bytes().splitlines()) == 7
    game.close()
    assert not log.exists() and hash_of(save) == game.sim.world.state_hash()


def test_the_work_for_one_action_does_not_grow(save, log, monkeypatch):
    game = town(save)
    wholes = []
    real = persistence.to_save
    monkeypatch.setattr(persistence, "to_save", lambda w: wholes.append(1) or real(w))
    buy(game)
    first = log.stat().st_size
    buy(game)
    second = log.stat().st_size - first
    game.sim.world.actions[1:1] = [game.sim.world.actions[1]] * 5000
    tick, actions = game.running._written
    game.running._written = (tick, actions + 5000)
    buy(game)
    assert log.stat().st_size - first - second <= second + 10
    assert not wholes


def test_a_crash_at_any_byte_loses_one_line_at_most(save, log):
    game = town(save)
    buy(game)
    before, size = game.sim.world.state_hash(), log.stat().st_size
    buy(game)
    after, text = game.sim.world.state_hash(), log.read_bytes()
    for cut in range(size, len(text) - 1, 9):
        log.write_bytes(text[:cut])
        assert hash_of(save) == before
    log.write_bytes(text[:size] + b"\0" * 40 + b"\n")  # what a power cut can leave
    assert hash_of(save) == before
    log.write_bytes(text)
    assert hash_of(save) == after


def test_damage_in_the_middle_is_reported(save, log):
    game = town(save)
    buy(game)
    buy(game)
    lines = log.read_bytes().splitlines(keepends=True)
    log.write_bytes(lines[0] + b"{}\n" + lines[2])
    with pytest.raises(ValueError, match="line 2.*on day 0"):
        persistence.load(save)
    log.write_bytes(lines[0] + lines[2])  # a line is missing
    with pytest.raises(persistence.ReplayMismatch):
        persistence.load(save)


def test_a_crash_between_the_two_files_counts_nothing_twice(save, log):
    game = town(save)
    buy(game)
    old = log.read_bytes()
    game.write_save()
    log.write_bytes(old)  # the whole save was written, and then the power went
    assert hash_of(save) == game.sim.world.state_hash()


def test_a_save_made_elsewhere_replaces_the_running_file(save, log):
    game = town(save)
    buy(game)
    sim = Simulation.from_scenario("baseline")
    sim.save(save)
    assert hash_of(save) == sim.world.state_hash()


def test_a_failed_line_is_made_up_for_by_the_next(save, monkeypatch, capsys):
    game = town(save)

    def full(world):
        game.running._file.write(b'{"tick')
        raise OSError("No space left on device")

    monkeypatch.setattr(game.running, "add", full)
    buy(game)
    assert "could not save" in capsys.readouterr().err
    buy(game)
    assert hash_of(save) == game.sim.world.state_hash()


def broken(*args, **kwargs):
    raise OSError("No space left on device")


def test_a_restart_after_a_full_disk_keeps_the_old_world(save, log, tmp_path, monkeypatch):
    game = town(save)
    buy(game)
    was = game.sim.world.state_hash()
    with monkeypatch.context() as full:
        full.setattr(persistence, "_finish", broken)
        for _ in range(2):  # however often it's tried
            with pytest.raises(OSError):
                game.restart()
            assert game.sim.world.state_hash() == was == hash_of(save)
    buy(game)  # and the game goes on
    assert hash_of(save) == game.sim.world.state_hash()
    with monkeypatch.context() as full:
        full.setattr(game.running, "add", broken)
        buy(game)
    was = game.sim.world.state_hash()
    game.restart()
    assert hash_of(tmp_path / "world.json.old") == was


def test_a_stop_saves_what_could_not_be_saved_before(save, monkeypatch):
    game = town(save)
    with monkeypatch.context() as full:
        full.setattr(game.running, "add", broken)
        buy(game)
    game.close()
    assert hash_of(save) == game.sim.world.state_hash()


@pytest.mark.parametrize("change", ["save", "backup", "no save", "no running file", "emptied"])
def test_files_changed_while_serving_are_written_again(save, log, change):
    game = town(save)
    backup = save.read_bytes()
    buy(game)
    if change == "save":
        Simulation.from_scenario("baseline").save(save)
    elif change == "backup":
        save.write_bytes(backup)
    elif change == "emptied":
        log.write_bytes(b"")
    else:
        (save if change == "no save" else log).unlink()
    buy(game)
    assert hash_of(save) == game.sim.world.state_hash()


def test_two_servers_on_one_save_leave_one_that_opens(save):
    first, second = town(save), None
    buy(first)
    second = Game(first.config, save=save)
    for game in (second, first, second, second, first):
        buy(game)
        assert hash_of(save) == game.sim.world.state_hash()


def test_stopping_leaves_a_save_that_somebody_put_there(save, log, capsys):
    """An idle server, or one whose save was replaced by a backup, has nothing newer to say."""
    idle = town(save)
    backup = save.read_bytes()
    buy(idle)
    other = Game(idle.config, save=save)
    other.advance(5)
    other.close()
    idle.close()
    assert hash_of(save) == other.sim.world.state_hash() and not log.exists()
    assert "stays as it is" in capsys.readouterr().out
    game = Game(idle.config, save=save)
    game.advance(1)
    save.write_bytes(backup)
    game.close()
    assert Simulation.load(save).day == 0 and not log.exists()


def test_a_change_after_a_stop_is_saved(save):
    """A server that can't have its port closes the game, which another one may then serve."""
    game = town(save)
    game.write_save()
    game.close()
    buy(game)
    assert hash_of(save) == game.sim.world.state_hash()
    game.write_save()
    buy(game)
    game.advance(2)
    assert hash_of(save) == game.sim.world.state_hash()
    game.close()
    assert hash_of(save) == game.sim.world.state_hash()


def test_a_strange_file_does_not_stop_the_last_save(save, log):
    game = town(save)
    log.unlink()
    log.write_text("my own notes\n")
    buy(game)
    game.close()
    assert hash_of(save) == game.sim.world.state_hash() and log.read_text() == "my own notes\n"


def test_cutting_a_damaged_file_by_hand_opens_the_day_it_says(save, log):
    game = town(save)
    game.advance(3)
    was = game.sim.world.state_hash()
    lines = log.read_bytes().splitlines()
    for ending in (b"", b"\n", b"\n\n"):
        log.write_bytes(b"\n".join(lines) + ending)  # editors differ about the last line
        assert hash_of(save) == was
    log.write_bytes(lines[0])
    assert Simulation.load(save).day == 0


def test_a_file_of_somebody_elses_is_left_alone(save, log):
    Simulation.from_scenario("shared_town").save(save)
    log.write_text("my own notes\n")
    persistence.load(save)
    game = Game(load_scenario(bundled.find_scenario("shared_town")), save=save)
    with pytest.raises(OSError, match="some other file"):
        game.write_save()
    assert log.read_text() == "my own notes\n"


def test_a_running_file_is_never_read_with_another_save(save, log):
    """Two worlds begun from one scenario look the same on day 0."""
    game = town(save)
    buy(game)
    left = log.read_bytes()
    again = town(save.with_name("other.json"))
    save.write_bytes(again.save.read_bytes())
    log.write_bytes(left)
    assert hash_of(save) == again.sim.world.state_hash() != game.sim.world.state_hash()


@pytest.mark.skipif(os.name == "nt", reason="needs symbolic links")
def test_a_link_to_a_save_opens_the_same_world(save, tmp_path):
    link = tmp_path / "latest.json"
    game = town(save)
    link.symlink_to(save)
    buy(game)
    assert hash_of(link) == game.sim.world.state_hash()


def test_opening_while_the_server_stops_gets_the_whole_world(save, monkeypatch):
    game = town(save)
    buy(game)
    real = persistence._with_changes

    def stops_first(data, running):
        if game.running:
            game.close()
        return real(data, running)

    monkeypatch.setattr(persistence, "_with_changes", stops_first)
    assert hash_of(save) == game.sim.world.state_hash()


def test_a_restart_leaves_a_whole_old_save_and_a_new_one(save, log, tmp_path):
    game = town(save)
    buy(game)
    was = game.sim.world.state_hash()
    game.restart()
    assert hash_of(tmp_path / "world.json.old") == was
    assert Simulation.load(save).day == 0 and not Simulation.load(save).players()


def test_a_stopped_server_leaves_only_the_save(save, tmp_path):
    with serving(save=save) as client:
        client.post("/v1/step", {"days": 5})
        client.act("caravan", good="food", qty=5)
        assert (tmp_path / "world.json.running").exists()
        assert len(json.loads(save.read_text())["actions"]) == 0
    assert [p.name for p in tmp_path.iterdir()] == ["world.json"]
    assert len(json.loads(save.read_text())["actions"]) == 1


@pytest.mark.skipif(os.name == "nt", reason="needs signals")
@pytest.mark.parametrize("name", ["SIGKILL", "SIGTERM"])
def test_a_stopped_or_killed_program_carries_on(save, log, name):
    command = [sys.executable, "-c", "from questless.cli import main; raise SystemExit(main())"]
    command += ["serve", "baseline", "--save", str(save), "--port", "0"]
    child = subprocess.Popen(command, stdout=subprocess.PIPE, text=True)
    try:
        assert child.stdout is not None
        address = next(line for line in child.stdout if "For code" in line)
        client = Client.__new__(Client)
        client.port = int(address.split(":")[-1].split("/")[0])
        client.post("/v1/step", {"days": 2})
        assert client.act("buy", good="food", qty=3)[0] == 200
        player = client.get("/v1/player")[1]
        child.send_signal(getattr(signal, name))
        child.wait(20)
    finally:
        child.kill()
        child.wait()
        child.stdout.close()
    assert log.exists() == (name == "SIGKILL")  # asked to stop, it leaves one whole save
    with serving("baseline", save=save) as client:
        assert client.get("/v1/world")[1]["day"] == 2
        assert client.get("/v1/player")[1] == player

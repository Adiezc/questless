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
    return tmp_path / "world.json.log"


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
    game.running._actions += 5000
    buy(game)
    assert log.stat().st_size - first - second <= second + 10
    assert not wholes


def test_a_crash_at_any_byte_loses_one_line_at_most(save, log):
    game = town(save)
    buy(game)
    before, size = game.sim.world.state_hash(), log.stat().st_size
    buy(game)
    after, text = game.sim.world.state_hash(), log.read_bytes()
    for cut in range(size, len(text), 9):
        log.write_bytes(text[:cut])
        assert hash_of(save) == before
    log.write_bytes(text[:size] + b"\0" * 40 + b"\n")  # what a power cut can leave
    assert hash_of(save) == before
    log.write_bytes(text)
    assert hash_of(save) == after


@pytest.mark.parametrize("text", [b"", b"\n", b"nonsense\n", b'{"format": "questless-l'])
def test_a_crash_before_the_first_line_leaves_the_save(save, log, text):
    game = town(save)
    log.write_bytes(text)
    assert hash_of(save) == game.sim.world.state_hash()


def test_damage_in_the_middle_is_reported(save, log):
    game = town(save)
    buy(game)
    buy(game)
    lines = log.read_bytes().splitlines(keepends=True)
    log.write_bytes(lines[0] + b"{}\n" + lines[2])
    with pytest.raises(ValueError, match="line 2"):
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
    assert not log.exists() and hash_of(save) == sim.world.state_hash()


def test_a_failed_line_is_made_up_for_by_the_next(save, monkeypatch, capsys):
    game = town(save)

    def full(entry):
        game.running._file.write(b'{"tick')
        raise OSError("No space left on device")

    monkeypatch.setattr(game.running, "_line", full)
    buy(game)
    assert "could not save" in capsys.readouterr().err
    buy(game)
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
        assert (tmp_path / "world.json.log").exists()
        assert len(json.loads(save.read_text())["actions"]) == 0
    assert [p.name for p in tmp_path.iterdir()] == ["world.json"]
    assert len(json.loads(save.read_text())["actions"]) == 1


@pytest.mark.skipif(os.name == "nt", reason="needs SIGKILL")
def test_a_killed_server_carries_on(save, log):
    code = (
        "import sys\n"
        "from questless import bundled\n"
        "from questless.config import load_scenario\n"
        "from questless.server import Game, Server\n"
        "game = Game(load_scenario(bundled.find_scenario('baseline')), save=sys.argv[1])\n"
        "server = Server(game, port=0)\n"
        "game.write_save()\n"
        "print(server.server_address[1], flush=True)\n"
        "server.serve_forever()\n"
    )
    child = subprocess.Popen([sys.executable, "-c", code, str(save)], stdout=subprocess.PIPE)
    try:
        assert child.stdout is not None
        client = Client.__new__(Client)
        client.port = int(child.stdout.readline())
        client.post("/v1/step", {"days": 2})
        assert client.act("buy", good="food", qty=3)[0] == 200
        player = client.get("/v1/player")[1]
        child.send_signal(signal.SIGKILL)
    finally:
        child.kill()
        child.wait()
        child.stdout.close()
    assert log.exists()
    with serving("baseline", save=save) as client:
        assert client.get("/v1/world")[1]["day"] == 2
        assert client.get("/v1/player")[1] == player

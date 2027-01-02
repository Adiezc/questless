# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""A save belongs to one server at a time, and players hear when it can't be written."""

import os
import subprocess
import sys

import pytest

from questless import bundled, persistence
from questless.cli import main
from questless.config import load_scenario
from questless.server import Game, respond

HOLD = """
import sys
from pathlib import Path
from questless.persistence import only_one
with only_one(Path(sys.argv[1])):
    print("held", flush=True)
    sys.stdin.read()
"""


def test_a_second_server_is_turned_away(tmp_path, capsys):
    save = tmp_path / "ours.json"
    other = subprocess.Popen(
        [sys.executable, "-c", HOLD, str(save)], stdin=subprocess.PIPE, stdout=subprocess.PIPE
    )
    try:
        assert other.stdout.readline().strip() == b"held"
        assert main(["serve", "baseline", "--save", str(save), "--port", "0"]) == 2
        assert "in use by another server" in capsys.readouterr().err
        assert not save.exists()
        if hasattr(os, "symlink") and os.name != "nt":
            (tmp_path / "link.json").symlink_to(save)
            with pytest.raises(persistence.InUse), persistence.only_one(tmp_path / "link.json"):
                pass
    finally:
        other.kill()
        other.communicate()
    with persistence.only_one(save):  # the one that died holds nothing
        pass
    assert persistence.belongs(save, tmp_path / "ours.json.lock")


def test_players_hear_when_the_save_cannot_be_written(tmp_path, monkeypatch, capsys):
    config = load_scenario(bundled.find_scenario("baseline"))
    buy = {"action": "buy", "args": {"good": "food", "qty": 1}}
    assert respond(Game(config), "GET", "/v1/world")["saved"] is None
    game = Game(config, save=tmp_path / "w.json")
    game.write_save()
    assert "saved" not in respond(game, "POST", "/v1/actions", buy)
    assert respond(game, "GET", "/v1/world")["saved"] is True

    def full(*_args):
        raise OSError("No space left on device")

    with monkeypatch.context() as broken:
        broken.setattr(persistence.RunningFile, "add", full)
        assert respond(game, "POST", "/v1/actions", buy)["saved"] is False
        assert respond(game, "GET", "/v1/world")["saved"] is False
        broken.setattr(persistence, "write_whole", full)
        assert respond(game, "POST", "/v1/step")["saved"] is False
    assert "saved" not in respond(game, "POST", "/v1/actions", buy)  # it was written after all
    assert respond(game, "GET", "/v1/world")["saved"] is True
    capsys.readouterr()

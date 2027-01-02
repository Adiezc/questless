# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""A copy of a world that opens fast (questless.snapshot)."""

import json
import os
import pickle
import shutil
import subprocess
import sys

import pytest

from questless import Simulation, persistence, snapshot
from questless.bots import ScriptedPlayer
from questless.player import ActionError
from questless.server import SNAPSHOT_FROM, Game
from tests.conftest import SCENARIOS
from tests.unit.test_laws import FED, TAX, carry, town
from tests.unit.test_server import serving

ALL = sorted(p.stem for p in SCENARIOS.glob("*.toml"))


@pytest.fixture
def replays(monkeypatch):
    """How often a save has been replayed from day 0."""
    seen = []
    real = persistence.replay

    def replay(*args, **kwargs):
        seen.append(args[2])
        return real(*args, **kwargs)

    monkeypatch.setattr(persistence, "replay", replay)
    monkeypatch.setattr("questless.audit.replay", replay)
    return seen


def played(name="drought", days=40):
    """A world with a working player in it, and the player."""
    sim = Simulation.from_scenario(SCENARIOS / f"{name}.toml")
    sim.events()
    seat = sim.join("ada") if sim.world.shared else sim
    worker = ScriptedPlayer(seat, "local")
    go_on(sim, worker, days)
    return sim, worker


def go_on(sim, worker, days):
    for _ in range(days):
        worker.act()
        sim.step()


def same(a, b):
    return a.world.state_hash() == b.world.state_hash() and a.events() == b.events()


@pytest.mark.parametrize("name", ALL)
def test_every_world_carries_on_exactly_as_it_would_have(name, tmp_path, replays):
    sim, worker = played(name)
    path = tmp_path / "w.json"
    sim.save(path, quick=True)
    again = Simulation.load(path, quick=True)
    assert same(sim, again) and replays == []
    seat = again.seat("ada") if again.world.shared else again
    twin = ScriptedPlayer(seat, "local")
    twin.sourced = set(worker.sourced)
    go_on(sim, worker, 40)
    go_on(again, twin, 40)
    assert same(sim, again) and replays == []
    assert again.world.actions == sim.world.actions
    again.world.check_invariants()


def test_another_process_opens_it_and_carries_on_the_same(tmp_path):
    """Sets of text are in another order in every process, so nothing may lean on that."""
    sim, _ = played("shared_town")
    path = tmp_path / "w.json"
    sim.save(path, quick=True)
    sim.step(30)
    code = (
        "import sys; from questless import Simulation, persistence; persistence.replay = None\n"
        "sim = Simulation.load(sys.argv[1], quick=True); sim.step(30)\n"
        "print(sim.world.state_hash())"
    )
    for seed in ("1", "2"):
        run = subprocess.run(
            [sys.executable, "-c", code, str(path)],
            capture_output=True,
            text=True,
            check=True,
            env={**os.environ, "PYTHONHASHSEED": seed},
        )
        assert run.stdout.strip() == sim.world.state_hash()


def test_what_came_after_the_copy_is_replayed(tmp_path, replays):
    sim, worker = played()
    path = tmp_path / "w.json"
    sim.save(path, quick=True)
    worker.act()  # more on the same day, too
    sim.caravan("food", 1)
    go_on(sim, worker, 20)
    sim.save(path)
    assert same(Simulation.load(path, quick=True), sim) and replays == []


def test_an_ordinary_load_never_reads_the_copy(tmp_path, replays):
    sim, _ = played()
    path = tmp_path / "w.json"
    sim.save(path, quick=True)
    assert same(Simulation.load(path), sim)
    assert replays and set(replays) == {sim.day}


def _other_code(path, monkeypatch):
    monkeypatch.setattr(snapshot, "_CODE", "another engine")


def _cut(path, monkeypatch):
    path.write_bytes(path.read_bytes()[:-10])


def _one_byte(path, monkeypatch):
    blob = bytearray(path.read_bytes())
    blob[-100] ^= 1
    path.write_bytes(bytes(blob))


def _empty(path, monkeypatch):
    path.write_bytes(b"")


def _of_another_run(path, monkeypatch):
    other = path.with_name("other.json")
    sim, _ = played(days=30)
    sim.caravan("food", 1)
    sim.step(5)
    sim.save(other, quick=True)
    path.write_bytes(snapshot.beside(other).read_bytes())


def _newer(path, monkeypatch):
    other = path.with_name("other.json")
    sim, _ = played(days=60)
    sim.save(other, quick=True)
    path.write_bytes(snapshot.beside(other).read_bytes())


@pytest.mark.parametrize("harm", [_other_code, _cut, _one_byte, _empty, _of_another_run, _newer])
def test_a_copy_that_does_not_fit_is_ignored(harm, tmp_path, replays, monkeypatch):
    sim, _ = played()
    path = tmp_path / "w.json"
    sim.save(path, quick=True)
    harm(snapshot.beside(path), monkeypatch)
    replays.clear()
    assert same(Simulation.load(path, quick=True), sim)
    assert replays


def test_a_changed_save_is_still_caught(tmp_path):
    sim, _ = played()
    path = tmp_path / "w.json"
    sim.save(path, quick=True)
    data = json.loads(path.read_text())
    data["state_hash"] = "0" * 64
    path.write_text(json.dumps(data))
    with pytest.raises(persistence.ReplayMismatch):
        Simulation.load(path, quick=True)


class Harmful:
    def __init__(self, call, *args):
        self.call = (call, args)

    def __reduce__(self):
        return self.call


@pytest.mark.parametrize(
    "harmful",
    [Harmful(os.system, "true"), Harmful(eval, "1"), Harmful(getattr, "", "join")],
)
def test_a_copy_can_never_run_code(harmful):
    with pytest.raises(pickle.UnpicklingError, match="has no place"):
        snapshot._unpickled(pickle.dumps(harmful))


def test_a_player_cannot_leave_or_read_a_copy(tmp_path):
    sim, _ = played("shared_town", days=5)
    for save in (
        lambda: sim.seat("ada").save_snapshot(tmp_path / "w.json"),
        lambda: sim.seat("ada").save(tmp_path / "w.json", quick=True),
    ):
        with pytest.raises(ActionError, match="only whoever runs"):
            save()
    assert not list(tmp_path.iterdir())


def test_a_server_opens_an_old_world_from_its_copy(tmp_path, replays):
    path = tmp_path / "w.json"
    config = Simulation.from_scenario(SCENARIOS / "drought.toml").world.config
    game = Game(config, save=path)
    game.step(SNAPSHOT_FROM - 1)
    assert not snapshot.beside(path).exists()  # a young world opens fast anyway
    game.step(1)
    game.act("caravan", {"good": "food", "qty": 1})
    game.step(3)
    before = game.sim.world.state_hash(), game.events()["events"]
    killed = Game(config, save=path)  # it was never closed, so from the running file
    assert (killed.sim.world.state_hash(), killed.events()["events"]) == before
    game.close()
    assert {p.name for p in tmp_path.iterdir()} == {"w.json", "w.json.snapshot"}
    again = Game(config, save=path)
    assert (again.sim.world.state_hash(), again.events()["events"]) == before
    assert replays == []
    again.restart()
    assert not snapshot.beside(path).exists()


def test_a_server_does_without_a_copy_it_cannot_write(tmp_path, monkeypatch, capsys):
    path = tmp_path / "w.json"
    game = Game(Simulation.from_scenario(SCENARIOS / "drought.toml").world.config, save=path)
    snapshot.beside(path).with_name("w.json.snapshot.part").mkdir()
    game.step(SNAPSHOT_FROM)
    assert "could not write" in capsys.readouterr().err
    game.close()
    assert Simulation.load(path).day == SNAPSHOT_FROM


def test_an_engine_updated_while_a_world_runs_does_not_pass_as_the_new_one(tmp_path):
    """From the review: the copy must name the code that made it, not what is on disk by then."""
    shutil.copytree(SCENARIOS.parent / "src" / "questless", tmp_path / "questless")
    code = (
        "import sys, pathlib; from questless import Simulation, snapshot\n"
        "assert pathlib.Path(snapshot.__file__).is_relative_to(sys.argv[2])\n"
        "rules = pathlib.Path(sys.argv[2], 'questless', 'sim', 'world.py')\n"
        "rules.write_text(rules.read_text() + '\\n# a new rule\\n')\n"
        "sim = Simulation.from_scenario(sys.argv[3]); sim.step(5)\n"
        "sim.save(sys.argv[1], quick=True)"
    )
    path = tmp_path / "w.json"
    args = [str(path), str(tmp_path), str(SCENARIOS / "drought.toml")]
    env = {**os.environ, "PYTHONPATH": str(tmp_path)}
    subprocess.run([sys.executable, "-c", code, *args], check=True, env=env, cwd=tmp_path)
    after = "import sys; from questless import snapshot; print(snapshot._CODE)"
    new = subprocess.run(
        [sys.executable, "-c", after], check=True, env=env, cwd=tmp_path, capture_output=True
    )
    header = json.loads(snapshot.beside(path).read_bytes().split(b"\n", 1)[0])
    assert header["code"] != new.stdout.decode().strip()


def test_only_classes_a_world_is_made_of_are_allowed():
    allowed = snapshot._ours()
    assert not [
        m for m, _ in allowed if not m.startswith((*snapshot._WITH_STATE, "questless.realm"))
    ]
    of_a_realm = {name for module, name in allowed if module == "questless.realm"}
    assert of_a_realm <= set(snapshot._OF_A_REALM)
    for cls in allowed.values():  # none may do anything of its own as it is read
        assert not {"__reduce__", "__reduce_ex__", "__del__"} & vars(cls).keys()


def test_a_save_in_the_game_folder_is_never_shown(tmp_path):
    (tmp_path / "index.html").write_text("a game")
    (tmp_path / "game.js").write_text("its script")
    save = tmp_path / "game"
    save.with_name("game.old").write_text("an older world")
    with serving("shared_town", save=save, game_dir=tmp_path, token="host") as c:
        c.post("/v1/players", {"id": "ada"}, Authorization="Bearer host")
        c.post("/v1/step", {"days": SNAPSHOT_FROM}, Authorization="Bearer host")
        kept = ["game", "game.running", "game.snapshot", "game.keys", "game.old"]
        for name in kept:
            assert (tmp_path / name).exists()
            assert c.raw("GET", f"/{name}")[0] == 404
        assert c.raw("GET", "/")[0] == c.raw("GET", "/game.js")[0] == 200


def test_a_world_with_a_law_that_has_an_aim_opens_from_its_copy(tmp_path, replays):
    sim = town()
    sim.events()
    carry(sim, TAX, 0.1, aim=FED, days=5)
    sim.step(6)
    path = tmp_path / "w.json"
    sim.save(path, quick=True)
    replays.clear()
    again = Simulation.load(path, quick=True)
    sim.step(10)
    again.step(10)
    assert same(sim, again) and replays == []

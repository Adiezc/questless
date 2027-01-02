# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
import dataclasses
import json

import pytest

from questless import Simulation
from questless.cli import main
from questless.config import ConfigError, load_scenario, parse_scenario, to_dict
from questless.player import ActionError
from tests.conftest import SCENARIOS


@pytest.mark.parametrize(
    "name",
    ["baseline", "iron_shortage", "mine_disaster", "drought", "bandits", "legitimacy_spiral"],
)
def test_shipped_scenarios_load_and_round_trip(name):
    cfg = load_scenario(SCENARIOS / f"{name}.toml")
    assert parse_scenario(to_dict(cfg)) == cfg


def test_guilds_without_max_treasury_round_trip():
    """A guild with no treasury ceiling saves and loads again (#48 made the key optional)."""
    cfg = load_scenario(SCENARIOS / "baseline.toml")
    guilds = {
        gid: dataclasses.replace(g, policy=dataclasses.replace(g.policy, max_treasury=None))
        for gid, g in cfg.guilds.items()
    }
    cfg = dataclasses.replace(cfg, guilds=guilds)
    assert parse_scenario(to_dict(cfg)) == cfg


def test_extends_overrides_only_what_it_sets():
    base = load_scenario(SCENARIOS / "baseline.toml")
    iron = load_scenario(SCENARIOS / "iron_shortage.toml")
    assert iron.name == "Iron Shortage" and len(iron.shocks) == 1
    assert iron.professions == base.professions and iron.seed == base.seed


def test_circular_extends_is_rejected(tmp_path):
    (tmp_path / "a.toml").write_text('[scenario]\nextends = "b.toml"\n')
    (tmp_path / "b.toml").write_text('[scenario]\nextends = "a.toml"\n')
    with pytest.raises(ConfigError, match="circular"):
        load_scenario(tmp_path / "a.toml")


def test_cli_run_prints_contracts_with_provenance(capsys):
    assert main(["run", str(SCENARIOS / "iron_shortage.toml"), "--days", "40"]) == 0
    out = capsys.readouterr().out
    assert "guild_supply" in out and "Mine collapse" in out and "escrowed" in out


def test_cli_json_and_replay(tmp_path, capsys):
    save = tmp_path / "s.json"
    args = ["run", str(SCENARIOS / "drought.toml"), "--days", "40", "--json", "--save", str(save)]
    assert main(args) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["contracts"] and data["contracts"][0]["why"]
    assert main(["replay", str(save)]) == 0
    assert "verified" in capsys.readouterr().out


@pytest.mark.parametrize("command", ["run", "replay", "repro", "export"])
@pytest.mark.parametrize("content", [None, "not a scenario {", "{}"])
def test_cli_reports_unusable_files_in_one_line(tmp_path, capsys, command, content):
    """Exit 2, not a traceback. For ``repro`` this matters most: 1 means "bug reproduced"."""
    path = tmp_path / "input.json"
    if content is not None:
        path.write_text(content)
    extra = ["--out", str(tmp_path / "out")] if command == "export" else []
    assert main([command, str(path), *extra]) == 2
    err = capsys.readouterr().err
    assert len(err.strip().splitlines()) == 1


@pytest.mark.parametrize(
    "args",
    [
        ["run", "--days", "-1"],
        ["export", "--days", "-2"],
        ["export", "--days", "0"],
        ["export", "--seeds", "0"],
        ["export", "--seeds", "5-3"],
    ],
)
def test_cli_rejects_runs_that_would_simulate_nothing(tmp_path, args):
    command, *flags = args
    if command == "export":
        flags += ["--out", str(tmp_path / "out")]
    try:
        code = main([command, str(SCENARIOS / "baseline.toml"), *flags])
    except SystemExit as exc:  # argparse's own errors
        code = exc.code
    assert code == 2 and not (tmp_path / "out").exists()


def test_cli_run_causes_prints_tested_causes_only_when_asked(capsys):
    run = ["run", str(SCENARIOS / "iron_shortage.toml"), "--days", "35"]
    assert main(run) == 0
    assert "tested:" not in capsys.readouterr().out
    assert main([*run, "--causes"]) == 0
    assert "tested: Mine collapse: needed." in capsys.readouterr().out
    assert main([*run, "--json"]) == 0
    assert "tested_causes" not in json.loads(capsys.readouterr().out)["contracts"][0]
    assert main([*run, "--json", "--causes"]) == 0
    cause = json.loads(capsys.readouterr().out)["contracts"][0]["tested_causes"][0]
    assert (cause["name"], cause["verdict"], cause["cited"]) == ("Mine collapse", "needed", True)


@pytest.mark.parametrize("world", ["baseline", "three_valleys"])
def test_nowhere_to_save_is_said_before_the_run(tmp_path, capsys, world):
    assert main(["run", world, "--days", "1", "--save", str(tmp_path)]) == 2
    out, err = capsys.readouterr()
    assert not out and "it is a folder" in err and len(err.strip().splitlines()) == 1


def test_a_name_no_file_can_have_is_refused_in_words(capsys):
    assert main(["run", "baseline", "--days", "1", "--save", "a\0b"]) == 2
    assert len(capsys.readouterr().err.strip().splitlines()) == 1


def test_tables_cannot_go_where_a_file_is(tmp_path, capsys):
    (tmp_path / "out").write_text("mine")
    args = ["export", "baseline", "--seeds", "1", "--days", "1", "--out", str(tmp_path / "out")]
    assert main(args) == 2
    assert len(capsys.readouterr().err.strip().splitlines()) == 1


def test_an_id_that_is_not_text_is_refused_in_words():
    with pytest.raises(ActionError, match="no contract"):
        Simulation.from_scenario(SCENARIOS / "baseline.toml").act("accept", contract_id=[])

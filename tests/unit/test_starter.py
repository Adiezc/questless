# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""``questless new``, the built-in worlds by name, and starting ``questless serve``."""

import dataclasses
import re

import pytest

from questless import Simulation, bundled, starter
from questless.cli import main
from questless.config import ConfigError, load_scenario


@pytest.mark.parametrize("template", sorted(starter.TEMPLATES))
def test_a_new_world_is_its_template_plus_a_name_and_troubles(tmp_path, template):
    folder = starter.create(tmp_path / "my-world", template=template)
    mine = load_scenario(folder / "world.toml")
    source = load_scenario(bundled.scenarios()[starter.TEMPLATES[template]])
    assert (mine.name, mine.days, len(mine.shocks)) == ("My world", starter.DAYS, 3)
    same = dict(name=source.name, description=source.description, days=source.days, shocks=())
    assert dataclasses.replace(mine, **same) == source
    text = (folder / "world.toml").read_text()
    assert "extends" not in text and "The baseline has none" not in text
    assert {p.name for p in (folder / "game").iterdir()} == {"index.html", "style.css", "game.js"}
    assert "{title}" not in (folder / "README.md").read_text()


@pytest.mark.parametrize("template", sorted(starter.TEMPLATES))
def test_a_new_world_soon_has_jobs_that_say_why_and_can_pay(tmp_path, template):
    """What a newcomer sees first, on seeds they might pick: a job by day 15 whose explanation
    names the trouble, and plenty over the game that a player with the starting coin can do."""
    path = starter.create(tmp_path / "w", template=template) / "world.toml"
    for seed in range(1, 6):
        sim = Simulation.from_scenario(path, seed=seed)
        trouble = sim.world.config.shocks[0].name.lower()
        first = sim.run_until_contract(15)
        assert first and trouble in " ".join(sim.explain(first)).lower(), seed
        worth_it = set()
        while sim.day < starter.DAYS:
            for c in sim.contracts("open"):
                quote = sim.quote(c.id)
                if quote and quote.profit > 0 and quote.cost <= sim.config.player_wallet:
                    worth_it.add(c.id)
            sim.step()
        assert len(worth_it) >= 10, seed


def test_names(tmp_path):
    odd = 'The "Last" \\ Ångström'
    folder = starter.create(tmp_path / "x", name=odd)
    assert load_scenario(folder / "world.toml").name == odd
    with pytest.raises(ValueError, match="name"):
        starter.create(tmp_path / "y", name="two\nlines")
    assert not (tmp_path / "y").exists()


def test_new_never_writes_over_anything(tmp_path, capsys):
    (tmp_path / "keep.txt").write_text("mine")
    assert main(["new", str(tmp_path)]) == 2
    assert "already exists" in capsys.readouterr().err
    assert [p.name for p in tmp_path.iterdir()] == ["keep.txt"]


def test_cli_new_then_run(tmp_path, capsys):
    assert main(["new", str(tmp_path / "my-town"), "--template", "station"]) == 0
    assert "questless serve" in capsys.readouterr().out
    assert main(["run", str(tmp_path / "my-town" / "world.toml"), "--days", "12", "--brief"]) == 0
    assert "My town" in capsys.readouterr().out


def test_built_in_worlds_by_name(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    assert Simulation.from_scenario("station").config.name == "Meridian Station"
    with pytest.raises(ConfigError, match="built in: .*iron_shortage"):
        Simulation.from_scenario("atlantis")
    assert main(["run", "iron_shortage", "--days", "1"]) == 0
    (tmp_path / "station").write_text("not a world")  # a file of yours wins over a built-in name
    assert main(["run", "station"]) == 2


@pytest.mark.parametrize(
    ("args", "says"),
    [
        (["serve"], "world.toml"),
        (["serve", "atlantis"], "built in"),
        (["serve", "baseline", "--game", "nowhere"], "no index.html"),
        (["serve", "baseline", "--save", "bad.json"], "bad.json"),
        (["serve", "baseline", "--save", "bad.json/save.json"], "could not save"),
        (["serve", "baseline", "--host", "0.0.0.0"], "QUESTLESS_TOKEN"),
        (["serve", "baseline", "--port", "99999"], "could not start"),
    ],
)
def test_serve_says_what_is_wrong_in_one_line(tmp_path, monkeypatch, capsys, args, says):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("QUESTLESS_TOKEN", raising=False)
    (tmp_path / "bad.json").write_text("{}")
    assert main(args) == 2
    err = capsys.readouterr().err
    assert says in err and len(err.strip().splitlines()) == 1


def test_the_game_never_builds_html_from_text():
    """World files can come from strangers, so the starter game may only insert text."""
    script = (bundled.STARTER / "game" / "game.js").read_text()
    assert not re.search(r"innerHTML|outerHTML|insertAdjacentHTML|document\.write|\beval\(", script)

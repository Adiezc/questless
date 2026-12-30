# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""``questless web``. tests/browser_play.py plays the result in a browser; this checks the rest."""

import json
import subprocess
import sys
from html.parser import HTMLParser

import pytest

from questless import Simulation, starter, web
from questless.cli import main
from questless.config import load_scenario, to_dict
from questless.web.page import Page


@pytest.fixture
def folder(tmp_path):
    return starter.create(tmp_path / "mine")


def test_the_page_carries_the_world_and_the_engine(folder, tmp_path):
    out = web.build(folder / "world.toml", folder / "game", tmp_path / "out")
    engine = json.loads((out / web.ENGINE).read_text(encoding="utf-8"))
    assert json.loads(engine["world"]) == json.loads(
        json.dumps(to_dict(load_scenario(folder / "world.toml")))
    )
    html = (out / "index.html").read_text(encoding="utf-8")
    assert html.index(web.SCRIPT) < html.index("game.js")
    assert "SETTINGS_GO_HERE" not in (out / web.SCRIPT).read_text(encoding="utf-8")
    assert "Permission is hereby granted" in (out / "questless-LICENSE.txt").read_text()

    # The engine it carries is complete: run it alone, as the page does, and compare.
    home = tmp_path / "engine"
    for path, text in engine["files"].items():
        (home / path).parent.mkdir(parents=True, exist_ok=True)
        (home / path).write_text(text, encoding="utf-8")
    code = (
        "import json, sys; sys.path.insert(0, sys.argv[1])\n"
        "import questless; assert questless.__file__.startswith(sys.argv[1])\n"
        "from questless.web.page import Page\n"
        "page = Page(json.load(open(sys.argv[2], encoding='utf-8'))['world'])\n"
        "save = json.loads(page.answer('POST', '/v1/step', '{\"days\": 20}'))[2]\n"
        "print(json.loads(save)['state_hash'])"
    )
    run = [sys.executable, "-I", "-S", "-c", code, str(home), str(out / web.ENGINE)]
    hashed = subprocess.run(run, capture_output=True, text=True, check=True).stdout.strip()
    sim = Simulation.from_scenario(folder / "world.toml")
    sim.step(20)
    assert hashed == sim.world.state_hash()


def test_page_answers_and_remembers(folder):
    world = json.dumps(to_dict(load_scenario(folder / "world.toml")))
    page = Page(world)
    status, _, save = json.loads(page.answer("GET", "/v1/world"))
    assert (status, save) == (200, None)
    status, answer, save = json.loads(page.answer("POST", "/v1/step", '{"days": 3}'))
    assert (status, answer["day"]) == (200, 3)
    again = Page(world, save)
    assert not again.lost
    assert json.loads(again.answer("GET", "/v1/world"))[1]["day"] == 3
    events = json.loads(again.answer("GET", "/v1/events?since=1"))[1]["events"]
    assert events == json.loads(page.answer("GET", "/v1/events?since=1"))[1]["events"]
    for damaged in ("{", "{}", save.replace('"state_hash": "', '"state_hash": "0')):
        fresh = Page(world, damaged)
        assert fresh.lost and json.loads(fresh.answer("GET", "/v1/world"))[1]["day"] == 0


@pytest.mark.parametrize(
    ("method", "target", "body", "status"),
    [
        ("GET", "/v1/nothing", None, 404),
        ("GET", "/v1/contracts/C-9", None, 404),
        ("DELETE", "/v1/world", None, 404),
        ("POST", "/v1/step", "[]", 400),
        ("POST", "/v1/step", "{", 400),
        ("POST", "/v1/actions", '{"action": "deliver", "args": {"contract_id": "C-9"}}', 409),
    ],
)
def test_page_refuses_as_the_server_does(folder, method, target, body, status):
    page = Page(json.dumps(to_dict(load_scenario(folder / "world.toml"))))
    got, answer, save = json.loads(page.answer(method, target, body))
    assert (got, save) == (status, None) and answer["error"]["message"]


def test_building_again_replaces_the_page_but_nothing_else(folder, tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(folder)
    assert main(["web"]) == 0
    (folder / "game" / "game.js").write_text("// changed")
    assert main(["web"]) == 0
    assert (folder / "web" / "game.js").read_text() == "// changed"
    capsys.readouterr()
    (tmp_path / "photos").mkdir()
    (tmp_path / "photos" / "cat.jpg").write_text("meow")
    for args, says in (
        (["--out", str(tmp_path / "photos")], "already exists"),
        (["--out", "game/web"], "inside the game"),
        (["--game", "nowhere"], "no index.html"),
        (["atlantis"], "built in"),
    ):
        assert main(["web", *args]) == 2
        err = capsys.readouterr().err
        assert says in err and len(err.strip().splitlines()) == 1
    assert [p.name for p in (tmp_path / "photos").iterdir()] == ["cat.jpg"]


@pytest.mark.parametrize(
    "html",
    [
        "<html><head><SCRIPT type=module src=a.js></SCRIPT></head></html>",
        "<head><title>x</title></head><body></body>",
        "<body><header>x</header><script>1</script></body>",
        "<!doctype html><!-- <head> and <script> come later --><HEAD\n lang=en><script src=a.js>",
    ],
)
def test_the_script_goes_ahead_of_the_games_own(html):
    out = web._with_script(html)
    tag = f'<script src="{web.SCRIPT}"></script>'
    assert out.replace(tag, "").replace("\n", "") == html.replace("\n", "")
    scripts = []
    parser = HTMLParser()
    parser.handle_starttag = lambda name, attrs: (
        scripts.append(dict(attrs).get("src")) if name == "script" else None
    )
    parser.feed(out)
    assert scripts[0] == web.SCRIPT


def test_a_game_with_awkward_files(folder, tmp_path):
    game = folder / "game"
    (tmp_path / "secret.txt").write_text("mine")
    (game / "away").symlink_to(tmp_path / "secret.txt")
    (game / "broken").symlink_to(game / "nothing")
    (game / ".hidden").write_text("mine")
    (game / "style.css").chmod(0o444)
    for _ in range(2):
        out = web.build(folder / "world.toml", game, tmp_path / "out")
    assert not {"away", "broken", ".hidden"} & {p.name for p in out.iterdir()}
    assert (out / "style.css").stat().st_mode & 0o200


def test_a_build_that_stops_partway_can_be_run_again(folder, tmp_path, monkeypatch):
    def stop(*args, **kwargs):
        raise OSError("disk full")

    here = folder / "world.toml", folder / "game", tmp_path / "out"
    with monkeypatch.context() as patched, pytest.raises(OSError):
        patched.setattr(web.shutil, "copytree", stop)
        web.build(*here)
    assert (web.build(*here) / "game.js").exists()


def test_a_fault_in_the_engine_is_not_blamed_on_the_game(folder):
    page = Page(json.dumps(to_dict(load_scenario(folder / "world.toml"))))

    def fault(*args):
        raise ValueError("a bug")

    page.game.step = fault
    with pytest.raises(ValueError, match="a bug"):
        page.answer("POST", "/v1/step", "{}")

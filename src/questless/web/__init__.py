# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""``questless web``: a world and its game as a folder of plain files, with no server to run.

The page loads Python itself, built for browsers by the Pyodide project, and runs this same engine
in it. The game doesn't change: ``boot.js`` answers its requests to ``/v1/`` inside the page."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
from collections.abc import Callable
from pathlib import Path

from questless import __version__, bundled
from questless.config import ConfigError, load_scenario, to_dict

HERE = Path(__file__).resolve().parent
PYODIDE = "https://cdn.jsdelivr.net/npm/pyodide@314.0.8/"
ENGINE = "questless-engine.json"  # also how a folder made earlier is recognised
SCRIPT = "questless-boot.js"


def build(
    scenario: str | Path, game: str | Path, out: str | Path, *, pyodide: str = PYODIDE
) -> Path:
    """Write the page to ``out``, which must be new, empty or made by an earlier build."""
    game, out = Path(game), Path(out)
    loaded = load_scenario(scenario)
    if loaded.players is not None:
        raise ConfigError("this world is for several players, and a page is for one")
    config = to_dict(loaded)  # with everything it extends or uses already in it
    index = game / "index.html"
    if not index.is_file():
        raise ConfigError(f"no index.html in {game}")
    if out.resolve().is_relative_to(game.resolve()):
        raise ConfigError(f"{out} is inside the game's own folder")
    if out.exists() and not (out / ENGINE).is_file() and (not out.is_dir() or any(out.iterdir())):
        raise ConfigError(f"{out} already exists and isn't a page made by questless web")

    world = json.dumps(config, ensure_ascii=False)
    settings = {
        "pyodide": pyodide if pyodide.endswith("/") else pyodide + "/",
        "engine": ENGINE,
        # A changed world starts afresh instead of resuming an old save.
        "save": "questless-" + hashlib.sha256(world.encode()).hexdigest()[:16],
    }
    boot = (HERE / "boot.js").read_text(encoding="utf-8")
    html = _with_script(index.read_text(encoding="utf-8"))

    engine = {"version": __version__, "files": _engine(), "world": world}
    out.mkdir(parents=True, exist_ok=True)
    # First, so that a build that stops partway can be run again.
    (out / ENGINE).write_text(json.dumps(engine), encoding="utf-8")
    shutil.copytree(
        game, out, dirs_exist_ok=True, ignore=_left_out(game), copy_function=shutil.copyfile
    )
    (out / SCRIPT).write_text(
        boot.replace("SETTINGS_GO_HERE", json.dumps(settings)), encoding="utf-8"
    )
    (out / "index.html").write_text(html, encoding="utf-8")
    shutil.copyfile(bundled.root() / "LICENSE", out / "questless-LICENSE.txt")
    return out


def _left_out(game: Path) -> Callable[[str, list[str]], set[str]]:
    """Hidden files, and links that lead out of the game's folder, which the server refuses too."""
    root = game.resolve()

    def ignore(folder: str, names: list[str]) -> set[str]:
        paths = {name: Path(folder, name) for name in names}
        return {
            name
            for name, path in paths.items()
            if name.startswith(".") or not path.exists() or not path.resolve().is_relative_to(root)
        }

    return ignore


def _engine() -> dict[str, str]:
    """The engine's own source, by path. Not the parts that only make sense on a computer."""
    package = bundled.PACKAGE
    skip = {"_bundled", "starter", "__pycache__"}
    return {
        str(p.relative_to(package.parent).as_posix()): p.read_text(encoding="utf-8")
        for p in sorted(package.rglob("*.py"))
        if not skip & set(p.relative_to(package).parts)
    }


def _with_script(html: str) -> str:
    """The game's page with ``boot.js`` ahead of anything else that could run."""
    tag = f'<script src="{SCRIPT}"></script>'
    # Comments may mention tags, so look at a copy where they are blank.
    plain = re.sub(r"<!--.*?-->", lambda found: " " * len(found[0]), html, flags=re.DOTALL)
    for start in (r"<head(\s[^>]*)?>", r"<html(\s[^>]*)?>", r"<!doctype[^>]*>"):
        if found := re.search(start, plain, re.IGNORECASE):
            return html[: found.end()] + "\n" + tag + html[found.end() :]
    return tag + "\n" + html

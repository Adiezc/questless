# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""``questless new``: a folder with a world of your own and a small game that runs on it.

The world is a full copy of a built-in one, not an extension of it, so everything in it can be
read and changed in one file and a later Questless can't change it underneath you."""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

from questless import bundled
from questless.config import load_scenario

HERE = Path(__file__).resolve().parent

# Template name -> the built-in world it copies. Its troubles are in trouble_<name>.toml.
TEMPLATES = {"town": "baseline", "station": "station"}

DAYS = 60

HEADER = """\
# {title}: your own Questless world, copied from the built-in "{source}" world.
# Change anything here, then run `questless serve` again. The guide to every part is
# https://github.com/Adiezc/questless/blob/main/docs/MAKE_A_WORLD.md
#
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado, for the parts copied from Questless.

[scenario]
name = {name}
description = {description}
seed = 42                         # change this for a different town with the same rules
days = {days}                         # how long the game lasts
guilds = true

# Take the marks off these lines to sign your work: the game lists everyone in it.
# [credit]
# name = {name}
# by = "Your name"
# licence = "MIT"
"""


def create(directory: str | Path, *, template: str = "town", name: str | None = None) -> Path:
    """Write the starter into a new or empty ``directory`` and return it."""
    folder = Path(directory)
    if folder.exists() and (not folder.is_dir() or any(folder.iterdir())):
        raise ValueError(f"{folder} already exists and isn't an empty folder")
    title = (name or re.sub(r"[-_\s]+", " ", folder.resolve().name)).strip()
    if not title or not title.isprintable():
        raise ValueError("the world needs a name: use --name")
    if name is None:
        title = title[:1].upper() + title[1:]
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "world.toml").write_text(_world(template, title), encoding="utf-8")
    load_scenario(folder / "world.toml")  # never hand over a world that doesn't load
    shutil.copytree(HERE / "game", folder / "game")
    readme = (HERE / "README.template.md").read_text(encoding="utf-8")
    (folder / "README.md").write_text(readme.replace("{title}", title), encoding="utf-8")
    return folder


def _world(template: str, title: str) -> str:
    source = TEMPLATES[template]
    text = bundled.scenarios()[source].read_text(encoding="utf-8")
    # Everything up to the end of the [scenario] table is replaced; the rest is kept as it is.
    _, _, rest = text.partition("[scenario]\n")
    _, _, rest = rest.partition("\n\n")
    rest = re.sub(r"\n# Scheduled shocks\..*?\n(?=\n|\Z)", "", rest, flags=re.DOTALL)
    header = HEADER.format(
        title=title,
        source=source,
        name=json.dumps(title, ensure_ascii=False),
        description=json.dumps("A world of your own.", ensure_ascii=False),
        days=DAYS,
    )
    trouble = (HERE / f"trouble_{template}.toml").read_text(encoding="utf-8")
    return f"{header}\n{rest.strip()}\n\n{trouble}"

# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""Every file in community/ is tested here just by being there, so contributors don't write tests.

A failure says what to change in the file. `uv run questless check <file>` says more about how the
world behaves; that part is advice, and nothing here fails a world for being harsh.
"""

import re

import pytest

from questless.check import check, is_piece
from questless.config import read_toml
from tests.conftest import SCENARIOS

ROOT = SCENARIOS.parent
COMMUNITY = ROOT / "community"
FILES = sorted(COMMUNITY.rglob("*.toml"))
FOLDERS = {"worlds", "institutions", "crises"}


def _id(path) -> str:
    return path.relative_to(COMMUNITY).as_posix()


def test_there_are_examples_of_each_kind_to_copy():
    assert {p.parent.name for p in FILES} == FOLDERS


@pytest.mark.parametrize("path", FILES, ids=_id)
def test_the_file_is_in_the_right_place(path):
    assert path.parent.parent == COMMUNITY and path.parent.name in FOLDERS, (
        f"put it in one of community/{{{','.join(sorted(FOLDERS))}}}/"
    )
    assert re.fullmatch(r"[a-z][a-z0-9_]*\.toml", path.name), (
        "name the file in lowercase letters, digits and underscores, such as last_wells.toml"
    )
    assert is_piece(path) == (path.parent.name != "worlds"), (
        "files with a [scenario] are worlds and go in community/worlds/; the rest are pieces"
    )


@pytest.mark.parametrize("path", FILES, ids=_id)
def test_the_file_says_who_made_it(path):
    credit = read_toml(path).get("credit", {})
    assert {"by", "licence", "about"} <= credit.keys(), (
        "add a [credit] table with by (your name or handle), licence and about (one line)"
    )
    assert credit["licence"] == "MIT", "everything in this repository is shared under MIT"


@pytest.mark.parametrize("path", FILES, ids=_id)
def test_the_file_only_uses_files_from_this_repository(path):
    data = read_toml(path)
    scenario = data.get("scenario", {})
    uses = [u if isinstance(u, str) else u["piece"] for u in scenario.get("uses", [])]
    for other in filter(None, [scenario.get("extends"), data["credit"].get("fits"), *uses]):
        assert (path.parent / other).resolve().is_relative_to(ROOT), f"{other} is somewhere else"


@pytest.mark.parametrize("path", FILES, ids=_id)
def test_the_world_runs_and_keeps_the_engines_guarantees(path):
    report = check(path, seeds=2, days=90)
    assert report.ok, report.render()

# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""Files that ship with Questless but aren't code: the built-in worlds, the dashboard and the
starter game. An installed copy keeps the first two in ``questless/_bundled``; a source checkout
uses the repository's own ``scenarios/`` and ``app/``."""

from __future__ import annotations

import re
from pathlib import Path

from questless.config import ConfigError

PACKAGE = Path(__file__).resolve().parent
STARTER = PACKAGE / "starter"


def root() -> Path:
    """The directory that holds ``scenarios/`` and ``app/``."""
    installed = PACKAGE / "_bundled"
    return installed if installed.is_dir() else PACKAGE.parents[1]


def scenarios() -> dict[str, Path]:
    """The built-in worlds by name, such as ``iron_shortage``."""
    return {p.stem: p for p in sorted((root() / "scenarios").glob("*.toml"))}


def find_scenario(scenario: str | Path) -> Path:
    """A file if there is one at ``scenario``, otherwise the built-in world of that name. A real
    file always wins, so a built-in name can't hide one of yours."""
    path = Path(scenario)
    if path.is_file() or not re.fullmatch(r"[a-z0-9_]+", str(scenario)):
        return path  # a missing path is reported by the loader
    built_in = scenarios()
    if str(scenario) not in built_in:
        raise ConfigError(
            f"no file or built-in world called {str(scenario)!r}; built in: {', '.join(built_in)}"
        )
    return built_in[str(scenario)]


def realms() -> dict[str, Path]:
    """The built-in realms of several towns by name, such as ``three_valleys``."""
    return {p.stem: p for p in sorted((root() / "scenarios" / "realms").glob("*.toml"))}


def find_realm(realm: str | Path) -> Path:
    """``find_scenario`` for realms."""
    path = Path(realm)
    if path.is_file() or not re.fullmatch(r"[a-z0-9_]+", str(realm)):
        return path
    built_in = realms()
    if str(realm) not in built_in:
        raise ConfigError(
            f"no file or built-in realm called {str(realm)!r}; built in: {', '.join(built_in)}"
        )
    return built_in[str(realm)]

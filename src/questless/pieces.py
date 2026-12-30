# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""Reusable pieces: small TOML files that add something to a world, such as a bank or a crisis.

    [scenario]
    extends = "../../scenarios/baseline.toml"
    uses = [
        "../institutions/credit_union.toml",
        { piece = "../crises/raiders.toml", rename = { mine = "ice_field" } },
    ]

A piece is part of a scenario file: any of its tables except ``[scenario]``. It is added to the
world the file extends, and the file's own settings are applied last, so a world can adjust what it
uses. A piece can add a bank or set a tax rate. It can't alter a good, an institution or anything
else the world already names, and two pieces can't set the same value, because otherwise the order
of a list would quietly decide whose work counts.

Any file can carry ``[credit]``. Loading a world collects the credit of every file it was built
from, so whoever ships it can name them all: see ``Simulation.credits()``.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict
from pathlib import Path
from typing import Any

from questless.config import ConfigError, ScenarioConfig, _deep_merge, _keys, read_toml

# Tables whose entries are things with a name of their own, and what each needs to be complete. A
# piece may add one, not alter one. A world may adjust one a piece added, by setting part of it.
NAMED: dict[str, frozenset[str]] = {
    "goods": frozenset({"base_price", "price_floor", "price_ceiling"}),
    "sites": frozenset(),
    "professions": frozenset({"count", "site", "wallet", "tool_condition"}),
    "guilds": frozenset({"name", "professions", "treasury", "dues_rate", "policy"}),
    "institutions": frozenset({"name", "treasury", "staff", "if_it_fails"}),
    "outside": frozenset(),
    "story.pressures": frozenset({"name", "effect", "factor", "days"}),
}
# Words for people to read. ``rename`` is for ids, so it leaves these alone.
WORDS = frozenset({"name", "title", "description"})


def add_pieces(
    base: dict[str, Any], uses: Any, folder: Path, where: str, own: Mapping[str, Any]
) -> tuple[dict[str, Any], dict[str, list[Any]], list[dict[str, Any]]]:
    """``base`` with every piece's tables added; the lists (shocks) the pieces bring, side by
    side; and the pieces' credits in order. ``own`` is what the world's file itself says: it is
    merged later, but a piece can't share a name with something the file defines."""
    if not isinstance(uses, list):
        raise ConfigError(f"{where}: scenario.uses: expected a list of pieces")
    out = base
    added: dict[str, list[Any]] = {}
    credits: list[dict[str, Any]] = []
    set_by: dict[tuple[str, ...], str] = {}
    for use in uses:
        path, rename = _use(use, where)
        piece = read_toml((folder / path).resolve())
        if "scenario" in piece:
            raise ConfigError(
                f"{where}: {path} is a whole world, not a piece (it has [scenario]); "
                "use extends for that"
            )
        if "credits" in piece:
            raise ConfigError(f"{path}: credits: the engine writes these; use [credit] in a file")
        credits += take_credit(piece, path)
        piece = _renamed(piece, rename, path)
        for table, needs in NAMED.items():
            for name, entry in _table(piece, table, path).items():
                if needs and not (isinstance(entry, Mapping) and needs <= entry.keys()):
                    raise ConfigError(
                        f"{path}: {table}.{name} is only part of one (it needs "
                        f"{', '.join(sorted(needs))}); a piece adds whole things and can't "
                        "change the world's own"
                    )
                mine = _table(own, table, where).get(name)
                defined = needs and isinstance(mine, Mapping) and needs <= mine.keys()
                if name in _table(out, table, where) or defined:
                    raise ConfigError(
                        f"{where}: {path} adds {table}.{name}, but there already is one; "
                        f'give it another name with rename = {{ {name} = "..." }}'
                    )
        for key in _leaves(piece):
            if key in set_by:
                raise ConfigError(
                    f"{where}: {set_by[key]} and {path} both set {'.'.join(key)}; use only one"
                )
            set_by[key] = path
        brought = {k: v for k, v in piece.items() if isinstance(v, list)}
        for table, entries in brought.items():
            # The file's own list replaces its parent's, so only one of them will be there.
            there = own if table in own else out
            here = [*_list(there, table, where), *added.get(table, [])]
            for entry in entries:
                if entry in here:
                    label = entry.get("name", table) if isinstance(entry, Mapping) else table
                    raise ConfigError(
                        f"{where}: {label!r} from {path} is in this world already; "
                        "use each piece once"
                    )
            added.setdefault(table, []).extend(entries)
        out = _deep_merge(out, {k: v for k, v in piece.items() if k not in brought})
    return out, added, credits


def take_credit(data: dict[str, Any], where: str) -> list[dict[str, Any]]:
    """Remove ``[credit]`` from a file's data and return what goes into the world's credits."""
    if "credit" not in data:
        return []
    credit = data.pop("credit")
    scenario = data.get("scenario", {})
    if isinstance(credit, Mapping) and isinstance(scenario, Mapping) and "name" in scenario:
        credit = {"name": scenario["name"], **credit}
    _keys(
        credit,
        f"{where}: credit",
        required={"name", "by", "licence"},
        optional={"url", "about", "fits"},
    )
    return [{k: credit[k] for k in ("name", "by", "licence", "url") if k in credit}]


ENGINE = {
    "name": "Questless",
    "by": "Adrian Diez Cuadrado and contributors",
    "licence": "MIT",
    "url": "https://github.com/Adiezc/questless",
}


def credits(cfg: ScenarioConfig) -> list[dict[str, str]]:
    """The engine, then everyone whose files the world was built from."""
    return [dict(ENGINE), *({k: v for k, v in asdict(c).items() if v} for c in cfg.credits)]


def _use(use: Any, where: str) -> tuple[str, dict[str, str]]:
    if isinstance(use, str):
        return use, {}
    at = f"{where}: scenario.uses"
    _keys(use, at, required={"piece"}, optional={"rename"})
    rename = use.get("rename", {})
    if not isinstance(use["piece"], str):
        raise ConfigError(f"{at}: piece must be the path of a file")
    if not isinstance(rename, Mapping) or not all(isinstance(v, str) for v in rename.values()):
        raise ConfigError(f'{at}: rename must look like {{ old_name = "new_name" }}')
    return use["piece"], dict(rename)


def _table(data: Mapping[str, Any], table: str, where: str) -> Mapping[str, Any]:
    found: Any = data
    for part in table.split("."):
        found = found.get(part, {})
        if not isinstance(found, Mapping):
            raise ConfigError(f"{where}: {table}: expected a table")
    return found


def _list(data: Mapping[str, Any], table: str, where: str) -> list[Any]:
    found = data.get(table, [])
    if not isinstance(found, list):
        raise ConfigError(f"{where}: {table}: expected a list, written as [[{table}]]")
    return found


def _renamed(piece: dict[str, Any], rename: Mapping[str, str], where: str) -> dict[str, Any]:
    """The piece with its ids changed: table keys, and text that is exactly an old name."""
    used = set()

    def swap(word: str) -> str:
        if word in rename:
            used.add(word)
        return rename.get(word, word)

    def walk(value: Any) -> Any:
        if isinstance(value, Mapping):
            out: dict[str, Any] = {}
            for k, v in value.items():
                key = swap(k)
                if key in out:
                    raise ConfigError(f"{where}: rename gives two things the name {key!r}")
                out[key] = v if k in WORDS else walk(v)
            return out
        if isinstance(value, list):
            return [walk(v) for v in value]
        return swap(value) if isinstance(value, str) else value

    out = {table: walk(content) for table, content in piece.items()}
    if unused := sorted(rename.keys() - used):
        raise ConfigError(f"{where}: rename: this piece never mentions {', '.join(unused)}")
    return out


def _leaves(piece: Mapping[str, Any]) -> list[tuple[str, ...]]:
    """The path of every single value a piece sets. Top-level lists add up, so they don't count."""
    out: list[tuple[str, ...]] = []

    def walk(value: Any, path: tuple[str, ...]) -> None:
        if isinstance(value, Mapping):
            for k, v in value.items():
                walk(v, (*path, k))
        elif len(path) > 1:
            out.append(path)

    walk(piece, ())
    return out

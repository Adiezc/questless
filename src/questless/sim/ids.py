# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""Interned string ids for the things a scenario defines: goods, professions and sites.

A scenario file decides which goods, professions and sites exist, so they can't be enums. They
stay distinct types, so a site can't be passed where a good is expected, and each id is interned:
``Asset("plasma") is Asset("plasma")``, which keeps comparisons with ``is`` valid. Creating an id
does not check that a scenario declares it; ``config`` and ``player`` do that at the edges.
"""

from __future__ import annotations

from typing import Any, ClassVar, Self


class Id(str):
    """A string with one shared instance per value in each subclass."""

    __slots__ = ()
    _known: ClassVar[dict[str, Any]]

    def __init_subclass__(cls) -> None:
        cls._known = {}

    def __new__(cls, value: str) -> Self:
        # Copying and unpickling come through here too, so they return the shared instance.
        found: Self | None = cls._known.get(value)
        if found is None:
            found = cls._known[value] = str.__new__(cls, value)
        return found

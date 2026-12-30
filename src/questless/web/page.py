# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""Runs inside a page made by ``questless web``, where ``boot.js`` calls it."""

from __future__ import annotations

import json
from http import HTTPStatus

from questless import persistence
from questless.api import Simulation, UnknownIdError
from questless.config import parse_scenario
from questless.server import ApiError, Game, respond


class Page:
    def __init__(self, world: str, saved: str | None = None) -> None:
        self.game = Game(parse_scenario(json.loads(world), source="world"))
        self.lost = False  # a world was saved but can't be continued
        if saved:
            try:
                sim = Simulation(persistence.from_save(json.loads(saved)))
                sim.events()
            except Exception:  # damaged, or from another version: start again
                self.lost = True
                return
            self.game.sim = sim

    def answer(self, method: str, target: str, body: str | None = None) -> str:
        """``[status, answer, save]`` as JSON. ``save`` is null when nothing can have changed."""
        try:
            data = json.loads(body) if body else {}
        except (ValueError, RecursionError):
            data = None
        if not isinstance(data, dict):
            return _problem(HTTPStatus.BAD_REQUEST, "bad_request", "the body isn't a JSON object")
        try:
            result = respond(self.game, method, target, data)
        except ApiError as exc:
            return _problem(exc.status, exc.code, str(exc))
        except UnknownIdError as exc:
            return _problem(HTTPStatus.NOT_FOUND, "not_found", str(exc))
        save = json.dumps(persistence.to_save(self.game.sim.world)) if method == "POST" else None
        return json.dumps([200, result, save])


def _problem(status: HTTPStatus, code: str, message: str) -> str:
    return json.dumps([int(status), {"error": {"code": code, "message": message}}, None])

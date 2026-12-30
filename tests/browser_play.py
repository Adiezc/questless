# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""Play the starter game in a real browser. CI runs it; pytest doesn't collect it, because it needs
Playwright and a browser:

    uv run --with playwright==1.66.1 python tests/browser_play.py

It uses the installed Google Chrome, or the browser whose path is in ``CHROME``. The page made by
``questless web`` loads Python from the internet, as a player's would, or from the unpacked
``pyodide`` npm package whose path is in ``PYODIDE``."""

import functools
import json
import os
import shutil
import tempfile
import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from playwright.sync_api import Page, sync_playwright

from questless import persistence, starter, web
from questless.config import load_scenario
from questless.server import Game, Server

NASTY = "<img src=x onerror=alert(1)>"


def idle(page: Page) -> None:
    page.wait_for_function("!document.body.hasAttribute('aria-busy')")


def press(page: Page, button) -> None:
    button.click()
    idle(page)


def number(page: Page, label: str) -> int:
    text = page.locator("#purse div", has_text=label).locator("dd").inner_text()
    return int(text.replace("−", "-"))


def focused(page: Page) -> str:
    return page.evaluate("document.activeElement.dataset.key ?? document.activeElement.id")


def play_through(page: Page, game: Game) -> None:
    """Take every job worth taking for the whole game, and check the page against the world."""
    press(page, page.get_by_role("button", name="Wait until someone does"))
    while game.sim.day < starter.DAYS:
        for _ in range(20):  # more than there could be to do in a day
            deliver = page.get_by_role("button", name="Deliver", exact=True)
            order = page.locator(".job.mine button.main", has_text="Order")
            take = page.locator(".job", has_text="Profit").get_by_role("button", name="Take the")
            if deliver.count():
                press(page, deliver.first)
            elif order.count() and "costs" not in page.inner_text("#message"):
                press(page, order.first)
            elif take.count() and page.locator(".job.mine").count() < 2:
                press(page, take.first)
            else:
                break
        coin = game.sim.player()["coin"]
        assert number(page, "Coin") == coin
        assert number(page, "Made") == coin - game.config.player_wallet
        press(page, page.locator("#next"))
        assert f"Day {game.sim.day}" in page.inner_text("#situation")
    delivered = sum(e["type"] == "contract.delivered" for e in game.sim.events())
    assert delivered >= 5, delivered
    assert f"You helped {delivered} times" in page.inner_text("#ending")
    press(page, page.get_by_role("button", name="Start again from day 0"))
    assert game.sim.day == 0 and "Day 0 of" in page.inner_text("#situation")
    assert page.locator("#ending").is_hidden() and not page.locator("#news li").count()


def keyboard_keeps_its_place(page: Page, game: Game) -> None:
    page.locator("#next").focus()
    before = game.sim.day
    for _ in range(3):
        page.keyboard.press("Enter")
        idle(page)
    assert game.sim.day == before + 3 and focused(page) == "next"
    while not page.get_by_role("button", name="Take the job").count():
        press(page, page.locator("#next"))
    page.get_by_role("button", name="Take the job").first.focus()
    page.keyboard.press("Enter")
    idle(page)
    assert "C-0001" in focused(page), focused(page)


def recovers_when_the_world_goes_quiet(page: Page) -> None:
    page.route("**/v1/world", lambda route: route.abort())
    page.wait_for_function("document.getElementById('message').textContent.includes('answering')")
    page.unroute("**/v1/world")
    page.wait_for_function("document.getElementById('message').textContent === ''")


def catches_up_with_a_day_that_passed_while_reading(page: Page, game: Game) -> None:
    moved = []

    def pass_a_day(route) -> None:
        if not moved:  # after the page has read the world, before it reads the events
            moved.append(game.advance())
        route.continue_()

    page.route("**/v1/events*", pass_a_day)
    press(page, page.locator("#next"))
    assert moved
    page.wait_for_function(
        "day => document.getElementById('situation').textContent.startsWith(`Day ${day} `)",
        arg=game.sim.day,
    )
    page.unroute("**/v1/events*")


class Quiet(SimpleHTTPRequestHandler):
    def log_message(self, format, *args) -> None:
        pass


def plays_as_a_web_page(browser, folder: Path) -> None:
    """The same game with no server, and the engine in the page agrees with this one exactly."""
    local = os.environ.get("PYODIDE")
    where = {"pyodide": "pyodide/"} if local else {}
    out = web.build(folder / "world.toml", folder / "game", folder / "web", **where)
    if local:
        shutil.copytree(local, out / "pyodide")
    files = ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Quiet, directory=out))
    threading.Thread(target=files.serve_forever, daemon=True).start()
    page = browser.new_page(viewport={"width": 390, "height": 800})
    page.set_default_timeout(90_000)
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(f"http://localhost:{files.server_address[1]}")
    page.wait_for_selector(".good")
    press(page, page.get_by_role("button", name="Wait until someone does"))
    press(page, page.get_by_role("button", name="Take the job").first)
    press(page, page.locator(".job.mine button.main", has_text="Order").first)
    for _ in range(3):
        press(page, page.locator("#next"))
    press(page, page.get_by_role("button", name="Deliver", exact=True).first)
    assert "paid" in page.inner_text("#message")
    before = page.inner_text("header")

    ways = """async () => {
      const calls = [["/v1/world"], [location.origin + "/v1/world?x=1"],
        [new URL("/v1/world", location), null],
        [new Request("/v1/step", {method: "post", body: "[]"})],
        ["/v1/step", {method: "post", body: new Blob(["[]"])}], ["index.html"]];
      return Promise.all(calls.map(async (call) => (await fetch(...call)).status));
    }"""
    assert page.evaluate(ways) == [200, 200, 200, 400, 400, 200]  # however a game writes it

    page.reload()
    page.wait_for_selector(".good")
    assert page.inner_text("header") == before  # it remembered
    [save] = page.evaluate("Object.values(localStorage)")
    here = persistence.from_save(json.loads(save))  # raises if this engine disagrees
    assert here.actions and f"Day {here.tick} " in before
    assert not errors, errors

    # A save it can't continue is set aside, not written over.
    page.evaluate("for (const key of Object.keys(localStorage)) localStorage.setItem(key, '{}')")
    page.reload()
    page.wait_for_selector(".good")
    assert "Day 0 " in page.inner_text("header")
    assert page.evaluate("Object.keys(localStorage).some((key) => key.endsWith('-old'))")

    page.route("**/pyodide.asm.wasm", lambda route: route.abort())  # it says so, and doesn't hang
    page.reload()
    page.wait_for_function("document.querySelector('#message').textContent.includes('connection')")
    files.shutdown()


def main() -> None:
    chrome = os.environ.get("CHROME")
    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
        launch = {"executable_path": chrome} if chrome else {"channel": "chrome"}
        browser = pw.chromium.launch(**launch)
        for template in starter.TEMPLATES:
            folder = starter.create(Path(tmp) / template, template=template, name=NASTY)
            game = Game(load_scenario(folder / "world.toml"))
            server = Server(game, port=0, game_dir=folder / "game")
            threading.Thread(target=server.serve_forever, daemon=True).start()
            page = browser.new_page(viewport={"width": 390, "height": 800})
            page.set_default_timeout(15_000)
            errors: list[str] = []
            page.on("pageerror", lambda e, errors=errors: errors.append(str(e)))
            page.on("dialog", lambda d, errors=errors: (errors.append(d.message), d.dismiss()))
            page.goto(server.url)
            page.wait_for_selector(".good")
            assert page.inner_text("h1") == NASTY and not page.locator("h1 img").count()
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            play_through(page, game)
            keyboard_keeps_its_place(page, game)
            recovers_when_the_world_goes_quiet(page)
            catches_up_with_a_day_that_passed_while_reading(page, game)
            assert not errors, errors
            server.shutdown()
            server.server_close()
            print(f"{template}: played through")
        plays_as_a_web_page(browser, Path(tmp) / "town")
        print("web page: played, reloaded, and matches this engine")
        browser.close()


if __name__ == "__main__":
    main()

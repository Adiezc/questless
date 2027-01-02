# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""Command-line entry point.

questless new my-world                                # start your own world and game
questless serve                                       # let a game connect to it
questless run iron_shortage                           # contracts and why they exist
questless run scenarios/drought.toml --days 60 --json
questless run scenarios/drought.toml --tales          # its most dramatic true stories
questless run scenarios/drought.toml --causes         # and which shocks each one needed
questless run scenarios/storytellers_town.toml --story scenarios/stories/first_frost.toml
questless run three_valleys                           # a realm of several towns that trade
questless run scenarios/baseline.toml --save saves/base.json
questless replay saves/base.json                      # rebuild and verify a save
questless diff --base origin/main                     # economy impact of your changes
questless export scenarios/iron_shortage.toml --seeds 20 --out data/   # CSV tables for research
questless check my_world.toml                         # does this world or piece hold up?
questless credits my_world.toml                       # everyone to thank for it
questless promise my_world.toml                       # what its players are owed if you stop
questless ark make save.json --out world.ark          # the whole world in one file, to carry on
questless ark keep https://harbour.example --out harbour.ark   # a fresh copy of a world you play in
questless demo                                        # open the interactive dashboard
"""

from __future__ import annotations

import argparse
import contextlib
import dataclasses
import io
import json
import math
import os
import shlex
import signal
import sys
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any, TextIO
from urllib.parse import urlsplit

from questless import __version__, ark, bugreport, bundled, keeping, promise, starter
from questless.api import Simulation
from questless.config import ConfigError, one_line, read_toml
from questless.persistence import ReplayMismatch
from questless.player import ActionError
from questless.realm import FORMAT as REALM_FORMAT
from questless.realm import Realm
from questless.story import PlannedPress, StoryPlan, load_plan

# What an unreadable, malformed or wrong kind of input file raises while it is loaded.
# ConfigError and the JSON and TOML decoding errors are ValueErrors.
BAD_INPUT = (
    OSError,
    ValueError,
    KeyError,
    TypeError,
    AttributeError,
    OverflowError,  # a number with hundreds of digits
    RecursionError,  # lists nested thousands deep
)


def _days(text: str) -> int:
    if (days := int(text)) < 0:
        raise argparse.ArgumentTypeError("must be >= 0")
    return days


def _seconds(text: str) -> float:
    if not 0.1 <= (seconds := float(text)) <= 86_400 * 7:
        raise argparse.ArgumentTypeError("must be from 0.1 seconds to a week")
    return seconds


def _minutes(text: str) -> float:
    if not 0.1 <= (minutes := float(text)) <= 60 * 24 * 7:
        raise argparse.ArgumentTypeError("must be from 0.1 minutes to a week")
    return minutes


def _count(text: str) -> int:
    if (n := int(text)) < 1:
        raise argparse.ArgumentTypeError("must be >= 1")
    return n


def _bad_input(path: str, exc: Exception, tried: str = "read") -> int:
    detail = f"missing {exc}" if isinstance(exc, KeyError) else exc
    print(one_line(f"could not {tried} {path}: {detail}"), file=sys.stderr)
    return 2


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="questless", description="Emergent quests from living worlds."
    )
    parser.add_argument("--version", action="version", version=f"questless {__version__}")
    sub = parser.add_subparsers(dest="command")

    run = sub.add_parser("run", help="run a scenario headless and list its contracts")
    run.add_argument(
        "scenario", help="a built-in world's name, a path to a .toml, or the save of a realm"
    )
    run.add_argument(
        "--days", type=_days, help="days to simulate (default: the scenario's, or 1 from a save)"
    )
    run.add_argument("--seed", type=int, help="override the scenario seed")
    run.add_argument("--json", action="store_true", help="machine-readable output")
    run.add_argument("--save", metavar="PATH", help="write a save file at the end")
    run.add_argument(
        "--story",
        metavar="TOML",
        help="play a storyteller's plan of pressures on the world (docs/STORY_DESK.md)",
    )
    run.add_argument(
        "--tales",
        action="store_true",
        help="tell the run's ten most dramatic true stories instead of listing every quest",
    )
    run.add_argument("--brief", action="store_true", help="omit provenance chains")
    run.add_argument(
        "--causes",
        action="store_true",
        help="test which shocks each contract needed, by replaying the run without them "
        "(several replays per shock)",
    )

    rep = sub.add_parser("replay", help="replay a save file and verify it reproduces exactly")
    rep.add_argument("save")

    dif = sub.add_parser(
        "diff",
        help="compare the economy against another commit (exit 1 on a failed check)",
    )
    dif.add_argument("--base", default="origin/main", help="git ref to compare against")
    dif.add_argument("--seeds", type=_count, default=10, help="seeds per scenario (default 10)")
    dif.add_argument("--days", type=_count, help="days per run (default: each scenario's own)")
    dif.add_argument("--workers", type=int, default=0, help="processes (default: one per CPU)")
    dif.add_argument("--out", default=".", help="where to write economy-diff.md and .json")
    dif.add_argument("--gates", help="gates file (default: .questless/ci.toml if present)")

    rp = sub.add_parser(
        "repro",
        help="replay a bug report and check its observation "
        "(exit 0 not reproduced, 1 reproduced, 2 replay mismatch or unreadable report)",
    )
    rp.add_argument("report")

    exp = sub.add_parser(
        "export", help="run a scenario and its policy arms over many seeds, as CSV for research"
    )
    exp.add_argument("scenario", help="a built-in world or a .toml (the `base` arm)")
    exp.add_argument(
        "--policy",
        action="append",
        default=[],
        metavar="TOML",
        help="a policy that extends the scenario; one more arm each (repeatable)",
    )
    exp.add_argument(
        "--seeds", default="10", help="'20' for seeds 1-20, or '5-9', or '3,7,11' (default 10)"
    )
    exp.add_argument("--days", type=_count, help="days per run (default: the scenario's)")
    exp.add_argument(
        "--player",
        choices=("local", "importer"),
        help="put a scripted player in every run, so quests get delivered (adds player_days.csv)",
    )
    exp.add_argument(
        "--transactions",
        action="store_true",
        help="also write every ledger entry to transactions.csv (several hundred rows a day)",
    )
    exp.add_argument("--out", default="export", help="directory for the tables (default export/)")

    new = sub.add_parser("new", help="start your own world, with a small game that runs on it")
    new.add_argument("directory", help="folder to create, such as my-world")
    new.add_argument(
        "--template",
        choices=sorted(starter.TEMPLATES),
        default="town",
        help="what to start from: a fantasy town or a space station (default town)",
    )
    new.add_argument("--name", help="what to call the world (default: from the folder's name)")

    srv = sub.add_parser("serve", help="run a world or a realm that a game can connect to")
    srv.add_argument(
        "scenario",
        nargs="?",
        help="a built-in world's name, or a path to a .toml (default world.toml, or the save alone "
        "if there is none)",
    )
    srv.add_argument(
        "--game",
        metavar="DIR",
        help="folder with a web game to serve (default: the 'game' folder beside the world)",
    )
    srv.add_argument("--save", metavar="FILE", help="keep the world in FILE and resume from it")
    srv.add_argument(
        "--day-every",
        type=_seconds,
        metavar="SECONDS",
        help="let a day pass every SECONDS (default: days pass when the game says so)",
    )
    srv.add_argument(
        "--when-ready",
        type=_minutes,
        metavar="MINUTES",
        help="in a world for several players, end the day once everyone who did something in the "
        "last MINUTES says they're done",
    )
    srv.add_argument("--port", type=int, default=8777, help="default 8777")
    srv.add_argument(
        "--host",
        default="127.0.0.1",
        help="address to listen on; anything but this computer needs QUESTLESS_TOKEN set",
    )
    srv.add_argument(
        "--allow-origin",
        action="append",
        default=[],
        metavar="URL",
        help="let a web game served from another address connect (repeatable)",
    )

    web = sub.add_parser("web", help="turn a world and its game into a web page with no server")
    web.add_argument(
        "scenario", nargs="?", default="world.toml", help="a .toml (default world.toml)"
    )
    web.add_argument(
        "--game", metavar="DIR", help="the web game (default: the 'game' folder beside the world)"
    )
    web.add_argument("--out", default="web", help="folder to write (default web/)")
    web.add_argument(
        "--pyodide",
        metavar="URL",
        help="where the page loads Python from (default: the jsDelivr network); a path such as "
        "pyodide/ means a folder you put beside the page",
    )

    chk = sub.add_parser(
        "check",
        help="run a world or a piece on several seeds and say in plain words whether it holds up "
        "(exit 1 if it is broken, 2 if it doesn't load)",
    )
    chk.add_argument("file", help="a world, or a piece that says which world it fits")
    chk.add_argument("--seeds", type=_count, default=5, help="how many seeds (default 5)")
    chk.add_argument("--days", type=_count, help="days per run (default: the world's own)")

    cred = sub.add_parser("credits", help="list everyone whose work a world is built from")
    cred.add_argument("scenario", help="path to a world .toml")

    prom = sub.add_parser("promise", help="say in words what a world promises its players")
    prom.add_argument("scenario", help="a built-in world's name, or a path to a .toml")

    arks = sub.add_parser(
        "ark", help="keep a whole world in one file, so that it can outlive whoever runs it"
    ).add_subparsers(dest="ark_command", required=True)
    mk = arks.add_parser("make", help="make an ark from a save")
    mk.add_argument("save")
    mk.add_argument("--out", required=True, metavar="FILE", help="such as our-world.ark")
    mk.add_argument("--game", metavar="DIR", help="folder with the game that is played on it")
    ck = arks.add_parser(
        "check",
        help="replay an ark's whole history and say whether it holds up, without running anything "
        "in it (exit 1 if it doesn't)",
    )
    ck.add_argument("ark")
    ck.add_argument("--seal", help="a seal a player wrote down: is this the history it was for?")
    ck.add_argument("--key", help="a player's key: whose place does it open? (--key=KEY)")
    ck.add_argument(
        "--since", metavar="OLDER", help="an older copy: does this one carry on from it, unchanged?"
    )
    ck.add_argument(
        "--witness",
        metavar="ARK",
        action="append",
        default=[],
        help="a copy of a world it was linked to, which you got from somebody else: is this the "
        "history it told that one of?",
    )
    kp = arks.add_parser(
        "keep",
        help="fetch a copy of a world you play in, and check that it carries on from your last one",
    )
    kp.add_argument("url", help="its server, such as https://harbour.example")
    kp.add_argument("--out", required=True, metavar="FILE", help="such as harbour.ark")
    kp.add_argument(
        "--key",
        default=os.environ.get("QUESTLESS_KEY"),
        help="your player's key (--key=KEY), or set QUESTLESS_KEY so that it isn't on the screen",
    )
    dr = arks.add_parser("drill", help="practise starting it again, leaving nothing behind")
    dr.add_argument("ark")
    op = arks.add_parser("open", help="unpack an ark to a new folder, ready to run")
    op.add_argument("ark")
    op.add_argument("folder")
    op.add_argument("--keeper", metavar="NAME", help="who takes the world over")
    op.add_argument("--why", help="and why, for its history")
    op.add_argument(
        "--trust-clock",
        action="store_true",
        help="this computer's date is right, and the later one in the world's history is wrong",
    )
    for opens in (ck, kp, dr, op):
        opens.add_argument(
            "--large",
            action="store_true",
            help="allow a very large or old world, which can take hours and a lot of memory",
        )
    op.add_argument("--practice", action="store_true", help="only try it: it isn't taken over")

    demo = sub.add_parser("demo", help="open the interactive dashboard (needs the demo extra)")
    demo.add_argument("--port", type=int, default=8501)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):  # a name this terminal can't show isn't an error
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(errors="replace")
    if args.command == "run":
        return _run(args)
    if args.command == "replay":
        return _replay(args)
    if args.command == "repro":
        return _repro(args)
    if args.command == "diff":
        return _diff(args)
    if args.command == "export":
        return _export(args)
    if args.command == "new":
        return _new(args)
    if args.command == "serve":
        return _serve(args)
    if args.command == "web":
        return _web(args)
    if args.command == "check":
        return _check(args)
    if args.command == "credits":
        return _credits(args)
    if args.command == "promise":
        return _promise(args)
    if args.command == "ark":
        return _ark(args)
    if args.command == "demo":
        return _demo(args)
    parser.print_help()
    return 0


def _diff(args: argparse.Namespace) -> int:
    """Run the scenario × seed grid on ``--base`` (in a temporary git worktree, with that commit's
    own engine) and on the working tree, then report what changed. Only scenarios present in both
    are compared."""
    import shutil
    import subprocess
    import tempfile

    from questless import diff

    def git(*a: str) -> str:
        return subprocess.run(
            ["git", *a], cwd=root, check=True, capture_output=True, text=True
        ).stdout.strip()

    root = Path(
        subprocess.run(
            ["git", "rev-parse", "--show-toplevel"], check=True, capture_output=True, text=True
        ).stdout.strip()
    )
    base = git("merge-base", args.base, "HEAD")
    changed = git("diff", "--name-only", base).splitlines()
    seeds = list(range(1, args.seeds + 1))
    workers = args.workers or None
    head_dir = root / "scenarios"
    with tempfile.TemporaryDirectory(prefix="questless-diff-") as tmp:
        tree = Path(tmp) / "base"
        git("worktree", "add", "--detach", str(tree), base)
        try:
            base_dir = tree / "scenarios"
            stems = sorted(
                {p.stem for p in head_dir.glob("*.toml")}
                & {p.stem for p in base_dir.glob("*.toml")}
            )
            # Run this version's grid code against the base commit's engine: copy it outside
            # both trees, and put the base's src first on the path.
            runner = Path(tmp) / "questless_grid.py"
            shutil.copy(diff.__file__, runner)
            proc = subprocess.run(
                [
                    sys.executable,
                    str(runner),
                    *[str(base_dir / f"{s}.toml") for s in stems],
                    "--seeds",
                    ",".join(map(str, seeds)),
                    "--days",
                    str(args.days) if args.days else "default",
                    "--workers",
                    str(args.workers),
                ],
                env={**os.environ, "PYTHONPATH": str(tree / "src")},
                capture_output=True,
                text=True,
            )
            if proc.returncode:
                print(proc.stderr, file=sys.stderr)
                print(f"could not run the grid on {args.base} ({base[:7]})", file=sys.stderr)
                return 2
            base_rows = json.loads(proc.stdout)
        finally:
            git("worktree", "remove", "--force", str(tree))
    head_rows = diff.run_grid([head_dir / f"{s}.toml" for s in stems], seeds, args.days, workers)

    changes = diff.compare(base_rows, head_rows)
    gates = diff.load_gates(args.gates or root / ".questless" / "ci.toml")
    problems = [
        *diff.invariant_problems(head_rows),
        *diff.check_gates(changes, gates),
        *diff.determinism_problems(base_rows, head_rows, changed, head_dir, root),
    ]
    report = diff.render_markdown(
        changes, base_ref=args.base, seeds=len(seeds), scenarios=len(stems), problems=problems
    )
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "economy-diff.md").write_text(report)
    finite = [
        {**dataclasses.asdict(c), "relative": c.relative if math.isfinite(c.relative) else None}
        for c in changes
    ]
    payload = {
        "base": args.base,
        "base_commit": base,
        "changed_paths": changed,
        "problems": problems,
        "changes": finite,
        "base_rows": base_rows,
        "head_rows": head_rows,
    }
    (out / "economy-diff.json").write_text(json.dumps(payload, indent=1) + "\n")
    print(report)
    return 1 if problems else 0


def _export(args: argparse.Namespace) -> int:
    from questless import export
    from questless.config import ConfigError

    try:
        seeds = export.parse_seeds(args.seeds)
        if not seeds:
            raise ValueError("no seeds")
    except ValueError:
        print(f"--seeds: expected '20', '5-9' or '3,7,11', got {args.seeds!r}", file=sys.stderr)
        return 2
    started = time.perf_counter()
    try:
        counts = export.export(
            bundled.find_scenario(args.scenario),
            args.out,
            seeds=seeds,
            policies=args.policy,
            days=args.days,
            player=args.player,
            transactions=args.transactions,
            command=" ".join(["questless", *sys.argv[1:]]),
        )
    except (ConfigError, OSError) as exc:
        print(exc, file=sys.stderr)
        return 2
    elapsed = time.perf_counter() - started
    print(f"{counts['runs']} runs in {elapsed:.1f}s -> {args.out}/")
    for table, rows in counts.items():
        print(f"  {table + '.csv':<18}{rows:>10,} rows")
    print("  codebook.md")
    return 0


def _check(args: argparse.Namespace) -> int:
    from questless.check import check

    try:
        report = check(bundled.find_scenario(args.file), seeds=args.seeds, days=args.days)
    except BAD_INPUT as exc:
        return _bad_input(args.file, exc)
    print(report.render())
    return 0 if report.ok else 1


def _credits(args: argparse.Namespace) -> int:
    from questless import pieces
    from questless.config import load_scenario

    try:
        cfg = load_scenario(bundled.find_scenario(args.scenario))
    except BAD_INPUT as exc:
        return _bad_input(args.scenario, exc)
    for c in pieces.credits(cfg):
        print(f"{c['name']} by {c['by']} ({c['licence']})" + (f" {c['url']}" if "url" in c else ""))
    return 0


def _promise(args: argparse.Namespace) -> int:
    from questless.config import ScenarioConfig, load_scenario
    from questless.realm import RealmConfig, load_realm, parse_realm

    try:
        cfg: ScenarioConfig | RealmConfig
        if saved := _saved_realm(args.scenario):
            cfg = parse_realm(saved["realm"])
        elif _is_realm(args.scenario):
            cfg = load_realm(bundled.find_realm(args.scenario))
        else:
            cfg = load_scenario(bundled.find_scenario(args.scenario))
    except BAD_INPUT as exc:
        return _bad_input(args.scenario, exc)
    print(cfg.name)
    print()
    for line in promise.describe(cfg) or [
        "This world makes no promise. See docs/OUTLIVING.md for how to add one."
    ]:
        print(f"- {line}")
    if cfg.promise:
        print(f"\nPromise {promise.promise_id(cfg.promise)}")
    return 0


_CARRIES_ON = "Its history carries on from the older copy, and nothing in that changed."


def _say(text: str = "", file: TextIO | None = None) -> None:
    """Print a line that may have words from a file somebody else made, so that it can't pretend to
    be several lines or hide what follows."""
    print(one_line(text), file=file)


def _ark(args: argparse.Namespace) -> int:
    named = {"make": "save", "keep": "url"}.get(args.ark_command, "ark")
    path = getattr(args, named)
    try:
        if args.ark_command == "keep":
            return _keep(args)
        if args.ark_command == "make":
            made = ark.make(args.save, args.out, game=args.game)
            _say(f"Made {args.out}: {made.name} on day {made.manifest['day']}.")
            _say("It holds everything players did, their private trades and votes too.")
            for line in made.manifest["left_out"]:
                _say(f"Left out: {line}")
            if made.large:
                _say("This is a very large world, so opening or checking it takes --large.")
            _say(f"Try it: questless ark drill {_quoted(Path(args.out))}")
            return 0
        if args.ark_command == "drill":
            checked = ark.drill(path, large=args.large)
            _say(f"{checked.ark.name} started again from the ark and ran a day.")
        elif args.ark_command == "open":
            checked = ark.open_ark(
                path,
                args.folder,
                keeper=args.keeper,
                why=args.why,
                practice=args.practice,
                large=args.large,
                trust_clock=args.trust_clock,
            )
            _say(f"Opened {checked.ark.name} in {args.folder}, on day {checked.world.tick}.")
            _say(f"Run it: python {_quoted(Path(args.folder, 'play.py'))}")
            _say("That runs the engine from the ark. Only do it if you trust who gave it to you.")
            if args.keeper:
                _say(f"{args.keeper} keeps it now, and the promise binds them as well.")
        else:
            checked = ark.check(path, large=args.large)
            return _checked(checked, args)
    except ReplayMismatch as exc:
        _say(f"{path} does NOT hold up: {exc}", file=sys.stderr)
        _say(
            "Either its history was changed or this is another version of the engine. The one "
            f"inside it can tell, if you trust whoever gave it to you: python {path} check",
            file=sys.stderr,
        )
        return 1
    except ark.ArkError as exc:
        _say(str(exc), file=sys.stderr)
        return 1
    except BAD_INPUT as exc:
        return _bad_input(path, exc, "open")
    return 0


def _keep(args: argparse.Namespace) -> int:
    where = urlsplit(args.url)
    if args.key and where.scheme == "http" and not _is_this_computer(where.hostname):
        _say("Warning: without https, others on the way can read your key.", file=sys.stderr)
    kept = keeping.keep(args.url, args.out, key=args.key, large=args.large)
    checked = kept.checked
    _say(f"{args.out} is {checked.ark.name} on day {checked.world.tick}. Its history adds up.")
    if kept.before is not None:
        _say(f"Its history carries on from your copy of day {kept.before}, with nothing changed.")
    for line in kept.notes:
        _say(line)
    return 0


def _is_this_computer(host: str | None) -> bool:
    return host in ("localhost", "127.0.0.1", "::1")


def _witnesses(files: list[str], large: bool) -> list[ark.Checked] | None:
    """The worlds to ask, or ``None`` after saying which one is no good."""
    out = []
    for file in files:
        try:
            out.append(ark.check(file, large=large))
        except ReplayMismatch as exc:
            _say(f"The witness {file} does NOT hold up: {exc}", file=sys.stderr)
            return None
        except BAD_INPUT as exc:
            _say(f"could not use the witness {file}: {exc}", file=sys.stderr)
            return None
    return out


def _checked(checked: ark.Checked, args: argparse.Namespace) -> int:
    witnesses = _witnesses(args.witness, args.large)
    if witnesses is None:
        return 2
    world, found = checked.world, checked.ark
    _say(f"{found.name}, day {world.tick}: whole, and its history adds up.")
    _say(f"  {len(world.players)} players joined, and {len(world.actions)} things were done")
    _say(f"  state hash {world.state_hash()[:16]}")
    _say(
        "  the engine inside is the one checking it"
        if found.same_engine
        else f"  the engine inside is another one (it says {found.manifest['questless']})"
    )
    for line in checked.notes:
        _say(f"  {line}")
    if world.original.promise:
        _say()
        for line in promise.news(world, promise.today()):
            _say(line)
        waits = promise.still_kept(world, promise.today())
        _say(f"Not yet to be taken over: {waits}." if waits else "It may be carried on today.")
    good = True
    if args.key:
        whose = checked.whose(args.key)
        _say(f"That key opens {whose}'s place." if whose else "That key opens nobody's place.")
        good = whose is not None
    if args.since:
        older = ark.read(args.since, large=True)
        wrong = ark.departs(older, found)
        good = good and wrong is None
        _say(f"It does NOT carry on from {args.since}: {wrong}." if wrong else _CARRIES_ON)
        for line in ark.changes(older, found):
            _say(line)
    for witness in witnesses:
        word = ark.vouch(checked, witness)
        good = good and word.good is True
        _say(word.text)
    if args.seal:
        true = checked.seal_matches(args.seal)
        good = good and true
        _say(
            "The seal fits: up to that day this is the history it was made for."
            if true
            else "The seal does NOT fit. Either this isn't the history it was made for, or whoever "
            "ran the world lost its seal key since and had to make a new one."
        )
    elif world.original.promise and not args.since and not args.witness:
        _say(
            "This can't tell whether somebody made up another history. A seal that a player "
            "wrote down can (--seal), or an older copy (--since), or a world it was linked to "
            "(--witness)."
        )
    return 0 if good else 1


def _repro(args: argparse.Namespace) -> int:
    try:
        report = json.loads(Path(args.report).read_text())
        outcome = bugreport.repro(report)
    except BAD_INPUT as exc:
        return _bad_input(args.report, exc)
    print(f"{outcome.status}: {outcome.message}")
    if report.get("note"):
        print(f"note: {report['note']}")
    return {bugreport.REPRODUCED: 1, bugreport.REPLAY_MISMATCH: 2}.get(outcome.status, 0)


def _is_realm(name: str) -> bool:
    path = Path(name)
    if not path.is_file():
        return name in bundled.realms() and name not in bundled.scenarios()
    try:
        return "realm" in read_toml(path)
    except ConfigError:
        return False  # reading it as a world says what's wrong


def _saved_realm(name: str) -> dict[str, Any] | None:
    try:
        text = Path(name).read_text(encoding="utf-8")
        data = json.loads(text) if text.startswith("{") else None
    except (OSError, ValueError, RecursionError):
        return None  # reading it as a world says what's wrong
    return data if isinstance(data, dict) and data.get("format") == REALM_FORMAT else None


def _run_realm(args: argparse.Namespace) -> int:
    if args.story or args.tales or args.causes:
        print("--story, --tales and --causes don't work with a realm yet", file=sys.stderr)
        return 2
    try:
        if saved := _saved_realm(args.scenario):
            if args.seed is not None:
                raise ValueError("a save keeps the seed it began with, so leave out --seed")
            realm = Realm.load(args.scenario)  # with what a killed server had yet to put there
        else:
            realm = Realm.from_file(args.scenario, seed=args.seed)
    except ReplayMismatch as exc:
        print(f"replay FAILED: {exc}", file=sys.stderr)
        return 1
    except BAD_INPUT as exc:
        return _bad_input(args.scenario, exc)
    days = args.days if args.days is not None else 1 if saved else realm.config.days
    if args.save and (problem := _unsavable(args.save)):
        return _bad_input(args.save, problem, "save to")
    started = time.perf_counter()
    realm.step(days)
    elapsed = time.perf_counter() - started
    if args.save:
        try:
            realm.save(args.save)
        except OSError as exc:
            return _bad_input(args.save, exc, "save to")
    if args.json:
        data = {"realm": realm.config.name, "seed": realm.config.seed, **realm.summary()}
        print(json.dumps({**data, "runtime_s": round(elapsed, 3)}, indent=2))
        return 0
    cfg = realm.config
    _say(f"Questless · {cfg.name} · seed {cfg.seed} · {days} days in {elapsed:.2f}s")
    if saved:
        print(f"It is day {realm.day} now." + ("" if args.save else " Not saved: add --save."))
    if cfg.description:
        _say(cfg.description)
    for s in cfg.shocks:
        _say(f"  road: {s.name} ({s.route}), day {s.start}-{s.start + s.duration - 1}, x{s.factor}")
    names = {t: c.name for t, c in cfg.towns.items()}
    for town_id, town in realm.towns.items():
        summary = town.summary()
        print(
            f"\n{names[town_id]}: {len(town.world.npcs)} people, {summary['hungry_npcs']} "
            f"{cfg.towns[town_id].labels.hungry}, {len(town.contracts())} quests"
            + (
                f" (asleep since day {realm.asleep[town_id].since})"
                if town_id in realm.asleep
                else " (quiet: nobody is near)"
                if "quiet" in summary
                else ""
            )
        )
        print("  prices: " + ", ".join(f"{_words(g)} {p:g}" for g, p in summary["prices"].items()))
        for c in [] if args.brief else town.contracts():
            print(f"  {c.id}  day {c.created_tick:>3}  {c.reason}  [{c.status.value}]")
            for line in realm.explain(town_id, c.id):
                print(f"          · {line}")
    if realm.unseen:
        print(f"\nNobody has been near the other {realm.unseen:,} towns, so they aren't made yet.")
    print()
    for (origin, to), load in sorted(realm.carried().items()):
        goods = ", ".join(f"{q} {_words(g)}" for g, q in sorted(load.items()))
        print(f"{names[origin]} sent {names[to]}: {goods}")
    print("state hash:", realm.state_hash()[:16])
    if args.save:
        print("saved:", args.save)
    return 0


def _unsavable(path: str) -> Exception | None:
    """Why nothing can be saved at ``path``, found out before a long run and not after it."""
    if "\0" in path:
        return ValueError("no file can have such a name")
    try:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        if Path(path).is_dir():
            return IsADirectoryError("it is a folder")
    except OSError as exc:
        return exc
    return None


def _words(good: str) -> str:
    return good.replace("_", " ")


def _run(args: argparse.Namespace) -> int:
    if _is_realm(args.scenario) or _saved_realm(args.scenario):
        return _run_realm(args)
    try:
        sim = Simulation.from_scenario(args.scenario, seed=args.seed)
    except BAD_INPUT as exc:
        return _bad_input(args.scenario, exc)
    days = args.days if args.days is not None else sim.config.days
    plan = None
    if args.story:
        try:
            plan = load_plan(args.story)
        except BAD_INPUT as exc:
            return _bad_input(args.story, exc)
    if args.save and (problem := _unsavable(args.save)):
        return _bad_input(args.save, problem, "save to")
    started = time.perf_counter()
    unreached: list[PlannedPress] = []
    if plan is None:
        sim.step(days)
    else:
        try:
            unreached = sim.play(plan, days)
        except ActionError as exc:
            print(f"{args.story} breaks this world's story rules: {exc}", file=sys.stderr)
            return 2
    elapsed = time.perf_counter() - started
    if args.save:
        try:
            sim.save(args.save)
        except OSError as exc:
            return _bad_input(args.save, exc, "save to")
    if args.json:
        data = _as_json(
            sim, elapsed, causes=args.causes, plan=plan, unreached=unreached, tales=args.tales
        )
        print(json.dumps(data, indent=2))
        return 0

    cfg = sim.config
    print(f"Questless · {cfg.name} · seed {cfg.seed} · {days} days in {elapsed:.2f}s")
    if cfg.description:
        print(cfg.description)
    if plan is not None:
        print(f"  story: {plan.name}")
    for p in unreached:
        print(f"  not reached: {p.pressure} on day {p.day}")
    for shock in sim.world.modifiers.shocks:
        print(f"  shock: {shock.name}, day {shock.start}-{shock.end - 1}, x{shock.factor}")
    if args.tales:
        return _print_tales(sim)
    contracts = sim.contracts()
    print(f"\n{len(contracts)} contracts\n")
    for c in contracts:
        parent = f" · follows {c.parent_id}" if c.parent_id else ""
        print(
            f"{c.id}  day {c.created_tick:>3}  {c.kind.value:<12} {c.qty:>4} {c.good:<8}"
            f" reward {c.reward:>4}  [{c.status.value}]{parent}"
        )
        print(f"        {c.reason}")
        if not args.brief:
            for line in sim.explain(c.id):
                print(f"          · {line}")
        if args.causes:
            for cause in sim.tested_causes(c.id):
                print(f"          tested: {cause.render()}")
        print()
    for a in sim.appeals():
        name = sim.institutions()[a.institution]["name"]
        print(f"{a.id}  day {a.posted:>3}  {name} asks for {a.asked} coin  [{a.status}]")
        for line in sim.explain_appeal(a.id):
            print(f"          · {line}")
        print()
    if sim.world.config.story is not None:
        _print_story(sim)
    if sim.config.steering is not None:
        _print_rules(sim)
    for inst_id, inst in sim.institutions().items():
        print(
            f"{inst['name']}: {inst['standing'].replace('_', ' ')}, {inst['cash']} coin in cash, "
            f"owes customers {inst['owed_to_customers']}, {inst['lent_out']} lent out"
        )
        for line in sim.why_failed(inst_id):
            print(f"          · {line}")
        if not args.brief:
            for line in sim.institution_news(inst_id):
                print(f"        {line}")
        print()
    summary = sim.summary()
    print("suppressed:", ", ".join(f"{k} {v}" for k, v in sorted(summary["suppressed"].items())))
    print("state hash:", summary["state_hash"][:16])
    if args.save:
        print("saved:", args.save)
    return 0


def _print_tales(sim: Simulation) -> int:
    told = sim.tales()
    if not told:
        print("\nNo tales: nobody needed help.")
    for i, t in enumerate(told, 1):
        until = f"to {t.last_day}" if t.last_day is not None else "and still going"
        print(f"\n{i}. {t.title}, day {t.first_day} {until}")
        people = "1 person" if len(t.people) == 1 else f"{len(t.people)} people"
        print(f"   {t.drama} days with a quest open, added up over {people}")
        for line in t.lines:
            print(f"   · {line}")
        shown = ", ".join(t.quests[:5]) + (" ..." if len(t.quests) > 5 else "")
        print(f"   quests: {shown}")
    return 0


def _new(args: argparse.Namespace) -> int:
    try:
        folder = starter.create(args.directory, template=args.template, name=args.name)
    except (OSError, ValueError) as exc:
        print(exc, file=sys.stderr)
        return 2
    print(f"Made {folder}{os.sep}")
    print("  world.toml   your world: its goods, jobs, places and troubles")
    print("  game/        a small game that runs on it, in plain HTML and JavaScript")
    print("  README.md    what to change first")
    print(f"\nPlay it:\n  cd {_quoted(folder)}\n  questless serve")
    return 0


def _web(args: argparse.Namespace) -> int:
    from questless import web

    try:
        scenario = bundled.find_scenario(args.scenario)
        game = Path(args.game) if args.game else scenario.parent / "game"
        out = web.build(scenario, game, args.out, pyodide=args.pyodide or web.PYODIDE)
    except BAD_INPUT as exc:
        return _bad_input(args.scenario, exc, "make a page from")
    print(
        f"Made {out}{os.sep}: the whole game as a web page. Any host for plain files can serve it."
    )
    print(f"Try it:\n  python -m http.server --directory {_quoted(out)}")
    print("Then open http://localhost:8000. Opening index.html straight from the disk won't work.")
    return 0


def _quoted(path: Path) -> str:
    return f'"{path}"' if os.name == "nt" else shlex.quote(str(path))


def _serve(args: argparse.Namespace) -> int:
    from questless.persistence import InUse, only_one

    if not args.save:
        return _serve_it(args)
    with contextlib.ExitStack() as held:
        try:
            held.enter_context(only_one(Path(args.save)))
        except InUse as exc:
            print(f"{exc}, so stop that one first or choose another --save", file=sys.stderr)
            return 2
        except OSError as exc:
            print(f"could not save to {args.save}: {exc}", file=sys.stderr)
            return 2
        return _serve_it(args)


def _serve_it(args: argparse.Namespace) -> int:
    from questless.config import ScenarioConfig, load_scenario
    from questless.realm import RealmConfig, load_realm
    from questless.server import Server
    from questless.server import host as start

    save = Path(args.save) if args.save else None
    name = args.scenario or "world.toml"
    config: ScenarioConfig | RealmConfig | None = None
    if save and save.exists() and args.scenario is None and not Path(name).exists():
        path = save  # a world somebody carries on has its history, and no file of its own
    else:
        try:
            if _is_realm(name):
                path = bundled.find_realm(name)
                config = load_realm(path)
            else:
                path = bundled.find_scenario(name)
                config = load_scenario(path)
        except BAD_INPUT as exc:
            return _bad_input(name, exc)
    game_dir: Path | None = Path(args.game) if args.game else path.parent / "game"
    if game_dir and not (game_dir / "index.html").is_file():
        if args.game:
            print(f"no index.html in {game_dir}", file=sys.stderr)
            return 2
        game_dir = None
    try:
        wait = args.when_ready * 60 if args.when_ready else None
        game = start(config, save=args.save, clock=args.day_every, when_ready=wait)
    except ReplayMismatch as exc:
        print(f"could not resume {args.save}: {exc}", file=sys.stderr)
        return 2
    except BAD_INPUT as exc:
        return _bad_input(args.save or name, exc)
    try:
        server = Server(
            game,
            host=args.host,
            port=args.port,
            game_dir=game_dir,
            token=os.environ.get("QUESTLESS_TOKEN"),
            origins=tuple(args.allow_origin),
        )
    except (OSError, OverflowError, ValueError) as exc:
        print(f"could not start on {args.host}:{args.port}: {exc}", file=sys.stderr)
        return 2
    try:
        game.write_save()  # find out now, and only once no other server has the port
    except OSError as exc:
        print(f"could not save to {args.save}: {exc}", file=sys.stderr)
        server.server_close()
        return 2
    print(one_line(f"{game.config.name} is running, on day {game.day}."))
    if game.resumed and config is not None and game.config != config:
        print(f"{args.save} keeps the rules it started with, so {path.name}'s changes don't apply.")
    for warning in game.warnings:
        print(f"Warning: {warning}", file=sys.stderr)
    if game_dir:
        print(f"  Play:     {server.url}")
    several = isinstance(game.config, RealmConfig)
    print(f"  For code: {server.url}/v1/{'realm' if several else 'world'}")
    if game.has_port:
        print(f"  Port:     {server.url}/v1/port (docs/LINKED_WORLDS.md)")
    if game.shared:
        if server.made_key:
            print(f"  Host's key, new each time unless you set QUESTLESS_TOKEN: {server.token}")
        print(f"  Add players with POST {server.url}/v1/players (docs/GAME_API.md).")
    if game.shared and not game.config.promise:
        print("  No promise: players can't get a copy of this world (docs/OUTLIVING.md).")
    if game.config.promise:
        print(f"  Promise:  {server.url}/v1/promise")
        print(
            f"Give a sign of life at least every {game.config.promise.silence_days} days (POST "
            f"{server.url}/v1/promise/check-in), or players may take the world over."
        )
        if game.shared and game.whole.players and not game.whole.standing.copies:
            print("No player has taken a copy yet, so if this computer breaks it could be lost.")
    print("Press Ctrl+C to stop." + ("" if args.save else " Nothing is saved without --save FILE."))
    sys.stdout.flush()
    with contextlib.suppress(ValueError):  # only a program's main thread may
        signal.signal(signal.SIGTERM, signal.default_int_handler)  # stop as Ctrl+C does
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print()
    finally:
        server.server_close()
    return 0


def _print_story(sim: Simulation) -> None:
    """What a storyteller chose, and which quests can be traced to it."""
    told = sim.story()
    for who in sim.steering()["who"] if sim.config.steering else ():
        print(f"Who steers: {who}")
    print(f"Story desk: {len(told)} pressures used, {sim.story_desk()['points']:g} points left")
    for p in told:
        until = f"ended day {p['ended']}, {p['points']:g} points" if p["ended"] else "still running"
        print(f"  Day {p['started']}: {p['name']} ({until}). {p['why']}")
        if p["how"]:
            print(f"        decided by {_decided(p)}")
        print(f"        quests that name it: {', '.join(p['quests']) or 'none'}")
    authored = {c for p in told for c in p["quests"]}
    print(
        f"  {len(authored)} of {len(sim.contracts())} quests name a pressure from the story desk."
    )
    if told:
        effect = sim.story_effect()
        hungry = sim.config.labels.hungry
        for label, key in (("With the story", "with"), ("Without it", "without")):
            seen = effect[key]
            print(f"  {label}: {seen['quests']} quests, {seen['hungry_days']} days spent {hungry}.")
    print()


def _print_rules(sim: Simulation) -> None:
    """The rules players changed, in a world that lets them."""
    seen = sim.steering()
    if not seen["rules_by_vote"]:
        return
    if sim.config.story is None:  # otherwise the story desk has said it
        for who in seen["who"]:
            print(f"Who steers: {who}")
    for right in seen["rights"]:
        print(f"Protected: {right['text']}")
    print(f"Rules changed by vote: {len(seen['rule_changes']) or 'none'}")
    for c in seen["rule_changes"]:
        print(f"  Day {c['day']}: {c['text']} Proposed by {c['by']}: {c['why']}")
    for law in seen["laws"]:
        print(f"  {law['proposal']} ({law['status'].replace('_', ' ')}): {law['result']}")
    print()


def _decided(p: dict) -> str:
    text = {
        "vote": f"a vote on {p['proposal']}, proposed by {p['by']}",
        "chance": "chance",
        "anyone": f"{p['by']}, as anyone here may",
    }.get(p["how"], p["by"])
    if roll := p["roll"]:
        text += (
            f". {roll['attempt']} d20 {roll['die']} {roll['modifier']:+d} against "
            f"{roll['difficulty']}: {roll['outcome'].replace('_', ' ')}"
        )
    return text


def _demo(args: argparse.Namespace) -> int:
    import importlib.util
    import subprocess

    if importlib.util.find_spec("streamlit") is None:
        print(
            "The dashboard needs Streamlit. In a source checkout: uv sync --extra demo. "
            'Otherwise install the extra: "questless[demo]".',
            file=sys.stderr,
        )
        return 1
    app = bundled.root() / "app" / "streamlit_app.py"
    cmd = [sys.executable, "-m", "streamlit", "run", str(app), "--server.port", str(args.port)]
    return subprocess.call(cmd, cwd=app.parents[1])


def _replay(args: argparse.Namespace) -> int:
    started = time.perf_counter()
    try:
        data = json.loads(Path(args.save).read_text())
        if isinstance(data, dict) and data.get("format") == REALM_FORMAT:
            realm = Realm.from_save(data)
            print(
                f"replayed {args.save}: day {realm.day}, {len(realm.towns)} towns, "
                f"{len(realm.actions)} player actions, state hash {realm.state_hash()[:16]} "
                f"verified in {time.perf_counter() - started:.2f}s"
            )
            return 0
        sim = Simulation.load(args.save)
    except ReplayMismatch as exc:
        print(f"replay FAILED: {exc}", file=sys.stderr)
        return 1
    except BAD_INPUT as exc:
        return _bad_input(args.save, exc)
    print(
        f"replayed {args.save}: day {sim.day}, {len(sim.world.actions)} player actions, "
        f"{len(sim.contracts())} contracts, state hash {sim.world.state_hash()[:16]} verified "
        f"in {time.perf_counter() - started:.2f}s"
    )
    return 0


def _as_json(
    sim: Simulation,
    elapsed: float,
    *,
    causes: bool = False,
    plan: StoryPlan | None = None,
    unreached: Sequence[PlannedPress] = (),
    tales: bool = False,
) -> dict:
    return {
        "scenario": sim.config.name,
        "seed": sim.config.seed,
        "days": sim.day,
        "runtime_s": round(elapsed, 3),
        "summary": sim.summary(),
        **(
            {
                "institutions": {
                    i: {**books, "why_failed": sim.why_failed(i), "news": sim.institution_news(i)}
                    for i, books in sim.institutions().items()
                },
                "appeals": [
                    {
                        "id": a.id,
                        "institution": a.institution,
                        "posted": a.posted,
                        "asked": a.asked,
                        "given": a.given,
                        "status": str(a.status),
                        "why": sim.explain_appeal(a.id),
                    }
                    for a in sim.appeals()
                ],
            }
            if sim.world.institutions
            else {}
        ),
        **(
            {
                "story": sim.story(),
                "story_effect": sim.story_effect(),
                "steering": sim.steering(),
            }
            if sim.world.config.story is not None
            else {}
        ),
        **(
            {
                "story_plan": {
                    "name": plan.name,
                    "not_reached": [dataclasses.asdict(p) for p in unreached],
                }
            }
            if plan is not None
            else {}
        ),
        **({"tales": [dataclasses.asdict(t) for t in sim.tales()]} if tales else {}),
        "contracts": [
            {
                "id": c.id,
                "kind": c.kind.value,
                "status": c.status.value,
                "requester": c.requester,
                "funder": c.funder,
                "good": str(c.good),
                "qty": c.qty,
                "reward": c.reward,
                "created": c.created_tick,
                "deadline": c.deadline_tick,
                "parent": c.parent_id,
                "reason": c.reason,
                "why": sim.explain(c.id),
                **(
                    {"tested_causes": [dataclasses.asdict(t) for t in sim.tested_causes(c.id)]}
                    if causes
                    else {}
                ),
            }
            for c in sim.contracts()
        ],
    }


if __name__ == "__main__":
    raise SystemExit(main())

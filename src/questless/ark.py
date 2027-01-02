# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""An ark: one file with everything it takes to keep a world running without whoever made it.

    questless ark make our-world.json --out our-world.ark
    questless ark check our-world.ark
    questless ark open our-world.ark my-copy --keeper mira --why "The studio closed in May."

It is an ordinary zip file with the world's save, the hashes of its players' keys, the game if the
world's ``[promise]`` covers it, and the source of the engine it ran on. So it needs nothing but
Python, not even this project's website: ``python our-world.ark check`` uses the engine inside.

``check`` and ``open`` with an engine of your own never run anything that is in the file. They
check every part against the ark's own list, then replay the world from day 0, so an ark that was
damaged, or whose end doesn't follow from its history, is refused. That can't show whether it is
the *true* history. For that, compare a seal a player wrote down earlier (``questless.promise``).
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import stat
import tempfile
import zipfile
import zlib
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import IO, Any

from questless import __version__, bundled, persistence, promise
from questless.config import to_dict
from questless.persistence import ReplayMismatch
from questless.player import apply_action
from questless.realm import FORMAT as REALM_FORMAT
from questless.realm import Realm, realm_dict
from questless.sim.world import World

FORMAT = "questless-ark/1"
MANIFEST = "ARK.json"
WORLD, KEYS, README, MAIN = "world.json", "keys.json", "READ_ME.txt", "__main__.py"
MOST_FILES = 20_000
# A stranger's ark mustn't fill the memory or run for days, so past these it takes ``large``.
MOST_WORLD = 64 * 1024**2  # bytes of a world or its keys: about 400,000 actions
MOST_DAYS = 100_000  # of history
MOST_TOWNS, MOST_ROADS = 1_000, 10_000
MOST_MEMORY = 2 * 1024**3  # bytes a replay may be expected to use
# What that is made of, measured roughly and rounded up. A person, with the last 30 days they
# remember; one kind of goods that one person has or makes, and has in each of those days; and what
# the figures of one day take for each entry in a world's tables.
_PERSON, _THING, _THING_A_DAY, _REMEMBERED = 50_000, 400, 60, 30
_EACH_DAY = {"goods": 250, "guilds": 250, "institutions": 250, "professions": 1200, "sites": 250}
_BRACKET = 100  # of the levy, also each day
_STOLEN = 150  # the record of one theft
_LAID_OUT = 5_000  # a town of the wilds that nobody has been near
MOST_GAME = 512 * 1024**2  # bytes of game files; past this they are left out, and it says so
MOST_BYTES = 2 * 1024**3  # of everything, unpacked
_BLOCK = 1024 * 1024
_SAME_DATE = (2026, 1, 1, 0, 0, 0)  # so that the same world always makes the same file
# What a file in an ark may not be called, because some computer would put it somewhere else.
_UNSAFE = re.compile(r'[\\:*?"<>|\x00-\x1f\x7f]|[. ]$|^(con|prn|aux|nul|com\d|lpt\d)(\.|$)', re.I)
_TEXT = (".html", ".htm", ".js", ".mjs", ".css", ".json", ".toml", ".txt", ".cfg", ".ini")
_ADDRESS = re.compile(
    r"""(?:\b(?:https?|wss?):|["'(=])//([A-Za-z0-9-]{1,63}(?:\.[A-Za-z0-9-]{1,63}){1,8})"""
)
_LONGEST_HOST = 600  # bytes, with what comes before it
MOST_TEXT = 64 * 1024**2  # bytes of a game's text that are looked through
MOST_HOSTS = 100
_NO_MATTER = {"www.w3.org"}  # the names of formats, which nothing ever asks for
# With limits, or a long text with no @ in it would take hours.
_EMAIL = re.compile(r"(?<![\w.+-])[\w.+-]{1,64}@[\w-]{1,63}\.[\w.-]{1,190}")

_START = """\
# Runs the engine inside this ark. Try: python <this file> check
import os, sys, tempfile, zipfile

if sys.version_info < (3, 11):
    sys.exit("This needs Python 3.11 or newer.")
ark = os.path.abspath(sys.path[0])
with tempfile.TemporaryDirectory() as folder:
    with zipfile.ZipFile(ark) as inside:
        for name in inside.namelist():
            if name.startswith("engine/"):
                inside.extract(name, folder)
    sys.path[0] = os.path.join(folder, "engine")
    from questless.cli import main

    command, *rest = sys.argv[1:] or ["check"]
    if command not in ("check", "drill", "open"):
        sys.exit(f"python {os.path.basename(ark)} check, drill or open")
    sys.exit(main(["ark", command, ark, *rest]))
"""

_PLAY = """\
# Runs this world with the engine beside it. Any option of `questless serve` can follow.
import os, sys

if sys.version_info < (3, 11):
    sys.exit("This needs Python 3.11 or newer.")
os.chdir(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.abspath("engine"))
from questless.cli import main

sys.exit(main(["serve", "--save", "world.json", *sys.argv[1:]]))
"""


class ArkError(ValueError):
    """The ark is damaged, isn't one, or may not be opened that way."""


# --- one world, or a realm of several towns -----------------------------------------------------


def _from_save(data: dict[str, Any]) -> World | Realm:
    if isinstance(data, dict) and data.get("format") == REALM_FORMAT:
        return Realm.from_save(data)
    return persistence.from_save(data)


# --- making -------------------------------------------------------------------------------------


@dataclass
class Contents:
    """A world as it is at one moment, ready to be packed."""

    world: bytes
    keys: bytes
    manifest: dict[str, Any]
    readme: str
    game: Path | None


def gather(
    world: World | Realm,
    *,
    keys: dict[str, str] | None = None,
    seal_key: promise.SealKey | None = None,
    game: Path | None = None,
) -> Contents:
    """Read off everything that changes as the world runs. ``keys`` are the hashes of the players'
    keys, by player."""
    save = persistence.to_save(world)
    promised = world.original.promise
    left_out = []
    if game is not None and promised is not None and not promised.includes_game:
        game = None
        left_out.append("The game itself, which this world's promise doesn't cover.")
    if world.shared:
        if lost := len(world.players) - len(keys or {}):
            left_out.append(f"The keys of {lost} of its {len(world.players)} players.")
        if promised and seal_key is None:
            left_out.append("The key that shows whether a player's seal fits.")
    manifest = {
        "format": FORMAT,
        "name": world.original.name,
        "day": world.tick,
        "questless": __version__,
        "state_hash": save["state_hash"],
        "players": len(world.players),
        "promise": promise.promise_dict(promised) if promised else None,
        "standing": promise.standing_dict(world.standing) if promised else None,
        "left_out": left_out,
    }
    text = json.dumps(save, separators=(",", ":")).encode()
    kept = persistence.keys_text(keys or {}, seal_key).encode()
    return Contents(text, kept, manifest, _readme(world), game)


def pack(contents: Contents, out: IO[bytes], skip: Callable[[Path], bool] | None = None) -> None:
    """Write the ark. ``skip`` picks out files in the game's folder that aren't part of the game,
    such as the world's save."""
    files: dict[str, dict[str, Any]] = {}
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as ark:

        def add(name: str, data: bytes) -> None:
            info = zipfile.ZipInfo(name, _SAME_DATE)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            ark.writestr(info, data)
            files[name] = {"sha256": hashlib.sha256(data).hexdigest(), "size": len(data)}

        add(MAIN, _START.encode())
        add(README, contents.readme.encode())
        add(WORLD, contents.world)
        add(KEYS, contents.keys)
        for name, data in engine_files():
            add(f"engine/{name}", data)
        left_out = list(contents.manifest["left_out"])
        if contents.game is not None:
            found, problems = _game_files(contents.game, skip)
            left_out += problems
            for name, path in found:
                try:
                    add(f"game/{name}", path.read_bytes())
                except OSError as exc:  # the world matters more than one picture
                    left_out.append(f"game/{name}, which couldn't be read: {exc.strerror}")
        manifest = {**contents.manifest, "left_out": left_out, "files": files}
        info = zipfile.ZipInfo(MANIFEST, _SAME_DATE)
        info.compress_type = zipfile.ZIP_DEFLATED
        info.external_attr = 0o644 << 16
        ark.writestr(info, json.dumps(manifest, indent=1))


def make(save: str | Path, out: str | Path, *, game: str | Path | None = None) -> Ark:
    """Make an ark from the save of a world or a realm, replaying it first, and read it back."""
    save, out = Path(save), Path(out)
    data = persistence.read_save(save)
    world = _from_save(data)
    players, seal_key = persistence.read_keys(save)
    players = {p: h for p, h in players.items() if p in world.players}
    folder = Path(game) if game else None
    if folder is not None and not folder.is_dir():
        raise ArkError(f"{folder} isn't a folder")
    contents = gather(world, keys=players, seal_key=seal_key, game=folder)
    if out.exists() and not zipfile.is_zipfile(out):
        raise ArkError(f"{out} is some other file, so choose another name")
    out.parent.mkdir(parents=True, exist_ok=True)
    part = out.with_name(out.name + ".part")
    mine = {Path(os.path.realpath(p)) for p in (out, part)}

    def skip(file: Path) -> bool:
        return Path(os.path.realpath(file)) in mine or persistence.belongs(save, file)

    try:
        part.unlink(missing_ok=True)
        # Like the keys beside a save, for this computer's user alone until they share it.
        with open(os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as fh:
            pack(contents, fh, skip)
        made = read(part, large=True)  # before it takes the place of an older one
        os.replace(part, out)
    finally:
        part.unlink(missing_ok=True)
    large = is_large(len(contents.world), world.tick) or _crowded(data) is not None
    return replace(made, path=out, large=large)


def is_large(world: int, days: int) -> bool:
    """Whether a world of so many bytes and days needs ``large`` to be opened."""
    return world > MOST_WORLD or days > MOST_DAYS


def _size(table: Any) -> int:
    return len(table) if isinstance(table, dict | list) else 0


def _crowded(save: dict[str, Any]) -> str | None:
    """What a save asks for so much of that building it takes ``large``. A few kilobytes are enough
    to ask for a thousand people with a thousand things each. This only reads, and leaves whatever
    has the wrong form for the world or the realm to refuse."""
    realm, worlds, roads = save.get("realm"), [save.get("scenario")], 0
    kinds: list[Any] = []
    wild = made = 0
    if isinstance(realm, dict):
        towns, routes = realm.get("towns"), realm.get("routes")
        if isinstance(towns, dict):
            worlds = [t.get("world") for t in towns.values() if isinstance(t, dict)]
        roads = len(routes) if isinstance(routes, list) else 0
        if isinstance(wilds := realm.get("wilds"), dict) and type(wilds.get("towns")) is int:
            wild = wilds["towns"]
            made = min(wild, _made(realm.get("quiet"), save["actions"]))
            if isinstance(table := wilds.get("kinds"), dict):
                kinds = [k.get("world") for k in table.values() if isinstance(k, dict)]
    days = save["tick"]
    memory = sum(_memory(world, days) for world in worlds) + wild * _LAID_OUT
    memory += made * max((_memory(kind, days) for kind in kinds), default=0)
    for much, most, what in (
        (len(worlds), MOST_TOWNS, "towns"),
        (roads, MOST_ROADS, "roads"),
    ):
        if much > most:
            return f"over {most:,} {what}"
    if memory > MOST_MEMORY:
        return f"about {memory / 1024**3:,.0f} GB of memory"
    return None


def _made(quiet: Any, actions: list[Any]) -> int:
    """The most towns of the wilds that these actions can have made: those around each place that
    somebody went to, on a grid."""
    near = quiet.get("near", 1) if isinstance(quiet, dict) else 1
    near = near if type(near) is int and near > 0 else 0
    went = set()
    for a in actions:
        if isinstance(a, dict) and a.get("action") == "travel" and isinstance(a.get("args"), dict):
            went.add(str(a["args"].get("to")))
    return (len(went) + 1) * (2 * near * (near + 1) + 1)


def _memory(world: Any, days: int) -> int:
    """Bytes that one world or town may use by then."""
    if not isinstance(world, dict):
        return 0
    memory = 0
    thing = _THING + _THING_A_DAY * min(days, _REMEMBERED)
    trades = world.get("professions")
    a_day = _STOLEN if world.get("theft") is not None else 0  # at most one theft each
    for key, each in _EACH_DAY.items():
        memory += _size(world.get(key)) * each * days
    if isinstance(town := world.get("town"), dict):
        memory += _size(town.get("levy_brackets")) * _BRACKET * days
    for trade in trades.values() if isinstance(trades, dict) else ():
        count = trade.get("count") if isinstance(trade, dict) else None
        if type(count) is int and count > 0:
            things = sum(_size(v) for v in trade.values())
            memory += count * (_PERSON + things * thing + a_day * days)
    return memory


_LARGE = "If you trust whoever made it, and have the time and memory, add --large"


def engine_files() -> Iterator[tuple[str, bytes]]:
    """The engine that is running, by path, with its licence where a copy of it looks for one."""
    package = bundled.PACKAGE
    for path in sorted(package.rglob("*")):
        parts = path.relative_to(package).parts
        if "_bundled" in parts or "__pycache__" in parts or not path.is_file():
            continue
        yield path.relative_to(package.parent).as_posix(), path.read_bytes()
    yield "questless/_bundled/LICENSE", (bundled.root() / "LICENSE").read_bytes()


def _game_files(
    game: Path, skip: Callable[[Path], bool] | None
) -> tuple[list[tuple[str, Path]], list[str]]:
    """The game's files by path, and what had to be left out. Hidden files, and links that lead out
    of the folder, aren't part of a game: the server doesn't show them either."""
    root = game.resolve()
    found: list[tuple[str, Path]] = []
    left_out: list[str] = []
    seen: set[str] = set()
    used: set[str] = set()  # as folders
    size = 0

    def unreadable(exc: OSError) -> None:
        inside = Path(exc.filename).relative_to(game).as_posix()
        left_out.append(f"game/{inside}, which couldn't be read: {exc.strerror}")

    for folder, folders, names in os.walk(game, onerror=unreadable):
        folders[:] = sorted(f for f in folders if not f.startswith("."))
        for name in folders:
            if Path(folder, name).is_symlink():  # never followed: it could lead round in a circle
                inside = Path(folder, name).relative_to(game).as_posix()
                left_out.append(f"game/{inside}, because it is a link to another folder.")
        for name in sorted(names):
            path = Path(folder, name)
            inside = path.relative_to(game).as_posix()
            if name.startswith(".") or not path.is_file():
                continue
            if name.lower().endswith((".ark", ".ark.part")):
                left_out.append(f"game/{inside}, because it would put one ark inside another.")
                continue
            if skip and skip(path):
                continue
            if not path.resolve().is_relative_to(root):
                continue
            if persistence.is_private(path):
                left_out.append(f"game/{inside}, because it is a save or keys of another world.")
                continue
            low = inside.casefold()
            above = {low[:i] for i, c in enumerate(low) if c == "/"}
            if not _safe(f"game/{inside}") or low in seen | used or above & seen:
                left_out.append(f"game/{inside}, whose name doesn't work on every computer.")
                continue
            seen.add(low)
            used |= above
            size += path.stat().st_size
            found.append((inside, path))
    if size > MOST_GAME or len(found) > MOST_FILES // 2:
        return [], [f"The game's files, because they are too large ({size // 1024**2} MB)."]
    return found, [line.encode("utf-8", "replace").decode() for line in left_out]


def _readme(world: World | Realm) -> str:
    cfg = world.original
    keeper = world.standing.keepers[-1].who if world.standing.keepers else None
    said = promise.describe(cfg, keeper)
    lines = [
        f"{cfg.name}, as it was on day {world.tick}",
        "",
        "This file is a whole world: everything that ever happened in it, and the engine it runs",
        "on. You need Python 3.11 or newer (python.org) and nothing else.",
        "",
        "  python THIS_FILE check                  is it whole, and does its history add up?",
        "  python THIS_FILE drill                  can it be started again? Leaves nothing behind",
        "  python THIS_FILE open FOLDER ...        unpack it, to run it",
        "",
        "Those run the engine that is in here, so only do it if you trust whoever gave you the",
        "file. To check it without running any of it, use a Questless of your own:",
        "",
        "  questless ark check THIS_FILE           https://github.com/Adiezc/questless",
        "",
        "It is an ordinary zip file. world.json is the world, engine/ is the engine's source, and",
        "game/ is the game, if it is included.",
        "",
        "It holds what every player did, trades and votes too, under the ids they played by.",
        "keys.json lets their old keys open their places again. It doesn't hold the keys.",
        "",
        "WHAT THE PLAYERS WERE PROMISED",
        "",
        *(said or ["This world made no promise. Ask whoever made it what you may do with it."]),
        *(["", *promise.news(world)] if promise.news(world) else []),
        "",
        "The engine is Questless, under the MIT licence: engine/questless/_bundled/LICENSE.",
        "",
    ]
    return "\n".join(lines)


# --- reading ------------------------------------------------------------------------------------


@dataclass
class Ark:
    """An ark whose parts all match its own list. ``check`` says more."""

    path: Path
    manifest: dict[str, Any]
    same_engine: bool  # whether the engine inside is the one that is reading it
    large: bool = False  # as far as ``make`` can tell, whether opening it takes ``large``

    @property
    def name(self) -> str:
        return str(self.manifest["name"])


@dataclass
class Checked:
    ark: Ark
    world: World | Realm
    keys: dict[str, str]
    seal_key: promise.SealKey | None
    notes: list[str] = field(default_factory=list)

    def seal_matches(self, given: str) -> bool:
        """Whether a seal somebody wrote down is of this history. Raises ``ValueError`` if that
        can't be told."""
        if self.seal_key is None:
            raise ArkError("this ark has no key to check seals with")
        return promise.seal_matches(self.world, given, self.seal_key)

    def whose(self, key: str) -> str | None:
        """The player a key belongs to."""
        given = hashlib.sha256(key.encode()).hexdigest()
        return next((p for p, h in self.keys.items() if h == given), None)


@contextlib.contextmanager
def _opened(path: Path) -> Iterator[zipfile.ZipFile]:
    """The zip, with everything a damaged or hostile one can raise turned into ``ArkError``."""
    try:
        with zipfile.ZipFile(path) as inside:
            yield inside
    except (
        zipfile.BadZipFile,
        zlib.error,
        EOFError,
        NotImplementedError,  # a kind of compression Python doesn't have
        RuntimeError,  # a password
    ) as exc:
        if isinstance(exc, RecursionError | ReplayMismatch):
            raise
        raise ArkError(f"{path} is damaged, or isn't an ark: {exc}") from None


def read(path: str | Path, *, large: bool = False) -> Ark:
    """Check that an ark is whole and safe to unpack. Nothing in it is run. ``large`` allows more
    than a stranger's file should be trusted with."""
    path = Path(path)
    with _opened(path) as inside:
        infos = inside.infolist()
        names = [i.filename for i in infos]
        if len(infos) > MOST_FILES:
            raise ArkError(f"{path} has too many files in it")
        if MANIFEST not in names:
            raise ArkError(f"{path} isn't an ark (it has no {MANIFEST})")
        if len({n.casefold() for n in names}) < len(names):
            raise ArkError(f"{path} has two files of the same name in it")
        manifest = _manifest(_bytes(inside, MANIFEST, 64 * _BLOCK), path)
        files = manifest["files"]
        if set(files) != set(names) - {MANIFEST}:
            raise ArkError(f"{path} doesn't hold exactly the files it lists")
        lower = {n.casefold() for n in names}
        for info in infos:
            parts = info.filename.casefold().split("/")
            if any("/".join(parts[:i]) in lower for i in range(1, min(len(parts), 100))):
                raise ArkError(f"{path} has a file and a folder of the same name in it")
            kind = info.external_attr >> 16
            if not _safe(info.filename) or stat.S_ISLNK(kind) or stat.S_ISDIR(kind):
                raise ArkError(f"{path} has a file that would land somewhere else: {info.filename}")
        if sum(f["size"] for f in files.values()) > MOST_BYTES:
            raise ArkError(f"{path} would unpack to more than {MOST_BYTES // 1024**3} GB")
        for name in (WORLD, KEYS):
            if name not in files:
                raise ArkError(f"{path} has no {name}")
            if files[name]["size"] > MOST_WORLD and not large:
                raise ArkError(f"{name} is over {MOST_WORLD // 1024**2} MB. {_LARGE}")
        for name, said in files.items():
            _copy(inside, name, said, None)
    ours = {f"engine/{n}": hashlib.sha256(d).hexdigest() for n, d in engine_files()}
    theirs = {n: f["sha256"] for n, f in files.items() if n.startswith("engine/")}
    return Ark(path, manifest, ours == theirs)


def _manifest(data: bytes, path: Path) -> dict[str, Any]:
    try:
        manifest = json.loads(data)
        files = manifest["files"]
        fine = (
            isinstance(manifest["name"], str)
            and isinstance(manifest["questless"], str)
            and len(manifest["questless"]) <= 40
            and all(
                isinstance(f["sha256"], str) and type(f["size"]) is int and f["size"] >= 0
                for f in files.values()
            )
            and all(isinstance(line, str) for line in manifest["left_out"])
        )
        if manifest["format"] != FORMAT or not fine:
            raise ValueError
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        raise ArkError(f"{path} isn't a {FORMAT} file") from None
    return dict(manifest)


def _safe(name: str) -> bool:
    """Whether a path stays inside the folder it's unpacked to, on any computer."""
    parts = name.split("/")
    if len(parts) == 1:
        return name in (WORLD, KEYS, README, MAIN, MANIFEST)
    if parts[0] not in ("engine", "game"):
        return False
    try:
        if len(parts) > 50 or any(len(p.encode()) > 200 for p in parts):
            return False
    except UnicodeEncodeError:  # a name that isn't text
        return False
    return all(p and p not in (".", "..") and not _UNSAFE.search(p) for p in parts)


def _bytes(inside: zipfile.ZipFile, name: str, most: int) -> bytes:
    with inside.open(name) as part:
        data = part.read(most + 1)
    if len(data) > most:
        raise ArkError(f"{name} is too large")
    return data


def _copy(inside: zipfile.ZipFile, name: str, said: dict[str, Any], out: IO[bytes] | None) -> None:
    """Read one file, to ``out`` if given, and check it against the list."""
    digest, size = hashlib.sha256(), 0
    with inside.open(name) as part:
        while block := part.read(_BLOCK):
            size += len(block)
            if size > said["size"]:
                break
            digest.update(block)
            if out:
                out.write(block)
    if size != said["size"] or digest.hexdigest() != said["sha256"]:
        raise ArkError(f"{name} isn't what the ark's list says it is")


def check(path: str | Path, *, large: bool = False) -> Checked:
    """``read`` it, then replay the world from day 0 with the engine that is running now. Raises
    ``ArkError`` for a damaged ark and ``ReplayMismatch`` if its end doesn't follow from its
    history."""
    ark = read(path, large=large)
    files = ark.manifest["files"]
    with _opened(ark.path) as inside:
        save = json.loads(_bytes(inside, WORLD, files[WORLD]["size"]))
        text = _bytes(inside, KEYS, files[KEYS]["size"]).decode()
    keys, seal_key = persistence.parse_keys(text, KEYS)
    if not isinstance(save, dict) or "running" in save:
        raise ArkError(f"{WORLD} isn't a whole save")
    _plausible(save, large)
    world = _from_save(save)
    promised = world.original.promise
    says = {
        "name": world.original.name,
        "day": world.tick,
        "state_hash": save["state_hash"],
        "players": len(world.players),
        "promise": promise.promise_dict(promised) if promised else None,
        "standing": promise.standing_dict(world.standing) if promised else None,
    }
    if wrong := [k for k, v in says.items() if ark.manifest.get(k) != v]:
        raise ArkError(f"{MANIFEST} doesn't describe the world inside: {', '.join(wrong)}")
    if set(keys) - set(world.players):
        raise ArkError(f"{KEYS} has keys for people who never joined")
    if seal_key is not None and not seal_key.fits(world):
        raise ArkError(f"{KEYS} has the seal key of a world with other rules")
    return Checked(ark, world, keys, seal_key, _notes(ark, world))


@dataclass(frozen=True)
class Word:
    """What another world's history says about one. ``good`` is ``None`` if it can't tell."""

    good: bool | None
    text: str


def vouch(checked: Checked, witness: Checked) -> Word:
    """Whether a world's history is the one it told a partner about at the time. Linked worlds send
    each other a seal with every letter (docs/LINKED_WORLDS.md), and it stays in the partner's own
    history. Raises ``ArkError`` for worlds that can't have written to each other."""
    world, other = checked.world, witness.world
    if not isinstance(world, World) or world.original.port is None:
        raise ArkError("this world has no port, so no other world can have heard from it")
    if not isinstance(other, World) or other.original.port is None:
        raise ArkError("the witness has no port, so it can't have heard from another world")
    name, by = world.original.port.name, other.original.port.name
    heard: list[tuple[int, str]] = []
    more, lost, bare = "", 0, None
    for a in other.actions:
        if a["action"] != "hear_link" or a["args"]["partner"] != name:
            continue
        past = a["args"].get("past")
        if past is None:
            bare = a["tick"]
            continue
        day, bare = int(past.partition(":")[0]), None
        if heard and day < heard[-1][0]:
            lost = max(lost, heard[-1][0])
            more = (
                f" {name} once went back from day {heard[-1][0]} to day {day}: it was started "
                "again, or put back to an older copy."
            )
        heard.append((day, past))
    if not heard:
        return Word(None, f"{by} never got a seal from {name}, so it can't tell.")
    if checked.seal_key is None:
        raise ArkError("this ark has no key to check seals with")
    last = max(day for day, _ in heard)
    if last > world.tick:
        more += f" {by} heard from it until day {last}, so this copy stops short of that."
    if bare is not None:
        more += f" Its letters went on without a seal, the last on {by}'s day {bare}."
    here = [(day, past) for day, past in heard if day <= world.tick]
    if not here:
        return Word(None, f"{by} first heard from {name} on day {heard[0][0]}.{more}")
    # Each of them, not only the last: whoever changes the past can go on sending seals of it.
    true = promise.seals(world, [day for day, _ in here], checked.seal_key)
    wrong = [day for (day, past), fits in zip(here, true, strict=True) if past != fits]
    if not wrong:
        until = max(day for day, _ in here)
        if lost > world.tick:  # the seals of what it lived before can't be tried on this copy
            return Word(
                None,
                f"{name} told {by} of two histories. This copy fits every seal up to day {until}, "
                f"but it ends before some that {by} heard first, so it can't tell which of the two "
                f"it is.{more}",
            )
        text = f"Up to day {until} this is the history that {name} told {by} of at the time."
        return Word(True, text + more)
    return Word(
        False,
        f"This is NOT the history that {name} told {by} of at the time: {len(wrong)} of "
        f"{len(here)} seals don't fit, the first from day {min(wrong)}. Either one of the two was "
        f"changed later, or {name} lost its seal key and made a new one.{more}",
    )


UNREADABLE = (ValueError, KeyError, TypeError, AttributeError, OverflowError, RecursionError)


def _inside(ark: Ark) -> tuple[Any, dict[str, Any], dict[str, str], promise.SealKey | None]:
    """The rules, the save, the players' keys and the seal key in an ark that ``read`` has passed.
    This engine reads the rules, because another may write the same ones differently."""
    from questless.config import parse_scenario
    from questless.realm import parse_realm

    files = ark.manifest["files"]
    try:
        with _opened(ark.path) as inside:
            save = json.loads(_bytes(inside, WORLD, files[WORLD]["size"]))
            text = _bytes(inside, KEYS, files[KEYS]["size"]).decode()
        keys, seal_key = persistence.parse_keys(text, KEYS)
        realm = save.get("format") == REALM_FORMAT
        rules = parse_realm(save["realm"]) if realm else parse_scenario(save["scenario"])
        if type(save["tick"]) is not int or not all(
            type(a["tick"]) is int for a in save["actions"]
        ):
            raise ValueError("its days aren't numbers")
    except ArkError:
        raise
    except UNREADABLE as exc:
        raise ArkError(f"the world in {ark.path} can't be read: {exc}") from None
    return rules, save, keys, seal_key


def departs(older: Ark, newer: Ark) -> str | None:
    """Why ``newer`` isn't what became of the world in ``older``, or ``None`` if it is: the same
    rules, everything that was done by then, nothing slipped in since, and whatever its players
    need to go on with it. ``check`` the newer one as well: this doesn't replay either."""
    rules, was, keys, seal_key = _inside(older)
    rules_now, now, keys_now, seal_key_now = _inside(newer)
    if rules != rules_now:
        return "this world began with other rules than the older copy, or another promise"
    if now["tick"] < was["tick"]:
        return f"this copy is from day {now['tick']}, before the older one's day {was['tick']}"
    done, since = was["actions"], now["actions"]
    for n, action in enumerate(done):
        if n >= len(since) or since[n] != action:
            return (
                "its history isn't the one in the older copy: what was done on day "
                f"{action['tick']} is different"
            )
    if since[len(done) :] and since[len(done)]["tick"] < was["tick"]:
        return (
            "its history isn't the one in the older copy: something was added to day "
            f"{since[len(done)]['tick']}, which was over"
        )
    if lost := sorted(set(keys) - set(keys_now)):
        more = f" and {len(lost) - 5} more" if lost[5:] else ""
        return f"it has no key any more for {', '.join(lost[:5])}{more}, who couldn't play in it"
    if seal_key is not None and (seal_key_now is None or seal_key_now.key != seal_key.key):
        return (
            "it has another key for seals, or none, so seals that players wrote down don't fit it"
        )
    if _game(older) and not _game(newer):
        return "the game isn't in it any more"
    return None


def _game(ark: Ark) -> set[str]:
    return {name for name in ark.manifest["files"] if name.startswith("game/")}


def opens(ark: Ark, key: str) -> bool:
    """Whether a player's key opens a place in an ark that ``read`` has passed."""
    return hashlib.sha256(key.encode()).hexdigest() in _inside(ark)[2].values()


def changes(older: Ark, newer: Ark) -> list[str]:
    """What else is different between two copies. It can be honest, and is worth knowing."""
    out = []
    was, now = older.manifest["files"], newer.manifest["files"]
    here = _game(older) & _game(newer)
    empty = {n for n in here if was[n]["size"] and not now[n]["size"]}
    for names, what in (
        (_game(older) - _game(newer), "The game has lost files since your older copy"),
        (empty, "Files of the game are empty now"),
        ({n for n in here - empty if was[n]["sha256"] != now[n]["sha256"]}, "The game changed"),
    ):
        if names:
            some = sorted(names)[:5]
            more = f" and {len(names) - 5} more" if len(names) > 5 else ""
            out.append(f"{what}: {', '.join(some)}{more}.")
    keys, keys_now = _inside(older)[2], _inside(newer)[2]
    if others := sorted(p for p, h in keys.items() if keys_now.get(p, h) != h):
        out.append(f"{len(others)} of the players have another key than in your older copy.")
    engines = [
        {n: f["sha256"] for n, f in a.manifest["files"].items() if n.startswith("engine/")}
        for a in (older, newer)
    ]
    if engines[0] != engines[1]:
        out.append("The engine inside isn't the one in your older copy.")
    return out


def _plausible(save: dict[str, Any], large: bool) -> None:
    """Refuse what no world could have written, before spending time on it."""
    until, actions = save["tick"], save["actions"]
    if type(until) is not int or until < 0:
        raise ArkError(f"{WORLD} says it reached day {until!r}")
    if until > MOST_DAYS and not large:
        raise ArkError(f"{WORLD} says it reached day {until}, which would take long. {_LARGE}")
    if (much := _crowded(save)) and not large:
        raise ArkError(f"{WORLD} asks for {much}. {_LARGE}")
    before = 0
    for action in actions:
        day = action["tick"]
        if type(day) is not int or not before <= day <= until:
            raise ArkError(f"{WORLD} has something done on day {day!r}, which can't be")
        before = day


def addresses(ark: Ark) -> tuple[list[str], bool]:
    """Other computers that the game's own files name, such as ``api.harbour.example``, and whether
    all of them were read. A game that needs one stops working when that one does. It only reads
    text files, so it can't see into a game that was built into a program."""
    found: set[str] = set()
    left = MOST_TEXT
    with _opened(ark.path) as inside:
        for name in ark.manifest["files"]:
            if not name.startswith("game/") or not name.lower().endswith(_TEXT):
                continue
            with inside.open(name) as file:
                tail = b""
                block = file.read(_BLOCK)
                while block:
                    after = file.read(_BLOCK)
                    text = (tail + block).decode("utf-8", "replace")
                    tail = block[-_LONGEST_HOST:]  # one may begin here and end in the next
                    left -= len(block)
                    block = after
                    for match in _ADDRESS.finditer(text):
                        if after and match.end() > len(text) - 70:  # perhaps cut off; seen again
                            continue
                        host = match[1].lower()
                        if host not in _NO_MATTER and not host.startswith("127."):
                            found.add(host)
                        if len(found) >= MOST_HOSTS:
                            return sorted(found), False
                    if left <= 0:
                        return sorted(found), False
    return sorted(found), True


def _notes(ark: Ark, world: World | Realm) -> list[str]:
    out = [f"Left out: {line}" for line in ark.manifest["left_out"]]
    hosts, all_read = addresses(ark)
    if not all_read:
        out.append("The game has too much text to look through all of it for other computers.")
    if hosts:
        more = f" and {len(hosts) - 5} more" if hosts[5:] else ""
        out.append(
            f"The game's files name other computers: {', '.join(hosts[:5])}{more}. If the game "
            "needs them to run, it stops when they do."
        )
    rules = realm_dict(world.config) if isinstance(world, Realm) else to_dict(world.original)
    if n := sum(1 for _ in _emails([rules, world.actions])):
        out.append(
            f"{n} {'text looks' if n == 1 else 'texts look'} like an email address. Somebody typed "
            "it into the world, and it can't be taken out without changing its history."
        )
    if signers := {a["player"] for a in world.actions if a["action"] == "sign_with"}:
        n = sum("signed" in a for a in world.actions)
        out.append(
            f"{len(signers)} {'player has' if len(signers) == 1 else 'players have'} signed what "
            f"they did ({n} actions). Every signature was checked."
        )
    for a in world.actions:
        if a["action"] == "unlock":
            out.append(
                f"Whoever ran this world turned off {a['args']['who']}'s signing on day "
                f"{a['tick']}: {a['args']['why']}"
            )
    return out


def _emails(data: Any) -> Iterator[str]:
    waiting = [data]
    while waiting:
        item = waiting.pop()
        if isinstance(item, str):
            yield from _EMAIL.findall(item)
        elif isinstance(item, dict):
            waiting += [*item.keys(), *item.values()]
        elif isinstance(item, Iterable):
            waiting += item


# --- opening ------------------------------------------------------------------------------------


def open_ark(
    path: str | Path,
    folder: str | Path,
    *,
    keeper: str | None = None,
    why: str | None = None,
    practice: bool = False,
    today: str | None = None,
    large: bool = False,
    trust_clock: bool = False,
) -> Checked:
    """Check an ark and unpack it to a new folder, ready to run with ``play.py``. ``keeper`` takes
    the world over, if its promise allows that today. ``practice`` only tries it out: nothing is
    recorded, and the world is still its keeper's. ``trust_clock`` is for a world whose last sign of
    life has a date still to come: whoever opens it says that date was the wrong one."""
    folder = Path(folder).resolve()
    if folder.exists() and (not folder.is_dir() or any(folder.iterdir())):
        raise ArkError(f"{folder} already exists and isn't empty")
    checked = check(path, large=large)
    world, ark = checked.world, checked.ark
    if keeper is not None and practice:
        raise ArkError("either take the world over or practise, not both")
    if world.original.promise is None:
        if keeper is not None:
            raise ArkError("this world made no promise, so there is nothing to take over: open it")
    elif keeper is not None:
        args: dict[str, Any] = {
            "keeper": keeper,
            "why": why or "They carried it on from a copy.",
            "today": today or str(promise.today()),
            "origin": ark.manifest["state_hash"],
            **({"trust_clock": True} if trust_clock else {}),
        }
        if isinstance(world, Realm):
            world.act("hand_over", **args)
        else:
            apply_action(world, "hand_over", **args)
    elif not practice:
        raise ArkError("say who takes the world over (--keeper NAME), or only try it (--practice)")
    folder.parent.mkdir(parents=True, exist_ok=True)
    # Somewhere else on the same disk first, so that whatever goes wrong leaves nothing half done.
    there = folder.exists()
    beside = folder if there else folder.parent
    with tempfile.TemporaryDirectory(dir=beside, prefix=".opening-") as part:
        new = Path(part, "world")
        _unpack(checked, new)
        if there:  # it may be a disk of its own, or where somebody is working, so fill it
            if any(item != Path(part) for item in folder.iterdir()):  # checking takes a while
                raise ArkError(f"something else was put in {folder} meanwhile, so it isn't empty")
            for item in list(new.iterdir()):
                os.replace(item, folder / item.name)
        else:
            os.replace(new, folder)
    return checked


def _unpack(checked: Checked, folder: Path) -> None:
    folder.mkdir()
    with _opened(checked.ark.path) as inside:
        for name, said in checked.ark.manifest["files"].items():
            if name in (WORLD, KEYS, MAIN):
                continue
            target = folder.joinpath(*name.split("/"))
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("xb") as out:
                _copy(inside, name, said, out)
    save, world = folder / WORLD, checked.world
    persistence.write_whole(world, save)
    (folder / "play.py").write_text(_PLAY, encoding="utf-8")
    persistence.write_keys(save, checked.keys, checked.seal_key)


def drill(path: str | Path, *, large: bool = False) -> Checked:
    """Practise losing whoever runs the world: open the ark somewhere new, run a day, stop, and open
    what that left. Raises what went wrong."""
    from questless.server import host

    with tempfile.TemporaryDirectory() as temporary:
        folder = Path(temporary, "world")
        checked = open_ark(path, folder, practice=True, large=large)
        save = folder / WORLD
        game = host(None, save=save)
        game.advance()
        game.close()
        if _from_save(persistence.read_save(save)).tick != checked.world.tick + 1:
            raise ArkError("the world didn't reach the next day")
    return checked

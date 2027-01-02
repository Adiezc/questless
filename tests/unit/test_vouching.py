# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""Linked worlds keep each other's seals, so nobody can rewrite one's past without the others'."""

import json
import shutil

import pytest

from questless import Simulation, ark, link, persistence, promise
from questless.cli import main
from questless.persistence import replay
from questless.server import Game
from questless.sim import port
from tests.unit.test_post import GOODS, KEY, both, days, files, saves, serving, the_link

__all__ = ["files", "saves"]  # fixtures

PAST = "39:" + "a" * 40


@pytest.fixture(scope="module")
def lived(saves, tmp_path_factory):
    """Harbour and valley after twelve days of letters, as their servers left them."""
    folder = tmp_path_factory.mktemp("lived")
    for name in ("harbour", "valley"):
        shutil.copy(saves / name, folder / name)
    with both(folder) as (a, b):
        days(a, b, 12)
        assert the_link(b, "harbour")["past"].startswith(("50:", "51:", "52:"))
        assert the_link(a, "valley")["past"] is not None
    return folder


def made(file, folder):
    return ark.make(file, folder / f"{file.name}.ark").path


def rewritten(file, folder, change, until=None, key=None):
    """An ark of a world whose past somebody changed, which still adds up."""
    data = json.loads(file.read_text())
    actions = json.loads(json.dumps(data["actions"]))
    change(actions)
    old = Simulation.load(file)
    world = replay(old.world.original, actions, until or old.world.tick)
    out = folder / f"changed-{file.name}"
    persistence.save(world, out)
    keys, seal_key = persistence.read_keys(file)
    persistence.write_keys(out, keys, key or seal_key)
    return made(out, folder)


def test_a_partner_vouches_for_the_true_history(lived, tmp_path, capsys):
    ours, theirs = made(lived / "harbour", tmp_path), made(lived / "valley", tmp_path)
    word = ark.vouch(ark.check(ours), ark.check(theirs))
    assert word.good is True and "told valley" in word.text
    assert ark.vouch(ark.check(theirs), ark.check(ours)).good is True
    assert main(["ark", "check", str(ours), "--witness", str(theirs)]) == 0
    assert "this is the history that harbour told valley of" in capsys.readouterr().out


def test_a_changed_past_shows(lived, tmp_path, capsys):
    witness = made(lived / "valley", tmp_path)
    buy = {"tick": 41, "action": "buy", "args": {"good": "food", "qty": 1}}

    def slip_in(actions):
        actions.insert(next(i for i, a in enumerate(actions) if a["tick"] >= 41), buy)

    changed = rewritten(lived / "harbour", tmp_path, slip_in)
    word = ark.vouch(ark.check(changed), ark.check(witness))
    assert word.good is False and "NOT the history" in word.text
    assert main(["ark", "check", str(changed), "--witness", str(witness)]) == 1
    assert "the first from day 4" in capsys.readouterr().out


def test_sending_true_seals_of_a_changed_past_does_not_help(lived, tmp_path):
    """Whoever rewrites the past can go on with it. The seals from before still tell."""
    buy = {"tick": 41, "action": "buy", "args": {"good": "food", "qty": 1}}
    changed = rewritten(lived / "harbour", tmp_path, lambda a: a.insert(1, buy))
    checked = ark.check(changed)
    data = json.loads((lived / "valley").read_text())
    later = [a for a in data["actions"] if a["action"] == "hear_link"][-1]
    day = int(later["args"]["past"].split(":")[0])
    later["args"]["past"] = promise.seal(checked.world, day, checked.seal_key)
    original = Simulation.load(lived / "valley").world
    persistence.save(replay(original.original, data["actions"], original.tick), tmp_path / "v")
    persistence.write_keys(tmp_path / "v", {}, None)
    assert ark.vouch(checked, ark.check(made(tmp_path / "v", tmp_path))).good is False


def test_a_copy_that_stops_short_says_so(lived, tmp_path):
    witness = ark.check(made(lived / "valley", tmp_path))
    short = rewritten(
        lived / "harbour",
        tmp_path,
        lambda a: a.__setitem__(slice(None), [x for x in a if x["tick"] < 45]),
        until=45,
    )
    word = ark.vouch(ark.check(short), witness)
    assert word.good is True and "stops short" in word.text


def test_another_key_for_seals_shows(lived, tmp_path):
    witness = ark.check(made(lived / "valley", tmp_path))
    world = Simulation.load(lived / "harbour").world
    other = rewritten(lived / "harbour", tmp_path, lambda a: None, key=promise.SealKey.new(world))
    word = ark.vouch(ark.check(other), witness)
    assert word.good is False and "lost its seal key" in word.text


def test_who_cannot_vouch(lived, saves, tmp_path):
    ours = ark.check(made(lived / "harbour", tmp_path))
    fresh = tmp_path / "valley"
    shutil.copy(saves / "valley", fresh)
    word = ark.vouch(ours, ark.check(made(fresh, tmp_path)))
    assert word.good is None and "never got a seal" in word.text
    Simulation.from_scenario("baseline").save(tmp_path / "alone")
    alone = ark.check(made(tmp_path / "alone", tmp_path))
    for a, b in ((ours, alone), (alone, ours)):
        with pytest.raises(ark.ArkError, match="no port"):
            ark.vouch(a, b)


# --- letters ------------------------------------------------------------------------------------


def ready(files):
    sim = Simulation.load(files / "valley")
    sim.act("open_link", partner="harbour", goods=GOODS)
    return sim


def letter(number=1, past=PAST, **changes):
    plain = {"series": 1, "number": number, "goods": {}, "asks": {}}
    envelope = link.seal(
        "harbour", "valley", {**plain, "prices": dict.fromkeys(GOODS, 10)}, KEY, past
    )
    return {**envelope, **changes}


def test_a_seal_is_signed_with_the_letter(files):
    sim = ready(files)
    bare = letter()
    del bare["past"]
    for wrong in (letter(past="39:" + "b" * 40) | {"past": PAST}, bare, letter(past=None, past_=1)):
        with pytest.raises(link.LinkError):
            link.receive(sim, "harbour", wrong, KEY)
    for odd in (
        "",
        "39",
        "39:" + "A" * 40,
        PAST + "\n",
        "1234567890:" + "a" * 40,
        "-1:" + "a" * 40,
    ):
        with pytest.raises(link.LinkError, match="expected a seal"):
            link.receive(sim, "harbour", letter(past=odd), KEY)
    assert link.receive(sim, "harbour", letter(), KEY) == "heard"
    assert sim.port()["links"]["harbour"]["past"] == PAST


def test_a_partner_without_seals_changes_nothing(files):
    sim = ready(files)
    link.receive(sim, "harbour", letter(past=None), KEY)
    assert "past" not in sim.world.actions[-1]["args"]
    assert "past" not in port.state(sim.world)["port"]["links"]["harbour"]


@pytest.mark.parametrize(
    ("now", "says"),
    [
        ("12:" + "a" * 40, "put back to an older copy"),
        ("39:" + "b" * 40, "another seal for day 39"),
    ],
)
def test_a_partner_whose_past_changes_is_talked_about(files, now, says):
    sim = ready(files)
    link.receive(sim, "harbour", letter(), KEY)
    while sim.port()["links"]["harbour"]["letter"] < 2:
        sim.step()
    link.receive(sim, "harbour", letter(3, now), KEY)
    told = [e for e in sim.events() if e["type"] == "link.retold"]
    assert len(told) == 1 and says in told[0]["text"]
    assert told[0]["data"] == {"was": PAST, "now": now}
    again = replay(sim.world.original, sim.world.actions, sim.day)
    assert again.state_hash() == sim.world.state_hash()


def test_the_key_for_seals_is_kept_for_a_linked_world_of_one_player(files):
    with serving(files / "valley") as c:
        c.post("/v1/step", {})
        key = c.server.game.seal_key
    with serving(files / "valley") as c:
        assert key is not None and c.server.game.seal_key == key


def test_a_world_that_started_again_is_not_vouched_for(lived, tmp_path):
    """The seals of what it lived before are from later days than its new history has."""
    witness = json.loads((lived / "valley").read_text())
    heard = [a for a in witness["actions"] if a["action"] == "hear_link"]
    checked = ark.check(made(lived / "harbour", tmp_path))
    for a, day in zip(heard, range(80, 90), strict=False):  # as if from a longer life before
        a["args"]["past"] = f"{day}:" + "c" * 40
    heard[-1]["args"]["past"] = promise.seal(checked.world, 50, checked.seal_key)
    world = Simulation.load(lived / "valley").world
    persistence.save(replay(world.original, witness["actions"], world.tick), tmp_path / "v")
    word = ark.vouch(checked, ark.check(made(tmp_path / "v", tmp_path)))
    assert word.good is None and "two histories" in word.text


def test_letters_without_a_seal_are_mentioned(lived, tmp_path):
    witness = json.loads((lived / "valley").read_text())
    del [a for a in witness["actions"] if a["action"] == "hear_link"][-1]["args"]["past"]
    world = Simulation.load(lived / "valley").world
    persistence.save(replay(world.original, witness["actions"], world.tick), tmp_path / "v")
    word = ark.vouch(
        ark.check(made(lived / "harbour", tmp_path)), ark.check(made(tmp_path / "v", tmp_path))
    )
    assert word.good is True and "went on without a seal" in word.text


def test_a_bad_witness_is_named(lived, tmp_path, capsys):
    ours = made(lived / "harbour", tmp_path)
    assert main(["ark", "check", str(ours), "--witness", str(tmp_path / "nope.ark")]) == 2
    told = capsys.readouterr()
    assert "could not use the witness" in told.err and "nope.ark" in told.err
    assert "harbour.ark" not in told.err and not told.out


def test_a_lost_key_for_seals_is_said(lived, tmp_path):
    shutil.copy(lived / "harbour", tmp_path / "harbour")
    game = Game(None, save=tmp_path / "harbour")
    assert any("linked worlds kept seals" in w for w in game.warnings)
    assert game._past() is None  # until the new key is on disk
    game.write_save()
    assert game._past() is not None
    assert not Game(None, save=tmp_path / "harbour").warnings

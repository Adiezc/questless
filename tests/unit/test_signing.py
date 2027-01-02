# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""Players who sign what they do: nobody else can act as them, whoever runs the world included."""

import json
import shutil
import subprocess

import pytest

from questless import Simulation, ark, persistence, signing
from questless.audit import _replay_lenient
from questless.bundled import find_scenario
from questless.player import ActionError, apply_action
from questless.realm import Realm
from tests.unit.test_server import serving
from tests.unit.test_shared_server import HOST, Table

# RFC 8032, section 7.1: secret, public, message, signature.
RFC = [
    (
        "9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60",
        "d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a",
        "",
        "e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e065224901555fb8821590a33bacc61e39701cf9b4"
        "6bd25bf5f0595bbe24655141438e7a100b",
    ),
    (
        "c5aa8df43f9f837bedb7442f31dcb7b166d38535076f094b85ce3a2e0b4458f7",
        "fc51cd8e6218a1a38da47ed00230f0580816ed13ba3303ac5deb911548908025",
        "af82",
        "6291d657deec24024827e69c3abe01a30ce548a284743a445e3680d7db5ac3ac18ff9b538d16f290ae67f760984dc6"
        "594a7c15e9716ed28dc027beceea1ec40a",
    ),
]
SECRET = RFC[0][0]
PUBLIC = RFC[0][1]
OTHER = RFC[1][0]
FRESH = "0123456789abcdef" * 2


def town(name="shared_town", players=("ada", "ben")):
    sim = Simulation.from_scenario(find_scenario(name))
    for p in players:
        sim.join(p)
    return sim


def signer(name="shared_town"):
    sim = town(name)
    sim.seat("ada").sign_with(PUBLIC, FRESH)
    return sim


def signed(sim, action, secret=SECRET, player="ada", day=None, chain=None, **args):
    chain = sim.world.players[player].chain if chain is None else chain
    text = signing.write(player, sim.day if day is None else day, chain, action, args)
    return signing.sealed(secret, text)


# --- the arithmetic -----------------------------------------------------------------------------


@pytest.mark.parametrize(("secret", "public", "message", "signature"), RFC)
def test_it_agrees_with_the_standard(secret, public, message, signature):
    message = bytes.fromhex(message)
    assert signing.public_of(secret) == public
    assert signing.sign(secret, message) == signature
    assert signing.verify(public, message, signature)
    assert not signing.verify(public, message + b"x", signature)
    for i in (0, 40, 70, 127):
        other = "1" if signature[i] != "1" else "2"
        assert not signing.verify(public, message, signature[:i] + other + signature[i + 1 :])


def test_a_signature_has_one_form():
    _, public, message, signature = RFC[1]
    s = int.from_bytes(bytes.fromhex(signature[64:]), "little") + signing._L
    again = signature[:64] + s.to_bytes(32, "little").hex()
    assert not signing.verify(public, bytes.fromhex(message), again)
    assert not signing.verify(public, bytes.fromhex(message), signature.upper())


def test_keys_that_anybody_could_sign_for_are_refused():
    one = (1).to_bytes(32, "little").hex()  # the point that adds nothing
    minus_one = (signing._P - 1).to_bytes(32, "little").hex()
    beyond = (signing._P + 1).to_bytes(32, "little").hex()
    for bad in (one, minus_one, "00" * 32, beyond, PUBLIC.upper(), PUBLIC[:-1], "", None, 5):
        assert not signing.is_public(bad), bad
    assert all(signing.is_public(signing.public_of(signing.new_secret())) for _ in range(3))


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
def test_what_a_browser_signs_is_accepted():
    """The code in docs/SHARED_WORLDS.md, which uses what every browser has."""
    guide = (find_docs() / "SHARED_WORLDS.md").read_text()
    script = guide.split("```js\n")[1].split("```")[0]
    sim = town()
    script += f"""
    const me = await newPlayer("Shared Town", "ada")
    const first = me.signWith()
    const one = await me.sign({sim.day}, "buy", {{good: "food", qty: 2}})
    await me.taken(one.signed)
    const two = await me.sign({sim.day}, "ready", {{}})
    console.log(JSON.stringify([first, one, two]))
    """
    out = subprocess.run(
        ["node", "--input-type=module", "-e", script], capture_output=True, text=True, timeout=60
    )
    assert out.returncode == 0, out.stderr
    first, one, two = json.loads(out.stdout)
    assert first["action"] == "sign_with"
    sim.seat("ada").act(first["action"], **first["args"])
    assert sim.seat("ada").act_signed(one["signed"]) == 2
    sim.seat("ada").act_signed(two["signed"])


def find_docs():
    from pathlib import Path

    return Path(__file__).parents[2] / "docs"


# --- acting -------------------------------------------------------------------------------------


def test_nothing_counts_as_theirs_unless_they_signed_it():
    sim = signer()
    ada = sim.seat("ada")
    before = sim.world.state_hash()
    with pytest.raises(ActionError, match="signs what they do"):
        ada.buy("food", 1)
    for wrong in (
        signed(sim, "buy", secret=OTHER, good="food", qty=1),
        signed(sim, "buy", day=sim.day + 1, good="food", qty=1),
        signed(sim, "buy", day=True, good="food", qty=1),
        signed(sim, "buy", chain="0" * 64, good="food", qty=1),
        signed(sim, "buy", player="ben", chain="", good="food", qty=1),
        {"text": "{}", "signature": "00"},
        {"text": "[" * 60_000, "signature": "00"},
        {"text": "x" * (signing.LONGEST + 1), "signature": ""},
        {"text": "{}"},
        "text",
        {**signed(sim, "buy", good="food", qty=1), "more": 1},
    ):
        with pytest.raises(ActionError):
            ada.act_signed(wrong)
    good = signed(sim, "buy", good="food", qty=2)
    for args in ({"good": "food", "qty": 3}, {"good": "food", "qty": 2.0}, {"good": "food"}):
        with pytest.raises(ActionError, match="something else"):
            apply_action(sim.world, "buy", player="ada", signed=good, **args)
    with pytest.raises(ActionError, match="'signed'"):
        ada.act("buy", good="food", qty=2, signed=good)
    assert sim.world.state_hash() == before
    assert ada.act_signed(good) == 2
    with pytest.raises(ActionError, match="doesn't follow"):
        ada.act_signed(good)  # once is once
    assert sim.seat("ben").buy("food", 1) == 1  # Ben doesn't sign, and needn't


def test_whoever_runs_the_world_can_only_say_they_were_there():
    sim = signer("lasting_town")
    ada = sim.seat("ada")
    ada.ready()
    for action, args in (
        ("vote", {"by": "ada", "proposal": "P-0001", "yes": True}),
        ("vote", {"by": " ada", "proposal": "P-0001", "yes": True}),
        ("propose", {"by": "ada\n", "pressure": "hard_winter", "days": 10, "why": "x"}),
        ("propose_rule", {"by": "ada ", "rule": "town.market_tax", "value": 0.1, "why": "x"}),
        ("press", {"by": " ada ", "pressure": "hard_winter", "days": 10, "why": "x"}),
        ("propose", {"by": "ada", "pressure": "drought", "days": 9, "why": "x"}),
        ("press", {"by": "ada", "pressure": "drought", "days": 9, "why": "x"}),
    ):
        with pytest.raises(ActionError, match="nobody else can do this as them"):
            sim.act(action, **args)
    with pytest.raises(ActionError, match="only a player signs"):
        apply_action(sim.world, "shock", signed=signed(sim, "shock"))


def test_their_name_is_filled_in_for_a_vote():
    sim = signer("lasting_town")
    asked = {"pressure": "hard_winter", "days": 10, "why": "we want a story"}
    sim.seat("ben").act("propose", **asked)
    for by in ({}, {"by": "ada"}):
        sim.seat("ada").act_signed(signed(sim, "vote", proposal="P-0001", yes=True, **by))
    with pytest.raises(ActionError, match="can't act as"):
        sim.seat("ada").act_signed(signed(sim, "vote", proposal="P-0001", yes=True, by="ben"))
    again = persistence.replay(sim.world.original, sim.world.actions, sim.day)
    assert again.state_hash() == sim.world.state_hash()


def test_a_key_is_changed_with_the_old_one():
    sim = signer()
    ada, public = sim.seat("ada"), signing.public_of(OTHER)
    with pytest.raises(ActionError, match="signs what they do"):
        ada.sign_with(public, FRESH)  # somebody with their ordinary key
    ada.act_signed(signed(sim, "sign_with", public=public, fresh=FRESH[::-1]))
    with pytest.raises(ActionError, match="isn't ada's signature"):
        ada.act_signed(signed(sim, "buy", good="food", qty=1))
    assert sim.world.players["ada"].chain == signing.next_link(
        sim.world.actions[-1]["signed"]["text"]
    )
    assert ada.act_signed(signed(sim, "buy", secret=OTHER, good="food", qty=1)) == 1


def test_a_lost_key_is_given_up_in_the_open():
    sim = signer()
    with pytest.raises(ActionError, match="only whoever runs"):
        sim.seat("ben").act("unlock", who="ada", why="x")
    for bad in ({"who": "ben", "why": "x"}, {"who": "cy", "why": "x"}, {"who": "ada", "why": ""}):
        with pytest.raises(ActionError):
            sim.act("unlock", **bad)
    sim.act("unlock", who="ada", why="lost their phone")
    assert sim.seat("ada").buy("food", 1) == 1
    told = [e for e in sim.seat("ben").events() if e["type"] in ("player.signs", "player.unlocked")]
    assert [e["type"] for e in told] == ["player.signs", "player.unlocked"]
    assert told[0]["data"]["key"] == PUBLIC and "lost their phone" in told[1]["text"]
    assert [p["signs"] for p in sim.players()] == [False, False]


def test_an_old_chain_never_starts_again():
    sim = signer()
    buy = signed(sim, "buy", good="food", qty=1)
    sim.seat("ada").act_signed(buy)
    sim.act("unlock", who="ada", why="x")
    with pytest.raises(ActionError, match="used before"):
        sim.seat("ada").sign_with(PUBLIC, FRESH)
    sim.seat("ada").sign_with(PUBLIC, FRESH[::-1])
    with pytest.raises(ActionError, match="doesn't follow"):
        sim.seat("ada").act_signed(buy)


def test_the_same_opening_counts_differently_in_another_world():
    other = signer("lasting_town").world.players["ada"].chain
    assert signer().world.players["ada"].chain != other


def test_what_a_program_remembers_lets_nothing_wrong_in():
    sim = signer()
    plain = signed(sim, "buy", good="food", qty=1)["text"]
    good = signing.sealed(SECRET, "\n" + plain)
    signing.check(
        good,
        PUBLIC,
        "ada",
        sim.day,
        sim.world.players["ada"].chain,
        "buy",
        {"good": "food", "qty": 1},
    )  # remembered now
    with pytest.raises(ActionError, match="128"):
        sim.seat("ada").act_signed({"text": plain, "signature": good["signature"] + "\n"})
    assert not signing._verified(PUBLIC, plain, good["signature"] + "\n")


def test_what_cannot_be_a_key_is_refused():
    sim = town()
    for public, fresh in ((PUBLIC[:-1], FRESH), ("00" * 32, FRESH), (PUBLIC, "ab"), (PUBLIC, 5)):
        with pytest.raises(ActionError):
            sim.seat("ada").sign_with(public, fresh)
    with pytest.raises(ActionError, match="hasn't shown"):
        sim.seat("ada").act_signed(signed(sim, "buy", good="food", qty=1))
    with pytest.raises(ActionError, match="one player"):
        Simulation.from_scenario(find_scenario("baseline")).act(
            "sign_with", public=PUBLIC, fresh=FRESH
        )


def test_not_yet_in_a_world_of_several_towns():
    realm = Realm.from_file(find_docs().parent / "scenarios/realms/shared_valleys.toml")
    realm.join("ada")
    here = realm.town(realm.people["ada"].here)
    with pytest.raises(ActionError, match="several towns"):
        here.seat("ada").sign_with(PUBLIC, FRESH)


# --- the history --------------------------------------------------------------------------------


def played():
    sim = signer("lasting_town")
    sim.seat("ada").act_signed(signed(sim, "buy", good="food", qty=2))
    sim.step(3)
    sim.seat("ada").act_signed(signed(sim, "buy", good="food", qty=1))
    sim.step(2)
    return sim


def test_signatures_are_checked_again_whenever_the_world_is_opened(tmp_path):
    sim = played()
    sim.save(tmp_path / "w.json")
    signing._seen.clear()  # as in another program
    save = json.loads((tmp_path / "w.json").read_text())
    assert Simulation.load(tmp_path / "w.json").world.state_hash() == sim.world.state_hash()

    def forged(change):
        actions = json.loads(json.dumps(save["actions"]))
        change(actions)
        with pytest.raises(ActionError):
            persistence.replay(sim.world.original, actions, sim.day)

    at = [i for i, a in enumerate(save["actions"]) if "signed" in a]
    forged(lambda a: a[at[0]]["args"].update(qty=1))
    forged(lambda a: a[at[0]].pop("signed"))
    forged(lambda a: a.pop(at[0]))  # the next one names it
    forged(lambda a: a[at[1]].update(tick=4))
    forged(lambda a: a.append({**a[at[1]], "tick": 4}))


def test_a_copy_and_the_original_take_different_signatures(tmp_path):
    sim = played()
    ark.make(sim.save(tmp_path / "w.json"), tmp_path / "w.ark")
    assert any("1 player has signed" in n for n in ark.check(tmp_path / "w.ark").notes)
    for_the_original = signed(sim, "buy", good="food", qty=1)
    world = ark.check(tmp_path / "w.ark").world
    args = {"keeper": "ben", "why": "the studio closed", "today": "2032-01-01", "agreed": True}
    apply_action(world, "hand_over", **args, origin=sim.world.state_hash())
    with pytest.raises(ActionError, match="doesn't follow"):
        apply_action(world, "buy", player="ada", signed=for_the_original, good="food", qty=1)
    chain = signing.after_handover(
        sim.world.players["ada"].chain, "ben", "2032-01-01", sim.world.state_hash()
    )
    assert world.players["ada"].chain == chain  # they can work it out themselves


def test_what_ifs_still_work():
    sim = played()
    world, dropped, rejected = _replay_lenient(
        sim.world, sim.world.original, sim.world.actions[:-1], sim.day
    )
    assert (dropped, rejected) == ([], []) and world.tick == sim.day


def test_nothing_changes_for_those_who_do_not_sign():
    sim = town()
    sim.seat("ada").buy("food", 2)
    assert "sign" not in json.dumps(sim.world.actions)
    from questless.sim import players

    assert "sign" not in players.state(sim.world)


# --- over HTTP ----------------------------------------------------------------------------------


@pytest.fixture
def table():
    with serving("shared_town", token=HOST) as client:
        yield Table(client)


def test_signing_over_http(table):
    assert table.get("ada", "/v1/player")[1]["signing"] is None
    status, said = table.act("ada", "sign_with", public=PUBLIC, fresh=FRESH)
    chain = signing.first_link("Shared Town", "ada", PUBLIC, FRESH)
    assert status == 200 and said["player"]["signing"] == {"public": PUBLIC, "chain": chain}
    buy = {"action": "buy", "args": {"good": "food", "qty": 1}}
    assert table.post("ada", "/v1/actions", buy)[0] == 409
    assert table.post("host", "/v1/actions?as=ada", buy)[0] == 409

    def envelope(**args):
        text = signing.write("ada", said["day"], chain, "buy", args)
        return {"signed": signing.sealed(SECRET, text)}

    first = envelope(good="food", qty=1)
    assert table.post("ben", "/v1/actions", first)[0] == 403
    assert table.post("host", "/v1/actions?as=ben", first)[0] == 403
    assert table.post("ada", "/v1/actions", {**first, **buy})[0] == 400
    assert table.post("ada", "/v1/actions", envelope(good="food"))[0] == 400
    for bad in (None, {}, [], "x", {"text": "{}", "signature": ""}):
        assert table.post("ada", "/v1/actions", {"signed": bad})[0] == 400
    status, done = table.post("ada", "/v1/actions", first)
    assert status == 200 and done["result"] == 1
    chain = signing.next_link(first["signed"]["text"])
    assert done["player"]["signing"]["chain"] == chain
    status, done = table.post("host", "/v1/actions", envelope(good="food", qty=1))
    assert status == 200 and done["player"]["id"] == "ada"  # whoever carries it, it's theirs
    assert table.post("ada", "/v1/ready")[0] == 200
    assert {p["id"]: p["signs"] for p in table.get("ben", "/v1/players")[1]["players"]} == {
        "ada": True,
        "ben": False,
    }
    text = signing.write("ada", said["day"], "", "hear_link", {"partner": "x", "letter": {}})
    assert table.post("ada", "/v1/actions", {"signed": signing.sealed(SECRET, text)})[0] == 400

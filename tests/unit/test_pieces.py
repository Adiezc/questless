# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""Pieces: files that add to a world, and the credit that travels with them."""

import json

import pytest

from questless import policy
from questless.api import Simulation
from questless.check import check
from questless.cli import main
from questless.config import ConfigError, load_scenario, parse_scenario, to_dict
from questless.sim.ledger import ConservationError
from questless.sim.world import World
from tests.conftest import SCENARIOS

CREDIT = '[credit]\nname = "{0}"\nby = "{0} author"\nlicence = "MIT"\n'
BANK = """
[institutions.{0}]
name = "{0}"
treasury = 300
staff = {{ title = "teller", seats = 1, wage = 1 }}
deposits = {{ fee_share = 0.25 }}
if_it_fails = {{ grace_days = 5, pay_first = ["savers"], remainder = "town" }}
"""
SHOCK = """
[[shocks]]
name = "{0}"
effect = "site_output"
site = "{1}"
start = 5
duration = 10
factor = 0.3
"""


@pytest.fixture
def make(tmp_path):
    """Write a file; ``make.world`` writes one that extends a shipped scenario."""

    def write(name: str, text: str):
        path = tmp_path / f"{name}.toml"
        path.write_text(text, encoding="utf-8")
        return path

    def world(uses: str, rest: str = "", extends: str = "baseline"):
        parent = (SCENARIOS / f"{extends}.toml").as_posix()
        head = f'[scenario]\nextends = "{parent}"\nname = "Mine"\nuses = {uses}\n'
        return write("world", head + rest)

    write.world = world
    return write


def test_a_world_gets_everything_its_pieces_bring(make):
    make("bank", CREDIT.format("Bank") + BANK.format("bank"))
    make("flood", CREDIT.format("Flood") + SHOCK.format("Flood", "mine"))
    make("blight", SHOCK.format("Blight", "farms"))
    cfg = load_scenario(make.world('["bank.toml", "flood.toml", "blight.toml"]'))
    assert list(cfg.institutions) == ["bank"]
    assert [s.name for s in cfg.shocks] == ["Flood", "Blight"]
    assert [c.by for c in cfg.credits] == ["Bank author", "Flood author"]


def test_pieces_add_to_the_shocks_a_world_has_or_sets(make):
    make("flood", SHOCK.format("Flood", "mine"))
    cfg = load_scenario(make.world('["flood.toml"]', extends="drought"))
    assert [s.name for s in cfg.shocks] == ["Drought", "Flood"]
    own = SHOCK.format("Own", "farms")  # replaces the drought, as it does without pieces
    cfg = load_scenario(make.world('["flood.toml"]', own, extends="drought"))
    assert [s.name for s in cfg.shocks] == ["Own", "Flood"]


def test_only_shocks_that_will_really_be_there_count_as_repeats(make):
    make("flood", SHOCK.format("Flood", "mine"))
    make.world('["flood.toml"]').rename(make("first", ""))
    own = '[scenario]\nextends = "first.toml"\nuses = ["flood.toml"]\n'
    cfg = load_scenario(make("second", own + SHOCK.format("Own", "farms")))
    assert [s.name for s in cfg.shocks] == ["Own", "Flood"]
    with pytest.raises(ConfigError, match="use each piece once"):
        load_scenario(make.world('["flood.toml"]', SHOCK.format("Flood", "mine")))


def test_the_world_has_the_last_word(make):
    make("bank", BANK.format("bank"))
    cfg = load_scenario(make.world('["bank.toml"]', "[institutions.bank]\ntreasury = 555\n"))
    assert cfg.institutions["bank"].treasury == 555
    assert cfg.institutions["bank"].name == "bank"


def test_a_piece_cannot_reach_into_a_world_that_extends_nothing(make):
    station = (SCENARIOS / "station.toml").read_text(encoding="utf-8")
    world = station.replace("[scenario]\n", '[scenario]\nuses = ["p.toml"]\n', 1)
    path = make("whole", world)
    make("p", "[professions.pilot]\noutput = { ore = 50 }\n")
    with pytest.raises(ConfigError, match="can't change the world's own"):
        load_scenario(path)
    make("p", "[goods.ore]\nbase_price = 9\nprice_floor = 0.5\nprice_ceiling = 2.0\n")
    with pytest.raises(ConfigError, match="adds goods.ore, but there already is one"):
        load_scenario(path)


def test_a_world_that_defines_its_own_bank_does_not_get_half_of_a_pieces(make):
    make("bank", BANK.format("bank"))
    with pytest.raises(ConfigError, match="already is one"):
        load_scenario(make.world('["bank.toml"]', BANK.format("bank").replace("300", "900")))


def test_a_piece_can_give_a_storyteller_another_pressure_but_not_change_one(make):
    pressure = (
        '[story.pressures.{0}]\nname = "Fog"\neffect = "transport_capacity"\n'
        "factor = 0.5\ndays = [2, 9]\n"
    )
    make("p", pressure.format("fog"))
    cfg = load_scenario(make.world('["p.toml"]', extends="storytellers_town"))
    assert cfg.story is not None and {"fog", "hard_winter"} <= set(cfg.story.pressures)
    make("p", pressure.format("hard_winter"))
    with pytest.raises(ConfigError, match="already is one"):
        load_scenario(make.world('["p.toml"]', extends="storytellers_town"))


def test_rename_fits_a_piece_to_another_setting(make):
    make("flood", SHOCK.format("mine", "mine") + BANK.format("bank"))
    use = '{ piece = "flood.toml", rename = { mine = "ice_field", bank = "vault" } }'
    cfg = load_scenario(make.world(f"[{use}]", extends="station"))
    assert [str(s.site) for s in cfg.shocks] == ["ice_field"]
    assert cfg.shocks[0].name == "mine"  # words for people stay as written
    assert list(cfg.institutions) == ["vault"]


@pytest.mark.parametrize(
    ("piece", "uses", "message"),
    [
        (BANK.format("bank"), '["p.toml"]', "already is one"),
        ("[goods.food]\nbase_price = 9\n", '["p.toml"]', "only part of one"),
        (
            "[goods.food]\nbase_price = 9\nprice_floor = 0.5\nprice_ceiling = 2.0\n",
            '["p.toml"]',
            "adds goods.food",
        ),
        (SHOCK.format("Flood", "mine"), '["p.toml", "p.toml"]', "use each piece once"),
        ('[[credits]]\nname = "x"\nby = "y"\nlicence = "MIT"\n', '["p.toml"]', "the engine writes"),
        ("shocks = 3\n", '["p.toml"]', "shocks: expected a list"),
        ("", '[""]', "a folder, not a file"),
        ("[town]\nmarket_tax = 0.1\n", '["p.toml", "q.toml"]', "both set town.market_tax"),
        (BANK.format("b"), '["p.toml", "p.toml"]', "already is one"),
        ('[scenario]\nname = "x"\n', '["p.toml"]', "whole world"),
        (BANK.format("b"), '[{ piece = "p.toml", rename = { mien = "x" } }]', "never mentions"),
        (
            BANK.format("a") + BANK.format("b"),
            '[{ piece = "p.toml", rename = { a = "b" } }]',
            "the name 'b'",
        ),
        ("[twon]\nx = 1\n", '["p.toml"]', "unknown keys"),
        ("", '["missing.toml"]', "file not found"),
        ("", '"p.toml"', "expected a list"),
        ("", "[3]", "expected a table"),
        ('[credit]\nname = "x"\n', '["p.toml"]', "missing ['by', 'licence']"),
        ('[credit]\nname = "x"\nby = 3\nlicence = "MIT"\n', '["p.toml"]', "one line of text"),
        ('[credit]\nname = "x"\nby = "a\\nb"\nlicence = "MIT"\n', '["p.toml"]', "one line of text"),
        (
            '[credit]\nname = "x"\nby = "a"\nlicence = "MIT"\nurl = "javascript:x"\n',
            '["p.toml"]',
            "must start with https://",
        ),
    ],
)
def test_mistakes_are_named(make, piece, uses, message):
    make("p", piece)
    make("q", "[town]\nmarket_tax = 0.2\n")
    with pytest.raises(ConfigError) as exc:
        load_scenario(make.world(uses, extends="chartered_town"))
    assert message in str(exc.value)


def test_credit_travels_with_the_world_into_saves_and_never_changes_it(make, tmp_path):
    make("bank", CREDIT.format("Bank") + BANK.format("bank"))
    path = make.world('["bank.toml"]', '[credit]\nby = "Me"\nlicence = "MIT"\n')
    sim = Simulation.from_scenario(path)
    sim.step(5)
    assert [c["by"] for c in sim.credits()][1:] == ["Bank author", "Me"]
    assert sim.credits()[0]["name"] == "Questless"
    assert sim.credits()[-1]["name"] == "Mine"  # the scenario's own name, unless it says otherwise
    assert Simulation.load(sim.save(tmp_path / "s.json")).credits() == sim.credits()
    data = to_dict(sim.world.config)
    data.pop("credits")
    plain = Simulation.from_scenario(parse_scenario(data))
    plain.step(5)
    assert plain.world.state_hash() == sim.world.state_hash()


def test_a_world_built_on_another_keeps_its_authors_credit_once(make):
    make("flood", CREDIT.format("Flood") + SHOCK.format("Flood", "mine"))
    make.world('["flood.toml"]', CREDIT.format("First")).rename(make("first", "").resolve())
    second = make("second", '[scenario]\nextends = "first.toml"\n' + CREDIT.format("Second"))
    assert [c.name for c in load_scenario(second).credits] == ["Flood", "First", "Second"]


def test_a_policy_may_name_its_author(make):
    path = make.world("[]", CREDIT.format("Low tax") + "[town]\nmarket_tax = 0.01\n")
    text = path.read_text().replace('name = "Mine"\n', "")
    path.write_text(text)
    assert policy.load(path)[1].town.market_tax == 0.01


def test_check_tries_a_piece_in_the_world_it_names(make, capsys):
    host = (SCENARIOS / "baseline.toml").as_posix()
    fits = CREDIT.format("Bank") + f'fits = "{host}"\n'
    path = make("bank", fits + BANK.format("bank"))
    assert main(["check", str(path), "--seeds", "1", "--days", "20"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("Bank: Works") and "Tried in Baseline for 20 days on 1 seed." in out
    assert "without this piece" in out


def test_check_asks_where_a_piece_fits(make, capsys):
    assert main(["check", str(make("bank", BANK.format("bank")))]) == 2
    assert "which world to try it" in capsys.readouterr().err


def test_check_notices_a_crisis_that_starts_after_the_run_ends(make):
    fits = CREDIT.format("Flood") + f'fits = "{(SCENARIOS / "baseline.toml").as_posix()}"\n'
    report = check(make("flood", fits + SHOCK.format("Flood", "mine")), seeds=1, days=4)
    assert "Flood starts on day 5, but the run ends on day 4, so it never happens" in report.look


def test_check_does_not_vouch_for_a_pressure_nobody_started(make):
    host = (SCENARIOS / "storytellers_town.toml").as_posix()
    fog = 'name = "Fog"\neffect = "transport_capacity"\nfactor = 0.5\ndays = [2, 9]\n'
    text = CREDIT.format("Fog") + f'fits = "{host}"\n[story.pressures.fog]\n{fog}'
    report = check(make("fog", text), seeds=1, days=3)
    assert "not tried, because only a storyteller starts them: Fog" in report.look


def test_names_in_any_script_load_but_cannot_fake_lines(make):
    name = "冬の\u3000町 👩\u200d🌾"
    credit = f'[credit]\nby = "{name}"\nlicence = "MIT"\n'
    path = make.world("[]", credit)
    path.write_text(path.read_text("utf-8").replace('"Mine"', f'"{name}"'), encoding="utf-8")
    assert load_scenario(path).credits[0].by == load_scenario(path).name == name
    path.write_text(path.read_text("utf-8").replace(credit, "").replace(name, "a\\n::error::b"))
    assert "\n::error::" not in check(path, seeds=1, days=2).render()


def test_check_refuses_a_piece_that_adds_nothing(make, capsys):
    fits = CREDIT.format("Air") + f'fits = "{(SCENARIOS / "baseline.toml").as_posix()}"\n'
    assert main(["check", str(make("air", fits))]) == 2
    assert "adds nothing" in capsys.readouterr().err


def test_check_uses_the_pieces_own_name_when_the_world_already_credits_it(make):
    bank = CREDIT.format("Bank") + 'fits = "world.toml"\n'
    make("other", CREDIT.format("Bank") + BANK.format("other"))
    make.world('["other.toml"]', '[credit]\nby = "Me"\nlicence = "MIT"\n')
    report = check(make("bank", bank + BANK.format("bank")), seeds=1, days=3)
    assert report.name == "Bank"


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("[scenario]\nextends = 3\n", "expected the path of a file"),
        ("[credit]\n", "isn't a whole world"),
        ("x = " + "[" * 5000 + "]" * 5000, "could not read"),
    ],
)
def test_unreadable_worlds_exit_with_a_message(make, capsys, text, message):
    assert main(["credits", str(make("bad", text))]) == 2
    assert message in capsys.readouterr().err


def test_check_points_out_a_world_that_quietly_fails(make):
    path = make.world("[]", "[professions.farmer]\noutput = { food = 0.5 }\n")
    report = check(path, seeds=2, days=100)
    assert report.ok
    assert any("went without food" in line for line in report.look)
    assert any("food ends stuck at its highest" in line for line in report.look)


def test_check_reports_a_broken_guarantee(monkeypatch):
    def broken(self, days=1):
        raise ConservationError("coin appeared")

    monkeypatch.setattr(World, "step", broken)
    report = check(SCENARIOS / "baseline.toml", seeds=1, days=5)
    assert not report.ok and "coin appeared" in report.render()


def test_credits_command_lists_the_engine_first(make, capsys):
    make("bank", CREDIT.format("Bank") + BANK.format("bank"))
    assert main(["credits", str(make.world('["bank.toml"]'))]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0].startswith("Questless by") and lines[1] == "Bank by Bank author (MIT)"


def test_json_saves_stay_plain(make, tmp_path):
    sim = Simulation.from_scenario(SCENARIOS / "baseline.toml")
    assert "credits" not in json.loads(sim.save(tmp_path / "s.json").read_text())["scenario"]


def test_check_quests_ignores_future_shocks_in_look(make):
    fits = CREDIT.format("Flood") + f'fits = "{(SCENARIOS / "baseline.toml").as_posix()}"\n'
    report = check(make("flood", fits + SHOCK.format("Flood", "mine")), seeds=1, days=4)
    assert not any("something goes wrong" in line for line in report.look)


def test_check_quests_tidies_equal_zero_counts(make):
    report = check(SCENARIOS / "baseline.toml", seeds=2, days=1)
    rendered = report.render()
    assert "0 to 0 quests a run" not in rendered
    assert "0 quests a run" in rendered

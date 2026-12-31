# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""Questless interactive demo.

    uv run questless demo        (or: uv run streamlit run app/streamlit_app.py)

A thin view over ``questless.Simulation``: every button calls the public API, so the dashboard
can only show what the engine computed. The simulation lives in ``st.session_state``.
"""

from __future__ import annotations

import html
import re
from pathlib import Path

import charts
import pandas as pd
import streamlit as st

from questless import Simulation
from questless.audit import NotReplayable
from questless.contracts.cases import LEADS
from questless.contracts.model import SUPPLIES, ContractKind, Status
from questless.player import ActionError, Quote, quote_buy, quote_caravan
from questless.sim.entities import Site

ROOT = Path(__file__).resolve().parents[1]
SCENARIOS = {
    "Iron Shortage": "iron_shortage.toml",
    "Mine Disaster": "mine_disaster.toml",
    "Drought": "drought.toml",
    "Bandits on the Road": "bandits.toml",
    "Bank Run": "bank_run.toml",
    "Insured Town": "insured_town.toml",
    "Gazette Town": "gazette_town.toml",
    "Pirate Road": "pirate_road.toml",
    "Chartered Town (calm)": "chartered_town.toml",
    "Baseline (no shocks)": "baseline.toml",
    "Sci-fi: Reactor Failure": "reactor_failure.toml",
    "Sci-fi: Meridian Station": "station.toml",
}
FANTASY_SHOCKS = {
    "Mine collapse": dict(effect="site_output", site="mine", factor=0.2, duration=25),
    "Drought": dict(effect="site_output", site="farms", factor=0.4, duration=20),
    "Bandits on the road": dict(effect="transport_capacity", factor=0.3, duration=15),
    "New ore deposit": dict(effect="site_output", site="mine", factor=1.8, duration=30),
}


def shock_menu(config) -> dict[str, dict]:
    """Shocks to offer: the fantasy town's own, or one per site in a world with other places."""
    if {"mine", "farms"} <= set(config.sites):
        return FANTASY_SHOCKS
    sites = [s for s in config.sites if s is not Site.MARKET]
    return {
        **{
            f"{charts.label(s)} failure": dict(
                effect="site_output", site=str(s), factor=0.3, duration=20
            )
            for s in sites
        },
        "Transport trouble": dict(effect="transport_capacity", factor=0.3, duration=15),
    }


KIND_LABEL = {
    ContractKind.PROCUREMENT: ("Procurement", ":material/person:"),
    ContractKind.GUILD_SUPPLY: ("Guild order", ":material/groups:"),
    ContractKind.TOWN_SUPPLY: ("Town order", ":material/shield:"),
    ContractKind.TRANSPORT: ("Transport job", ":material/local_shipping:"),
    ContractKind.GUARD: ("Guard job", ":material/swords:"),
    ContractKind.TRUCE: ("Truce", ":material/handshake:"),
    ContractKind.INVESTIGATE: ("Investigation", ":material/search:"),
}
EVIDENCE_GROUP = {
    "shock": ("root", "Root cause"),
    "pressure": ("root", "Storyteller"),
    "pressure_vote": ("root", "Voted for"),
    "pressure_anyone": ("root", "A player's choice"),
    "pressure_chance": ("root", "Chance"),
    "shock_aftermath": ("cause", "Aftermath"),
    "production_drop": ("cause", "Effect"),
    "equipment_shortage": ("cause", "Effect"),
    "input_shortage": ("cause", "Effect"),
    "hunger": ("cause", "Effect"),
    "price_spike": ("cause", "Market"),
    "stocking_up": ("cause", "Market"),
    "robbed": ("cause", "Raids"),
    "imports_fell": ("cause", "Trade"),
    "transport_backlog": ("cause", "Bottleneck"),
    "unfilled_demand": ("cause", "Shortage"),
    "need_persisted": ("cause", "Need"),
    "guild_emergency": ("decision", "Guild decision"),
    "town_emergency": ("decision", "Town decision"),
    "partial_funding": ("decision", "Funding"),
    "funding_decision": ("decision", "Funding"),
}

st.set_page_config(page_title="Questless", layout="wide", initial_sidebar_state="collapsed")
st.markdown(
    f"<style>{(Path(__file__).parent / 'theme.css').read_text()}</style>", unsafe_allow_html=True
)


# --- state & actions ------------------------------------------------------------------------------


def load(label: str, seed: int) -> None:
    sim = Simulation.from_scenario(ROOT / "scenarios" / SCENARIOS[label], seed=seed)
    first = sim.run_until_contract(max_days=45)  # open on a live quest, not an empty board
    st.session_state.update(sim=sim, selected=first, scenario=label, seed=seed, tested={})


def sim() -> Simulation:
    return st.session_state.sim


def act(fn, *args, success: str | None = None) -> None:
    """Run a player action; report the outcome as a toast. ActionError changes nothing."""
    try:
        result = fn(*args)
        if success:
            st.toast(success.format(result=result), icon=":material/check:")
    except ActionError as exc:
        st.toast(str(exc), icon=":material/block:")


def following_own_contract() -> bool:
    cid = st.session_state.get("selected")
    contracts = sim().world.contracts.contracts
    return bool(cid in contracts and contracts[cid].accepted_by == "player")


def advance(days: int) -> None:
    created = []
    for _ in range(days):  # stop for a new appeal: there may be only days to answer it
        appeals = len(sim().appeals())
        created += sim().step()
        if len(sim().appeals()) > appeals:
            announce_appeal()
            break
    if created:
        if not following_own_contract():  # keep the player's own contract (and its outcome) open
            st.session_state.selected = created[-1]
        st.toast(f"{len(created)} new contract(s) posted", icon=":material/assignment:")


def next_quest() -> None:
    for _ in range(60):
        appeals = len(sim().appeals())
        created = sim().step()
        if created:
            st.session_state.selected = created[0]
        if len(sim().appeals()) > appeals:
            announce_appeal()
            return
        if created:
            return
    st.toast("No new contract in 60 days. The world is calm.", icon=":material/bedtime:")


def announce_appeal() -> None:
    appeal = sim().appeals()[-1]
    name = sim().institutions()[appeal.institution]["name"]
    st.toast(f"{name} is asking for help", icon=":material/emergency:")


def fire_shock(name: str) -> None:
    act(
        lambda: sim().shock(name=name, **shock_menu(sim().config)[name]),
        success=f"{name} from day {sim().day}",
    )


if "sim" not in st.session_state:
    load("Iron Shortage", 42)


# --- helpers -------------------------------------------------------------------------------------


def names() -> dict[str, str]:
    return sim().world.display_names()


def hungry_label() -> str:
    return f"NPCs {names()['hungry']}"


def requester_label(c) -> str:
    world = sim().world
    if c.requester.startswith("guild:"):
        return world.guilds[c.requester.removeprefix("guild:")].name
    if c.requester == "town":
        return world.config.labels.watch
    npc = world.npcs[c.requester]
    return f"{npc.name}, {charts.label(npc.profession).lower()}"


def quest_title(c) -> str:
    good = charts.label(c.good)
    if c.kind is ContractKind.TRANSPORT:
        return f"Haul {good.lower()} to market"
    if c.kind is ContractKind.GUARD:
        return f"Guard {good.lower()} on the road"
    if c.kind is ContractKind.TRUCE:
        return "Broker a truce with the raiders"
    if c.kind is ContractKind.INVESTIGATE:
        return f"Find who stole {good.lower()}"
    return f"{good} for {requester_label(c).split(',')[0]}"


def kind_label(c) -> tuple[str, str]:
    return KIND_LABEL[c.kind]


def _suppressed_label(k: str, count: int) -> str:
    if k == "covered_by_pool":
        if count != 1:
            suffix = "needs already covered by a guild or town order"
        else:
            suffix = "need already covered by a guild or town order"
        return f"{count} {suffix}"
    return f"{k.replace('_', ' ')} {count}"


def profit_tag(quote: Quote | None) -> str:
    """Estimated profit for a card's meta line, e.g. "≈ +120 profit (market)"."""
    if quote is None:
        return (
            '<span class="ql-loss" title="Neither the market nor a caravan can supply it">'
            "can't source</span>"
        )
    css = "ql-profit" if quote.profit >= 0 else "ql-loss"
    tip = f"Reward minus about {quote.cost} coin to source it ({quote.source}), at today's prices"
    return f'<span class="{css}" title="{tip}">≈ {quote.profit:+d} profit ({quote.source})</span>'


# --- header --------------------------------------------------------------------------------------


def put_in(appeal_id: str, box: str, name: str) -> None:
    coin = int(st.session_state[box])  # read now: the amount may have changed since the last run
    plain = name.replace("{", "{{").replace("}", "}}")  # act() formats this text
    act(sim().rescue, appeal_id, coin, success=f"You put {coin} coin into {plain}")


def appeal_card(appeal) -> None:
    """An institution asking for help: not a paid job, so the risk is on the card."""
    s = sim()
    law = s.config.law
    name = s.institutions()[appeal.institution]["name"]
    with st.container(key=f"quest-{appeal.id}"):
        st.markdown(
            f'<div class="ql-card-title">Save {html.escape(name)}</div>'
            f'<div class="ql-card-reason">It asks for {appeal.left} coin, enough to mend '
            f"its books and pay ten days of wages. It expects to fail around "
            f"day {appeal.expected_failure} without it. If it recovers you get your coin "
            f"back and {law.rescue_premium:.0%} on top, after {law.rescue_days} days at the "
            "soonest and only from coin it can spare, so you may never see it all. If it "
            "fails, its customers are paid before you.</div>",
            unsafe_allow_html=True,
        )
        with st.expander("Why is it asking?"):
            for line in s.explain_appeal(appeal.id):
                st.text(line)
        most = min(appeal.left, s.player()["coin"])
        if not most:
            st.caption("You have no coin to give.")
            return
        # A changed limit makes a new widget, so an old amount can't be above it.
        box = f"coin-{appeal.id}-{s.day}-{most}"
        st.number_input("Coin to put in", 1, most, most, key=box)
        st.button(
            "Put it in",
            key=f"rescue-{appeal.id}",
            icon=":material/volunteer_activism:",
            on_click=put_in,
            args=(appeal.id, box, name),
        )


def plain(text: str) -> str:
    """Text from a charter, with Markdown switched off."""
    return re.sub(r"([\\`*_{}\[\]()#+!|<>~:$-])", r"\\\1", text)


def rule(question_id: str, pay_box: str, days_box: str) -> None:
    now, days = int(st.session_state[pay_box]), int(st.session_state[days_box])
    act(
        lambda: sim().decide(question_id, "rule", pay_now=now, days=days),
        success="Ruling recorded for today",
    )


def post_panel(inst_id: str, inst: dict) -> None:
    """The player's seat here: take it, decide what is waiting today, or give it up."""
    s = sim()
    if not inst["player_has_post"]:
        elsewhere = any(i["player_has_post"] for i in s.institutions().values())
        law = s.config.law
        allowed = law.players_may_raid or "raids" not in inst["duties"]
        if not elsewhere and law.players_may_work and allowed:
            st.button(
                f"Work here as {plain(inst['title'])}",
                key=f"take-{inst_id}",
                icon=":material/badge:",
                on_click=act,
                args=(s.take_post, inst_id),
                kwargs={"success": "You have the seat. Your deputy covers any day you're away"},
            )
        return
    waiting = sorted(s.agenda(), key=lambda q: q["person"] is not None)  # "anyone else" first
    st.markdown(f"**You work here as {plain(inst['title'])}.**")
    st.caption(
        "You're paid for days when something you decided was carried out. Your deputy does the "
        "rest by the usual rule."
    )
    if hearings := s.world.institutions[inst_id].charter.hearings:
        st.caption(
            f"This court hears {hearings.per_day * inst['seats']} a day, the ones you decide "
            "first. Whatever a borrower hasn't paid when their days run out is written off, so "
            "fewer days are easier on the borrower and harder on the lender."
        )
    for q in waiting[:12]:
        f, qid = q["facts"], q["id"]
        with st.container(border=True):
            if q["kind"] == "case":
                late = f"{f['days_late']} days late" if f["filed"] else "may come here tonight"
                st.text(
                    f"{q['name']} owes {f['owed']} coin, {late}, and holds {f['held']}. You must "
                    f"leave them {f['protects']}."
                )
            elif q["kind"] == "cover":
                st.text(
                    f"{q['name']} ({f['job']}) wants cover: {f['premium']} coin a week, for "
                    f"{f['pays']} a day when out of work. They made nothing on "
                    f"{f['idle_share']:.0%} of recent days."
                )
            elif q["kind"] == "story":
                found = "really is running short" if f["running_short"] else "isn't running short"
                st.text(
                    f"Your reporters found that {f['good']} {found}: {f['made_a_day']:g} a day "
                    f"made over the last {f['over_days']} days, against "
                    f"{f['usual_a_day']:g} before the talk began. The talk "
                    f"dies down in {f['ends_in_days']} days."
                )
            elif q["kind"] == "raid":
                st.text(
                    f"{qid.partition(':')[2].replace('_', ' ').capitalize()}: {f['waiting_now']} "
                    f"waiting to come down the road, worth {f['price']} coin each. Your crew can "
                    f"stop {f['crew_can_stop']} units a day in all, and the guards can save "
                    f"{f['guards_can_save']}."
                )
            elif not q["person"]:
                st.text("Anyone who asks for a loan today and you haven't decided on")
            elif q["kind"] == "loan":
                st.text(
                    f"{q['name']} ({f['job']}) asks to borrow {f['asks_for']} coin. They hold "
                    f"{f['holds']} and earn about {f['earns_a_day']:g} a day."
                )
            else:
                st.text(
                    f"{q['name']} ({f['job']}, skill {f['skill']:g}) wants a place. They expect to "
                    f"end up {f['expected_gain']} coin better off."
                )
            if q["barred"]:
                st.caption(f"Not yours to decide: {q['barred']}.")
                continue
            if done := q["decided"]:
                terms = f", at most {done['pay_now']} coin now, {done['days']} days for the rest"
                st.caption(
                    f"Decided for today: {charts.label(done['choice'])}"
                    f"{terms if q['kind'] == 'case' else ''}."
                )
            with st.container(horizontal=True, vertical_alignment="bottom"):
                if q["kind"] == "case":
                    usual = q["usual"]
                    pay_box, days_box = f"pay-{qid}-{s.day}", f"days-{qid}-{s.day}"
                    st.number_input(
                        "Pay now, at most",
                        0,
                        usual["pay_now"],
                        usual["pay_now"],
                        key=pay_box,
                        width=150,
                    )
                    st.number_input(
                        "Days for the rest",
                        1,
                        usual["days"],
                        usual["days"],
                        key=days_box,
                        width=150,
                    )
                    st.button(
                        "Rule", key=f"rule-{qid}", on_click=rule, args=(qid, pay_box, days_box)
                    )
                    continue
                for choice in q["choices"]:
                    st.button(
                        charts.label(choice),
                        key=f"{choice}-{qid}",
                        on_click=act,
                        args=(s.decide, qid, choice),
                    )
    if len(waiting) > 12:
        st.caption(f"And {len(waiting) - 12} more, which your deputy will handle.")
    st.button("Leave the job", key=f"leave-{inst_id}", on_click=act, args=(s.leave_post,))


with st.container(horizontal=True, vertical_alignment="bottom", gap="small"):
    st.markdown(
        '<div class="ql-brand"><h1>Questless</h1><span>Emergent quests</span></div>',
        unsafe_allow_html=True,
    )
    label = st.selectbox(
        "Scenario",
        list(SCENARIOS),
        index=list(SCENARIOS).index(st.session_state.scenario),
        width=180,
    )
    seed = st.number_input("Seed", value=st.session_state.seed, step=1, min_value=0, width=100)
    st.button("Load", icon=":material/restart_alt:", on_click=load, args=(label, int(seed)))
    st.space("small")
    st.metric("Day", sim().day, width=80)
    st.button("+1", on_click=advance, args=(1,), help="Advance 1 day")
    st.button("+7", on_click=advance, args=(7,), help="Advance 7 days")
    st.button("+30", on_click=advance, args=(30,), help="Advance 30 days")
    st.button("Next quest", icon=":material/skip_next:", type="primary", on_click=next_quest)
    with st.popover("Shock", icon=":material/bolt:"):
        st.caption(
            "Starts today. Shocks only change rates; every effect flows through the economy."
        )
        for name, spec in shock_menu(sim().config).items():
            detail = f"x{spec['factor']} for {spec['duration']} days"
            st.button(f"{name} ({detail})", on_click=fire_shock, args=(name,), width="stretch")

st.divider()

# --- main row: world | quest board | provenance --------------------------------------------------

world_col, board_col, why_col = st.columns([1.05, 1.0, 1.25], gap="medium")
s = sim()
series = s.timeseries()
last = s.world.stats[-1] if s.world.stats else None

with world_col:
    st.markdown('<p class="ql-h">Living world</p>', unsafe_allow_html=True)
    st.plotly_chart(charts.settlement_map(s), config={"displayModeBar": False})
    with st.container(horizontal=True):
        st.metric(hungry_label(), last.hungry_npcs if last else 0)
        st.metric("Idle for inputs", last.idle_npcs if last else 0)
        st.metric("Live contracts", len(s.world.contracts.live()))
        st.metric("Your coin", s.player()["coin"])
    prices = " ".join(
        f'<span>{charts.label(g)} <b class="ql-num">{p:.1f}</b></span>'
        for g, p in s.prices().items()
    )
    st.markdown(f'<div class="ql-card-meta">Prices today: {prices}</div>', unsafe_allow_html=True)

with board_col:
    st.markdown('<p class="ql-h">Quest board</p>', unsafe_allow_html=True)
    view = st.segmented_control(
        "Show", ["Open", "Yours", "History"], default="Open", label_visibility="collapsed"
    )
    contracts = s.contracts()
    if view == "Open":
        shown = [c for c in contracts if c.status is Status.OPEN]
    elif view == "Yours":
        shown = [c for c in contracts if c.accepted_by == "player"]
    else:
        shown = [c for c in contracts if not c.live]
    shown.sort(key=lambda c: (-c.created_tick, c.id))
    if not shown and not (view == "Open" and s.appeals("open")):
        msg = {
            "Open": "No open contracts. Advance time or shock the economy to see quests emerge.",
            "Yours": "You have not taken a contract yet. Open one and accept it.",
            "History": "Nothing has closed yet.",
        }[view or "Open"]
        st.markdown(f'<div class="ql-empty">{msg}</div>', unsafe_allow_html=True)
    if view == "Open":
        for appeal in s.appeals("open"):
            appeal_card(appeal)
    with st.container(height=640, border=False):
        for c in shown[:30]:
            selected = c.id == st.session_state.selected
            with st.container(key=f"{'questsel' if selected else 'quest'}-{c.id}"):
                kind, icon = kind_label(c)
                quote = s.quote(c.id) if c.live else None
                st.markdown(
                    f'<div class="ql-card-title">{html.escape(quest_title(c))}</div>'
                    f'<div class="ql-card-reason">{html.escape(c.reason)}</div>'
                    f'<div class="ql-card-meta"><span class="ql-reward">{c.reward} coin</span>'
                    f"<span><b>{c.qty}</b> {charts.label(c.good).lower()}</span>"
                    f"<span>{kind}</span>"
                    + (profit_tag(quote) if c.live else "")
                    + (
                        f"<span>{c.deadline_tick - s.day} days left</span>"
                        if c.live
                        else f"<span>{c.status.value}</span>"
                    )
                    + "</div>",
                    unsafe_allow_html=True,
                )
                with st.container(horizontal=True, gap="small"):
                    st.button(
                        "Why?",
                        key=f"why-{c.id}",
                        icon=":material/account_tree:",
                        on_click=lambda cid=c.id: st.session_state.update(selected=cid),
                    )
                    if c.status is Status.OPEN:
                        st.button(
                            "Accept",
                            key=f"acc-{c.id}",
                            icon=":material/handshake:",
                            on_click=act,
                            args=(s.accept, c.id),
                            kwargs={"success": "Accepted {result}"},
                        )
    suppressed = s.summary()["suppressed"]
    if suppressed:
        parts = ", ".join(_suppressed_label(k, v) for k, v in sorted(suppressed.items()))
        st.caption(f"Needs not turned into contracts so far: {parts}.")

with why_col:
    st.markdown('<p class="ql-h">Why does this quest exist?</p>', unsafe_allow_html=True)
    cid = st.session_state.selected
    if not cid or cid not in s.world.contracts.contracts:
        st.markdown(
            '<div class="ql-empty">Select a contract and press <b>Why?</b> to trace it back to '
            "its root cause.</div>",
            unsafe_allow_html=True,
        )
    else:
        c = s.contract(cid)
        kind, icon = kind_label(c)
        st.markdown(
            f"**{icon} {html.escape(quest_title(c))}** &nbsp; `{c.id}` &nbsp; {c.status.value}"
        )
        st.markdown(
            f'<p class="ql-summary">{html.escape(s.summarise(c.id))}</p>', unsafe_allow_html=True
        )
        chain = c.provenance.chain
        steps = [i for i, e in enumerate(chain) if e.measure]  # the ones a chart can show
        picked = st.session_state.get(f"step-{c.id}")
        if picked not in steps:
            picked = charts.default_step(chain, steps)
        lines = c.provenance.render(names())
        items = []
        for i, (ev, line) in enumerate(zip(chain, lines, strict=True)):
            group, tag = EVIDENCE_GROUP.get(ev.kind, ("cause", "Fact"))
            day, _, text = line.partition(": ")
            items.append(
                f'<li class="{group}{" picked" if i == picked else ""}">'
                f'<span class="ql-kind">{tag}</span>'
                f'<span class="ql-day">{html.escape(day)}</span>'
                f'<span class="ql-text">{html.escape(text)}</span></li>'
            )
        st.markdown(f'<ol class="ql-chain">{"".join(items)}</ol>', unsafe_allow_html=True)
        measured = len(steps)
        problems = s.verify(c.id)
        if problems:
            st.error("Provenance check failed: " + "; ".join(problems))
        else:
            st.markdown(
                f'<div class="ql-verified"><b>Verified record.</b> All {measured} measured facts '
                "re-check against the simulation record, and a replay of this run posts exactly "
                "this quest with exactly this chain.</div>",
                unsafe_allow_html=True,
            )
        # A quest's verdicts don't change as days pass, so they are kept once tested.
        tested = st.session_state.setdefault("tested", {})
        testable = c.id not in tested and any(x["started"] <= c.created_tick for x in s.shocks())
        if testable and st.button(
            "Test which shocks it needed",
            key=f"causes-{c.id}",
            icon=":material/science:",
            help="Replays the run without each shock and checks whether anyone still posts a "
            "quest for this good. Takes a few seconds.",
        ):
            with st.spinner("Replaying the run without each shock..."):
                try:
                    tested[c.id] = s.tested_causes(c.id)
                except NotReplayable as exc:
                    st.error(str(exc))
                else:
                    st.rerun()  # so the button goes away
        if causes := tested.get(c.id):
            if causes[0].reason and len({t.reason for t in causes}) == 1:
                st.markdown(f"Can't tell which shocks this quest needed. {causes[0].reason}")
            else:
                st.markdown("\n".join(f"- {t.render()}" for t in causes))
        if steps:
            tags = {i: EVIDENCE_GROUP.get(chain[i].kind, ("", "Fact"))[1] for i in steps}
            chips = {  # add the day only where two facts share a tag
                i: tag if list(tags.values()).count(tag) == 1 else f"{tag} · day {chain[i].tick}"
                for i, tag in tags.items()
            }
            st.pills(
                "Chart a measured fact",
                steps,
                default=picked,
                key=f"step-{c.id}",
                format_func=lambda i: chips[i],
            )
            st.plotly_chart(charts.evidence_chart(s, c, picked), config={"displayModeBar": False})

        lineage = s.lineage(c.id)
        if lineage["ancestors"] or lineage["children"]:
            with st.container(horizontal=True, gap="small", vertical_alignment="center"):
                st.caption("Quest lineage")
                for other in reversed(lineage["ancestors"]):
                    st.button(
                        f"follows {other}",
                        key=f"anc-{c.id}-{other}",
                        on_click=lambda o=other: st.session_state.update(selected=o),
                    )
                for other in lineage["children"]:
                    st.button(
                        f"led to {other}",
                        key=f"chi-{c.id}-{other}",
                        on_click=lambda o=other: st.session_state.update(selected=o),
                    )

        # Player panel
        player = s.player()
        good = str(c.good)
        held = player["goods"].get(good, 0)
        if c.status is Status.OPEN:
            st.button(
                "Accept this contract",
                type="primary",
                icon=":material/handshake:",
                on_click=act,
                args=(s.accept, c.id),
                kwargs={"success": "Accepted {result}"},
            )
        elif c.status is Status.ACCEPTED:
            if c.kind is ContractKind.GUARD:
                leading = c.progress.get("hands", 0)
                st.markdown(
                    f"**{c.progress.get('kept', 0)}/{c.qty}** {charts.label(good).lower()} kept "
                    f"safe, with {leading} armed hands. Deadline: day {c.deadline_tick}."
                )
                hands = st.number_input(
                    "Armed hands to lead (each needs a weapon, and food every day)",
                    0,
                    s.config.quests.guard.hands,
                    leading,
                    key=f"hands-{c.id}",
                )
                st.button(
                    "Send them out",
                    disabled=hands == leading,
                    icon=":material/swords:",
                    on_click=act,
                    args=(s.guard, c.id, int(hands)),
                    kwargs={"success": "{result} can set out today."},
                )
            elif c.kind is ContractKind.TRUCE and "agreed" in c.progress:
                st.markdown(
                    f"They agreed on **{c.progress['agreed']}** coin a day. The truce has held for "
                    f"{c.progress['held']} days and can last until day {c.progress['until']}. "
                    "You are paid when it ends."
                )
            elif c.kind is ContractKind.TRUCE:
                for o in c.progress["offers"]:
                    st.text(
                        f"Day {o['day']}, {o['toll']} coin a day: the crew said "
                        f"{'yes' if o['crew'] else 'too little'}, the owners said "
                        f"{'yes' if o['owners'] else 'too much'}."
                    )
                toll = st.number_input("Toll, in coin a day", 1, value=50, key=f"toll-{c.id}")
                st.button(
                    "Propose it to both sides",
                    icon=":material/handshake:",
                    on_click=act,
                    args=(s.propose_toll, c.id, int(toll)),
                    kwargs={"success": "You have heard both answers."},
                )
            elif c.kind is ContractKind.INVESTIGATE:
                left = s.suspects(c.id)
                st.markdown(
                    f"**{len(left)}** suspects left. Naming the right one pays "
                    f"{s.quote(c.id).profit} coin today; each lead takes a share off. "
                    f"Deadline: day {c.deadline_tick}."
                )
                st.dataframe(pd.DataFrame(left).drop(columns="id"), hide_index=True)
                unknown = [k for k in LEADS if k not in c.progress["leads"]]
                lead = st.selectbox(
                    "A lead to follow", unknown, None, LEADS.get, key=f"lead-{c.id}"
                )
                st.button(
                    "Look into it",
                    disabled=lead is None,
                    icon=":material/search:",
                    on_click=act,
                    args=(s.look_into, c.id, lead),
                    kwargs={"success": "You found out: {result}"},
                )
                who = {x["id"]: x["full_name"] for x in left}
                named = st.selectbox("Who did it?", who, None, who.get, key=f"accuse-{c.id}")
                st.button(
                    "Accuse them",
                    disabled=named is None,
                    icon=":material/gavel:",
                    on_click=act,
                    args=(s.accuse, c.id, named),
                    kwargs={"success": "Was it them? {result}"},
                )
            else:
                st.markdown(
                    f"You hold **{held}/{c.qty}** {charts.label(good).lower()}. "
                    f"Deadline: day {c.deadline_tick}."
                )
            if c.kind in SUPPLIES:
                missing = max(c.qty - held, 0)
                market_cost = quote_buy(s.world, c.good, missing)
                caravan_cost = quote_caravan(s.world, c.good, missing)
                with st.container(horizontal=True, gap="small"):
                    st.button(
                        f"Buy {missing} at market ({market_cost} coin)"
                        if market_cost is not None
                        else f"Not enough {charts.label(good).lower()} for sale",
                        disabled=not missing or market_cost is None,
                        icon=":material/shopping_cart:",
                        on_click=act,
                        args=(s.buy, good, max(missing, 1)),
                        kwargs={"success": "Bought {result} at market. Prices will feel it."},
                    )
                    st.button(
                        f"Caravan {missing} ({caravan_cost} coin, "
                        f"{s.config.contracts.caravan_days} days)"
                        if caravan_cost is not None
                        else "No caravan carries enough",
                        disabled=not missing or caravan_cost is None,
                        icon=":material/local_shipping:",
                        on_click=act,
                        args=(s.caravan, good, max(missing, 1)),
                        kwargs={"success": "Caravan arrives on day {result}"},
                    )
            with st.container(horizontal=True, gap="small"):
                st.button(
                    "Deliver",
                    disabled=c.kind in (ContractKind.INVESTIGATE, ContractKind.TRUCE),
                    type="primary",
                    icon=":material/inventory_2:",
                    on_click=act,
                    args=(s.deliver, c.id),
                    kwargs={"success": "Delivered {result}. Reward paid."},
                )
                st.button(
                    "Abandon",
                    icon=":material/undo:",
                    on_click=act,
                    args=(s.abandon, c.id),
                    kwargs={"success": "Abandoned {result}. Reputation fell."},
                )
            if player["caravans"]:
                arriving = ", ".join(
                    f"{x['qty']} {x['good']} on day {x['arrives']}" for x in player["caravans"]
                )
                st.caption(f"Caravans on the road: {arriving}.")
        elif c.status is Status.FULFILLED:
            before, after = c.outcome.get("before"), c.outcome.get("after")
            if after:
                st.markdown("**What changed for the people you helped (7 days before vs after)**")
                with st.container(horizontal=True):
                    st.metric(
                        "Units produced", after["produced"], after["produced"] - before["produced"]
                    )
                    st.metric(
                        "Idle days",
                        after["idle_days"],
                        after["idle_days"] - before["idle_days"],
                        delta_color="inverse",
                    )
                    st.metric(
                        f"Days short of {good.replace('_', ' ')}",
                        after["days_short"],
                        after["days_short"] - before["days_short"],
                        delta_color="inverse",
                    )
            else:
                st.caption("Delivered. The effect on the beneficiaries is measured 7 days later.")

st.divider()

# --- tabs ----------------------------------------------------------------------------------------

shocks = s.world.modifiers.shocks
econ, npcs_tab, guilds_tab, inst_tab, log_tab, about_tab = st.tabs(
    ["Economy", "NPCs", "Guilds", "Institutions", "Event log", "How it works"]
)

with econ:
    # Index view needs the reference window (days 10-14) to have passed; until then show units.
    indexed = st.toggle(
        "Show as % of normal",
        key="indexed",
        help="Each good relative to its average over days 10-14, after warm-up and before shocks.",
    ) and any(v is not None for values in series["price_index"].values() for v in values)
    a, b = st.columns(2)
    with a:
        st.plotly_chart(
            charts.goods_lines(
                series,
                "produced_index" if indexed else "produced",
                "Production (% of normal)" if indexed else "Production per day",
                shocks,
                index=indexed,
            ),
            config={"displayModeBar": False},
        )
        st.plotly_chart(
            charts.goods_lines(
                series,
                "unfilled_pct",
                "Unmet demand (% of buyers who could pay)",
                shocks,
                percent=True,
            ),
            config={"displayModeBar": False},
        )
    with b:
        st.plotly_chart(
            charts.goods_lines(
                series,
                "price_index" if indexed else "price",
                "Prices (% of normal)" if indexed else "Prices (coin)",
                shocks,
                index=indexed,
            ),
            config={"displayModeBar": False},
        )
        st.plotly_chart(
            charts.single_line(
                series["day"], series["hungry"], hungry_label(), charts.CRITICAL, shocks
            ),
            config={"displayModeBar": False},
        )

with npcs_tab:
    rows = []
    for n in s.world.npcs_in_order():
        info = s.npc(n.id)
        rows.append(
            {
                "Name": info["name"],
                "Profession": charts.label(info["profession"]).lower(),
                "Guild": info["guild"] or "",
                "State": (info["state"] or "").replace("_", " "),
                "Coin": info["coin"],
                **{charts.label(g): (info["goods"] or {}).get(str(g)) for g in s.world.goods},
                "Equipment": info["equipment_condition"],
                f"Days {names()['hungry']}": info["hunger"],
            }
        )
    st.dataframe(pd.DataFrame(rows), hide_index=True, height=420)

with guilds_tab:
    open_guilds = [gid for gid, g in sorted(s.world.guilds.items()) if g.is_open]
    cols = st.columns(len(open_guilds) or 1)
    for col, gid in zip(cols, open_guilds, strict=False):
        g = s.guild(gid)
        with col:
            st.metric(
                g["name"],
                f"{g['treasury']} coin",
                help=f"Reserve kept for emergencies: {g['reserve']}",
            )
            st.caption(
                f"{g['members']} members. Your reputation: {g['reputation'].get('player', 0)}"
            )
    guild_names = {gid: s.world.guilds[gid].name for gid in s.world.guilds}
    if guild_names:
        st.plotly_chart(
            charts.treasury_chart(series, guild_names, shocks), config={"displayModeBar": False}
        )

with inst_tab:
    institutions = s.institutions()
    if not institutions:
        st.caption(
            "This world has no banks, courts, universities, insurers, newspapers or pirate crews. "
            "Load Bank Run, Insured Town, Gazette Town, Pirate Road or Chartered Town to see some."
        )
    for inst_id, inst in institutions.items():
        st.subheader(inst["name"])
        with st.container(horizontal=True):
            st.metric("Standing", charts.label(inst["standing"]))
            st.metric("Cash", inst["cash"])
            st.metric("Owed to customers", inst["owed_to_customers"])
            if "cover" in inst["duties"]:
                st.metric("People covered", inst["members"])
            elif "news" in inst["duties"]:
                st.metric("Readers", inst["readers"])
            elif "raids" in inst["duties"]:
                books = inst["books"] or {"loot": 0}
                st.metric("Carried off today", books["loot"])
            else:
                st.metric("Lent out", inst["lent_out"])
        history = [
            (d.tick, d.institutions[inst_id].cash, d.institutions[inst_id].owed)
            for d in s.world.stats
            if inst_id in d.institutions
        ]
        if len(history) > 1:
            st.plotly_chart(
                charts.institution_chart(history, shocks),
                config={"displayModeBar": False},
                key=f"chart-{inst_id}",
            )
        for line in s.why_failed(inst_id):
            st.text(line)
        if inst["standing"] == "open":
            post_panel(inst_id, inst)
        if s.helped(inst_id) and st.button(
            "What would have happened without you?",
            key=f"without-{inst_id}",
            icon=":material/history:",
        ):
            st.text(s.without_help(inst_id).render(inst["name"]))
        with st.expander("News"):
            for line in reversed(s.institution_news(inst_id)[-60:]):
                st.text(line)

with log_tab:
    events = []
    for sh in s.shocks():  # only those announced so far, and no end date before it has passed
        events.append((sh["started"], "Shock", f"{sh['name']} began"))
        if sh["ended"] is not None:
            events.append((sh["ended"], "Shock", f"{sh['name']} ended"))
    for c in s.contracts():
        events.append(
            (c.created_tick, "Contract posted", f"{c.id} {quest_title(c)} ({c.reward} coin)")
        )
        if c.closed_tick is not None:
            events.append((c.closed_tick, f"Contract {c.status.value}", f"{c.id} {quest_title(c)}"))
    for a_ in s.world.actions:
        args = ", ".join(f"{k}={v}" for k, v in a_["args"].items())
        events.append((a_["tick"], "You", f"{a_['action']} {args}"))
    events.sort(key=lambda e: -e[0])
    st.dataframe(
        pd.DataFrame(events, columns=["Day", "Event", "Detail"]), hide_index=True, height=420
    )

with about_tab:
    st.markdown(
        """
100 rule-based NPCs gather, craft, haul and trade. When the economy leaves needs unmet,
guilds and townsfolk post funded contracts. Every quest below was caused by the simulation,
and can show you why.

**The loop.** NPC activity sets economic conditions. Unmet needs become contracts. Player actions
change the world, which creates new activity.

- **NPCs** follow simple rules: eat, keep their tools working, produce, trade. No LLM is involved.
- **A need** becomes a contract only when it is persistent *scarcity* (the NPC could pay, but
  nobody could sell), never mere poverty.
- **Every contract is funded.** The reward is escrowed by the NPC, its guild or the town before
  the contract is posted. A guild that cannot afford it posts less, or nothing.
- **Every contract shows its reasons.** The chain on the right is assembled from recorded
  statistics, and each measured number is checked again.
- **Causes can be tested.** The run is replayed without each shock to see whether anyone still
  posts a quest for the same good.
- **Everything is reproducible.** Same scenario, same seed and same actions give the same world.

Source, tests and docs: see the repository README.
        """
    )

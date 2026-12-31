# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Adrian Diez Cuadrado
"""Plotly figures for the dashboard.

Palette (validated with the dataviz skill's checker against the #1a1a19 surface):
- goods, fixed by entity: food blue, iron ore orange, tools aqua, weapons yellow
- guilds and map states use the first three slots (all-pairs safe); "hungry" is a status colour
  and always comes with its own marker shape and legend label
One y-axis per chart, recessive grid, hover on every mark.
"""

from __future__ import annotations

import math
import random

import plotly.graph_objects as go

from questless.contracts.provenance import _label as subject_label
from questless.sim.entities import Role, Site
from questless.sim.ledger import Asset
from questless.sim.shocks import ROOT_KINDS

SURFACE = "#1a1a19"
INK = "#f0efec"
INK_2 = "#c3c2b7"
MUTED = "#898781"
GRID = "#2c2c2a"
AXIS = "#383835"
WARMUP_SHADE = "rgba(137, 135, 129, 0.08)"  # grey warm-up band for days 0-9
SHOCK_SHADE = "rgba(195, 194, 183, 0.10)"  # neutral shock window band
ACCENT = "#e0a33c"
CRITICAL = "#d03b3b"

GOOD_COLORS = {"food": "#3987e5", "iron_ore": "#d95926", "tools": "#199e70", "weapons": "#c98500"}
# Goods a scenario makes up take these in order. Past the last one, lines share a grey and the
# hover label tells them apart.
MORE_COLORS = ("#3987e5", "#d95926", "#199e70", "#c98500", "#d55181", "#008300", "#9085e9")
# Guilds have their own distinct palette (purple, teal, and gold)
# to avoid clashing with good colors
GUILD_COLORS = {"miners": "#9c6ade", "merchants": "#0bb8b8", "blacksmiths": "#d49b28"}

STATE_STYLE = {
    "working": ("Working", "#3987e5", "circle"),
    "idle_no_input": ("Idle: no inputs", "#d95926", "square"),
    "idle_no_demand": ("Paused: unsold stock", MUTED, "circle-open"),
    "hungry": ("Hungry", CRITICAL, "x"),
}

MARKET_POS = (5.0, 3.7)


def label(name: str) -> str:
    """An id from the scenario as a label: ``iron_ore`` -> "Iron ore"."""
    return name.replace("_", " ").capitalize()


def good_colors(goods) -> dict[str, str]:
    """A fixed colour per good, whatever is on screen: the fantasy goods keep theirs."""
    taken = {GOOD_COLORS[str(g)] for g in goods if str(g) in GOOD_COLORS}
    free = iter([c for c in MORE_COLORS if c not in taken])
    return {str(g): GOOD_COLORS.get(str(g)) or next(free, MUTED) for g in goods}


def site_positions(sites) -> dict[str, tuple[float, float]]:
    """The market at the top, every other site spread along the bottom."""
    away = [str(s) for s in sites if s is not Site.MARKET]
    step = 6.8 / max(len(away) - 1, 1)
    out = {s: (1.6 + i * step if len(away) > 1 else 5.0, 1.2) for i, s in enumerate(away)}
    return {"market": MARKET_POS, **out}


def _layout(
    fig: go.Figure, height: int, title: str | None = None, legend: bool = True
) -> go.Figure:
    fig.update_layout(
        height=height,
        margin=dict(l=8, r=8, t=(58 if legend else 34) if title else 8, b=8),
        paper_bgcolor=SURFACE,
        plot_bgcolor=SURFACE,
        font=dict(family="Geist, system-ui, sans-serif", color=INK_2, size=12),
        title=dict(
            text=title,
            font=dict(size=13, color=INK),
            x=0.01,
            y=0.985,
            yref="container",
            yanchor="top",
        )
        if title
        else None,
        showlegend=legend,
        legend=dict(orientation="h", yanchor="bottom", y=1.02, x=0, font=dict(size=11)),
        hoverlabel=dict(bgcolor="#222220", bordercolor=GRID, font=dict(color=INK)),
    )
    fig.update_xaxes(gridcolor=GRID, linecolor=AXIS, zeroline=False, tickfont=dict(color=MUTED))
    fig.update_yaxes(gridcolor=GRID, linecolor=AXIS, zeroline=False, tickfont=dict(color=MUTED))
    return fig


def _shade_shocks(fig: go.Figure, shocks, day_max: int) -> None:
    # Warm-up band for days 0-9 to contextualize startup transients
    if day_max >= 0:
        fig.add_vrect(
            x0=0,
            x1=min(9, day_max) + 0.5,
            fillcolor=WARMUP_SHADE,
            line_width=0,
            layer="below",
        )
    for s in shocks:
        if s.start > day_max:
            continue
        fig.add_vrect(
            x0=s.start,
            x1=min(s.end, day_max + 1) - 0.5,
            fillcolor=SHOCK_SHADE,
            line_width=1,
            line_color=MUTED,
            line_dash="dot",
            layer="below",
        )
        fig.add_annotation(
            x=s.start,
            y=1.02,
            yref="paper",
            text=s.name,
            showarrow=False,
            xanchor="left",
            yanchor="bottom",
            font=dict(size=10, color=INK_2),
        )


def settlement_map(sim) -> go.Figure:
    """The market, every work site, the roads between them, and every NPC as a dot coloured by its
    state."""
    world = sim.world
    fig = go.Figure()
    positions = site_positions(world.config.sites)
    away = [s for s in positions if s != "market"]
    for site in away:
        (x0, y0), (x1, y1) = positions["market"], positions[site]
        fig.add_trace(
            go.Scatter(
                x=[x0, x1],
                y=[y0, y1],
                mode="lines",
                hoverinfo="skip",
                line=dict(color=AXIS, width=2),
                showlegend=False,
            )
        )

    stockpile = dict.fromkeys(away, 0)
    for n in world.npcs.values():
        if n.site_account != n.account:
            stockpile[str(n.site)] += sum(world.ledger.holdings(n.site_account).values())
    for site, (x, y) in positions.items():
        extra = f"<br>{stockpile[site]} units waiting" if site in stockpile else ""
        fig.add_trace(
            go.Scatter(
                x=[x],
                y=[y],
                mode="markers",
                marker=dict(
                    size=34, symbol="square", color="#222220", line=dict(color=AXIS, width=1)
                ),
                showlegend=False,
                hovertemplate=f"{label(site)}{extra}<extra></extra>",
            )
        )
        # Label clear of the NPC cluster around the site.
        fig.add_annotation(
            x=x,
            y=y + (1.55 if site == "market" else -1.25),
            text=label(site),
            showarrow=False,
            font=dict(color=INK, size=12),
        )

    groups: dict[str, list] = {k: [] for k in STATE_STYLE}
    haulers = {n.id: i for i, n in enumerate(world.npcs_by_role(Role.HAULER))} if away else {}
    guards = {n.id for n in world.npcs_by_role(Role.GUARD)}
    # Where people steal, how each of them is doing is their own business: it would show who did it.
    private = world.config.theft is not None
    for n in world.npcs_in_order():
        rng = random.Random(n.id)  # stable position per NPC
        if n.id in haulers:
            dest = away[-1 - haulers[n.id] % len(away)]
            t = 0.2 + 0.6 * rng.random()
            (x0, y0), (x1, y1) = positions["market"], positions[dest]
            x, y = (
                x0 + t * (x1 - x0) + rng.uniform(-0.15, 0.15),
                y0 + t * (y1 - y0) + rng.uniform(-0.15, 0.15),
            )
        else:
            cx, cy = positions[str(n.site)]
            radius = 0.55 + 0.6 * rng.random() + (0.35 if n.id in guards else 0)
            angle = rng.uniform(0, 2 * math.pi)
            x, y = cx + radius * math.cos(angle) * 1.25, cy + radius * math.sin(angle) * 0.8
        known = str(n.state) in groups and not private
        groups[str(n.state) if known else "working"].append((x, y, n))

    for state, (text, color, symbol) in STATE_STYLE.items():
        if state == "hungry":
            text = world.display_names()["hungry"].capitalize()
        if private:
            if state != "working":
                continue
            text = "People"
        pts = groups[state]
        coin = "" if private else "<br>%{customdata[2]} coin"
        doing = "" if private else f", {text.lower()}"
        fig.add_trace(
            go.Scatter(
                x=[p[0] for p in pts],
                y=[p[1] for p in pts],
                mode="markers",
                name=f"{text} ({len(pts)})",
                marker=dict(size=9, color=color, symbol=symbol, line=dict(color=SURFACE, width=1)),
                customdata=[
                    [
                        p[2].name,
                        label(p[2].profession).lower(),
                        None if private else world.ledger.balance(p[2].id, Asset.COIN),
                    ]
                    for p in pts
                ],
                hovertemplate="%{customdata[0]}<br>%{customdata[1]}"
                + doing
                + coin
                + "<extra></extra>",
            )
        )
    fig.update_xaxes(visible=False, range=[-0.2, 10.2])
    fig.update_yaxes(visible=False, range=[-0.6, 5.6], scaleanchor="x", scaleratio=1)
    return _layout(fig, 340)


def goods_lines(
    series: dict,
    key: str,
    title: str,
    shocks,
    height: int = 260,
    percent: bool = False,
    index: bool = False,
) -> go.Figure:
    """One line per good. ``percent`` pins a 0-100% axis (shares); ``index`` marks 100% = normal
    with a reference line (``*_index`` series)."""
    days = series["day"]
    suffix = "%" if percent or index else ""
    fig = go.Figure()
    colors = good_colors(series[key])
    for good, values in series[key].items():
        fig.add_trace(
            go.Scatter(
                x=days,
                y=values,
                mode="lines",
                name=label(good),
                line=dict(color=colors[good], width=2),
                hovertemplate=label(good) + ": %{y}" + suffix + "<extra></extra>",
            )
        )
    _shade_shocks(fig, shocks, days[-1] if days else 0)
    fig.update_layout(hovermode="x unified")
    fig.update_xaxes(title=dict(text="day", font=dict(size=11, color=MUTED)))
    if percent:  # a share stays within 0-100; the padding keeps lines at the limits visible
        ticks = [0, 25, 50, 75, 100]  # explicit text: Plotly drops ticksuffix with tickvals
        fig.update_yaxes(range=[-3, 103], tickvals=ticks, ticktext=[f"{t}%" for t in ticks])
    if index:
        fig.add_hline(y=100, line=dict(color=MUTED, width=1, dash="dot"))
        fig.update_yaxes(ticksuffix="%", rangemode="tozero")
    return _layout(fig, height, title)


def single_line(days, values, title: str, color: str, shocks, height: int = 220) -> go.Figure:
    fig = go.Figure(
        go.Scatter(
            x=days,
            y=values,
            mode="lines",
            line=dict(color=color, width=2),
            hovertemplate="day %{x}: %{y}<extra></extra>",
        )
    )
    _shade_shocks(fig, shocks, days[-1] if days else 0)
    fig.update_yaxes(rangemode="tozero")
    return _layout(fig, height, title, legend=False)


def evidence_chart(sim, contract, step: int) -> go.Figure:
    """One measured step of the contract's chain, day by day. Values come from
    ``sim.evidence_series``, i.e. the same ``measure()`` that ``verify()`` re-checks, so the line
    passes exactly through the recorded value (the marked point). Baseline and threshold from the
    evidence are drawn as reference lines."""
    ev = contract.provenance.chain[step]
    points = sim.evidence_series(contract.id, step)
    days, values = list(points), list(points.values())
    color = good_colors(sim.world.goods)[str(contract.good)]
    fig = go.Figure(
        go.Scatter(
            x=days,
            y=values,
            mode="lines",
            line=dict(color=color, width=2),
            hovertemplate="day %{x}: %{y}<extra></extra>",
        )
    )
    for value, name, dash in ((ev.baseline, "normal", "dot"), (ev.threshold, "threshold", "dash")):
        if value is not None:
            fig.add_hline(
                y=value,
                line=dict(color=INK_2, width=1, dash=dash),
                annotation_text=f"{name} {value:g}",
                annotation_position="top left",
                annotation_font=dict(size=10, color=INK_2),
            )
    tick = ev.measure[1]
    fig.add_trace(
        go.Scatter(
            x=[tick],
            y=[points[tick]],
            mode="markers",
            marker=dict(color=ACCENT, size=9, line=dict(color=SURFACE, width=2)),
            hovertemplate=f"day {tick}: recorded {ev.value:g}<extra></extra>",
        )
    )
    fig.add_vline(
        x=contract.created_tick,
        line=dict(color=ACCENT, width=1),
        annotation_text=f"{contract.id} posted",
        annotation_position="top right",
        annotation_font=dict(size=10, color=ACCENT),
    )
    _shade_shocks(fig, sim.world.modifiers.shocks, days[-1] if days else 0)
    subject = sim.world.display_names().get(ev.subject) or subject_label(ev.subject)
    title = f"{subject}: {ev.metric.replace('_', ' ')}"
    return _layout(fig, 210, title, legend=False)


def default_step(chain, steps: list[int]) -> int | None:
    """The fact charted until the player picks one: the output drop if there is one (the usual
    story), else the first measured effect after the root cause."""
    for kind in ("production_drop", "transport_backlog", "unfilled_demand"):
        for i in steps:
            if chain[i].kind == kind:
                return i
    effects = [i for i in steps if chain[i].kind not in ROOT_KINDS]
    return (effects or steps or [None])[0]


def treasury_chart(series: dict, names: dict[str, str], shocks) -> go.Figure:
    days = series["day"]
    fig = go.Figure()
    for gid, values in series["treasury"].items():
        fig.add_trace(
            go.Scatter(
                x=days,
                y=values,
                mode="lines",
                name=names[gid],
                line=dict(color=GUILD_COLORS.get(gid, INK_2), width=2),
                hovertemplate=names[gid] + ": %{y} coin<extra></extra>",
            )
        )
    _shade_shocks(fig, shocks, days[-1] if days else 0)
    fig.update_layout(hovermode="x unified", yaxis=dict(rangemode="tozero"))
    return _layout(fig, 260, "Guild treasuries (coin)")


def institution_chart(history: list[tuple[int, int, int]], shocks) -> go.Figure:
    """Cash against what customers are owed. ``history`` is (day, cash, owed)."""
    days, cash, owed = zip(*history, strict=True)
    fig = go.Figure()
    for name, values, color in (("Cash", cash, ACCENT), ("Owed to customers", owed, CRITICAL)):
        fig.add_trace(
            go.Scatter(
                x=days,
                y=values,
                mode="lines",
                name=name,
                line=dict(color=color, width=2),
                hovertemplate=name + ": %{y} coin<extra></extra>",
            )
        )
    _shade_shocks(fig, shocks, days[-1])
    fig.update_layout(hovermode="x unified", yaxis=dict(rangemode="tozero"))
    return _layout(fig, 220, "Cash and what customers are owed (coin)")

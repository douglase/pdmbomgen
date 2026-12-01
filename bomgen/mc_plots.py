# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 E Douglas, University of Arizona and contributors
"""Altair chart functions for the Monte Carlo cost-risk rollup (D16).

Each chart is a pure function ``(mc_stats) -> alt.Chart`` so Jupyter
users can call it and have the chart display inline::

    from bomgen.mc_plots import scurve_chart
    scurve_chart(rollup["mc"])

Altair is imported lazily (optional ``mc`` extra); data is passed as
``alt.Data(values=[...])`` records, never DataFrames, so pandas is not
required. Provenance (seed, n, rho) goes in the chart subtitle.
"""
from __future__ import annotations

# Site palette (matches the BOM page / dashboard chrome).
ACCENT = "#1a4d7c"   # the single series color
INK = "#22201c"      # text
MUTED = "#7a756b"    # secondary text / guide labels
GRID = "#d8d4cc"     # recessive grid and axis lines

_FONT = '-apple-system, "Segoe UI", Helvetica, Arial, sans-serif'


def _alt():
    import altair as alt
    return alt


def _provenance(mc: dict) -> str:
    s = mc.get("settings", {})
    return (f"n = {s.get('n'):,} · seed = {s.get('seed')} · "
            f"ρ = {s.get('rho')} · split-normal")


def _theme(chart, mc: dict, title: str):
    alt = _alt()
    return chart.properties(
        width=460, height=300,
        title=alt.TitleParams(
            text=title, subtitle=_provenance(mc), anchor="start",
            color=INK, subtitleColor=MUTED, fontSize=14, subtitleFontSize=11,
            font=_FONT, subtitleFont=_FONT),
    ).configure_view(stroke=None).configure_axis(
        gridColor=GRID, domainColor=GRID, tickColor=GRID,
        labelColor=MUTED, titleColor=INK, labelFont=_FONT, titleFont=_FONT)


def scurve_chart(mc: dict):
    """S-curve of the total cost: percentile (P1-P99) vs cost.

    Parameters
    ----------
    mc : dict
        The ``rollup["mc"]`` block (``total.scurve``, ``total.p70``,
        ``settings``, ``pointEstimate``).

    Returns
    -------
    altair.Chart
        A layered chart: the 2 px S-curve, a dashed labeled P70 guide
        (NASA budget confidence level), a labeled vertical rule at the
        point estimate (sum of Best), and a nearest-point crosshair with
        a tooltip. Deliberately not ``.interactive()``.
    """
    alt = _alt()
    t = mc["total"]
    rows = [{"cost": r["cost"], "pct": r["p"]} for r in t["scurve"]]
    data = alt.Data(values=rows)
    x = alt.X("cost:Q", title="Total cost",
              axis=alt.Axis(format="$.3~s"))
    y = alt.Y("pct:Q", title="Percentile",
              scale=alt.Scale(domain=[0, 100]))
    line = alt.Chart(data).mark_line(
        color=ACCENT, strokeWidth=2).encode(x=x, y=y)

    hover = alt.selection_point(
        nearest=True, on="pointermove", fields=["pct"], empty=False)
    points = alt.Chart(data).mark_point(
        color=ACCENT, filled=True, size=45).encode(
        x=x, y=y,
        opacity=alt.condition(hover, alt.value(1), alt.value(0)),
        tooltip=[alt.Tooltip("pct:Q", title="Percentile"),
                 alt.Tooltip("cost:Q", title="Cost", format="$,.0f")],
    ).add_params(hover)
    crosshair = alt.Chart(data).mark_rule(color=GRID).encode(
        x=x, opacity=alt.condition(hover, alt.value(1), alt.value(0)))

    p70 = t["p70"]
    p70_data = alt.Data(values=[{"pct": 70, "cost": p70}])
    p70_rule = alt.Chart(p70_data).mark_rule(
        color=MUTED, strokeDash=[6, 4]).encode(y="pct:Q")
    p70_label = alt.Chart(p70_data).mark_text(
        align="left", dx=6, dy=-6, color=INK, font=_FONT, fontSize=11,
        text=f"P70 ${p70:,.0f}").encode(x="cost:Q", y="pct:Q")

    pe = mc["pointEstimate"]
    pe_data = alt.Data(values=[{"cost": pe}])
    pe_rule = alt.Chart(pe_data).mark_rule(color=MUTED).encode(x="cost:Q")
    pe_label = alt.Chart(pe_data).mark_text(
        angle=270, align="left", baseline="line-bottom", dx=4, dy=-4,
        color=MUTED, font=_FONT, fontSize=11,
        text=f"Σ Best ${pe:,.0f}").encode(x="cost:Q")

    chart = alt.layer(crosshair, line, points,
                      p70_rule, p70_label, pe_rule, pe_label)
    return _theme(chart, mc, "Total cost S-curve")


def drivers_chart(mc: dict, top: int = 8):
    """Variance drivers: each spec's share of var(total), descending.

    Parameters
    ----------
    mc : dict
        The ``rollup["mc"]`` block (``specs[*].share``).
    top : int
        Number of specs shown (default 8).

    Returns
    -------
    altair.Chart
        Horizontal bars with 4 px rounded ends, bar-end percentage
        labels, and a tooltip; shares are cov(x_j, total)/var(total)
        and sum to 1 over all specs.
    """
    alt = _alt()
    specs = sorted(mc["specs"], key=lambda s: s["share"], reverse=True)[:top]
    rows = [{"spec": s["spec"], "share": s["share"]} for s in specs]
    data = alt.Data(values=rows)
    y = alt.Y("spec:N", title=None, sort="-x",
              axis=alt.Axis(labelColor=INK, labelLimit=220))
    x = alt.X("share:Q", title="Share of total variance",
              axis=alt.Axis(format=".0%"))
    bars = alt.Chart(data).mark_bar(
        color=ACCENT, cornerRadiusEnd=4, height=16).encode(
        x=x, y=y,
        tooltip=[alt.Tooltip("spec:N", title="Spec"),
                 alt.Tooltip("share:Q", title="Variance share",
                             format=".1%")])
    labels = alt.Chart(data).mark_text(
        align="left", dx=5, color=INK, font=_FONT, fontSize=11).encode(
        x=x, y=y, text=alt.Text("share:Q", format=".1%"))
    return _theme(alt.layer(bars, labels), mc, "Cost-risk drivers")


def timeline_chart(timeline: dict):
    """Cumulative committed cost versus time (D17): the spend S-curve in
    the schedule sense, one step per dated spec.

    Parameters
    ----------
    timeline : dict
        The ``rollup["timeline"]`` block: ``points`` (spec, due, best,
        cumulative Best, in due order) and ``undatedBest``.

    Returns
    -------
    altair.Chart
        A step line of cumulative Best against each spec's due date, a
        point per spec with a tooltip (spec, due date, its Best, the
        running total), and — when some costed specs are undated — a
        dashed guide at dated + undated total so the gap is visible.
        When the points carry a Monte Carlo envelope (D18: ``p16``/
        ``p84`` of the simulated running total), a step-after ±1σ band
        underlies the line and joins the tooltip.
    """
    alt = _alt()
    env = all("p16" in p for p in timeline["points"])
    rows = [{"spec": p["spec"], "due": p["due"], "best": p["best"],
             "cum": p["cum"],
             **({"p16": p["p16"], "p84": p["p84"]} if env else {})}
            for p in timeline["points"]]
    data = alt.Data(values=rows)
    x = alt.X("due:T", title="Due date",
              axis=alt.Axis(format="%b %Y", labelAngle=0))
    y = alt.Y("cum:Q", title="Cumulative cost (Best)",
              axis=alt.Axis(format="$.3~s"))
    layers = []
    if env:
        layers.append(alt.Chart(data).mark_area(
            color=ACCENT, opacity=0.13, interpolate="step-after").encode(
            x=x, y=alt.Y("p16:Q", title=None), y2="p84:Q"))
    tips = [alt.Tooltip("spec:N", title="Spec"),
            alt.Tooltip("due:T", title="Due", format="%Y-%m-%d"),
            alt.Tooltip("best:Q", title="Best", format="$,.0f"),
            alt.Tooltip("cum:Q", title="Cumulative", format="$,.0f")]
    if env:
        tips += [alt.Tooltip("p16:Q", title="P16", format="$,.0f"),
                 alt.Tooltip("p84:Q", title="P84", format="$,.0f")]
    step = alt.Chart(data).mark_line(
        color=ACCENT, strokeWidth=2, interpolate="step-after").encode(
        x=x, y=y)
    pts = alt.Chart(data).mark_point(
        color=ACCENT, filled=True, size=55).encode(
        x=x, y=y, tooltip=tips)
    layers += [step, pts]
    total = rows[-1]["cum"] + timeline.get("undatedBest", 0.0)
    if timeline.get("undatedBest"):
        g = alt.Data(values=[{"cum": total}])
        layers.append(alt.Chart(g).mark_rule(
            color=MUTED, strokeDash=[6, 4]).encode(y="cum:Q"))
        layers.append(alt.Chart(g).mark_text(
            align="right", dx=-4, dy=-7, color=MUTED, font=_FONT,
            fontSize=11,
            text=f"incl. undated ${total:,.0f}").encode(y="cum:Q",
                                                        x=alt.value(458)))
    chart = alt.layer(*layers).properties(
        width=460, height=300,
        title=alt.TitleParams(
            text="Cumulative cost vs time", anchor="start", color=INK,
            subtitle="Best per spec, stepped at each GitLab-issue due date"
                     + (" · band: ±1σ of the simulated running total"
                        if env else ""),
            subtitleColor=MUTED, fontSize=14, subtitleFontSize=11,
            font=_FONT, subtitleFont=_FONT),
    ).configure_view(stroke=None).configure_axis(
        gridColor=GRID, domainColor=GRID, tickColor=GRID,
        labelColor=MUTED, titleColor=INK, labelFont=_FONT, titleFont=_FONT)
    return chart


def sankey_chart(mc: dict):
    """Baseline → 2σ cost projection by WBS element (D19), drawn as a
    two-column Sankey: the left edge of each lane is the element's
    baseline (Best) cost, the right edge its 2σ (97.7th-percentile)
    cost, so risk growth reads as the lane widening.

    Parameters
    ----------
    mc : dict
        The MC block with its ``sankey`` sub-dict (``lanes`` of
        ``{wbs, best, p977}`` in descending-Best order, plus the three
        totals; see ``_wbs_sankey``).

    Returns
    -------
    altair.Chart
        Smooth-eased ribbons in the single accent hue, separated by
        surface gaps, direct-labeled on both sides (element + Best on
        the left, 2σ dollars on the right), with column totals above
        and a subtitle noting that lane 2σ values don't sum to the
        correlated total's 2σ.
    """
    alt = _alt()
    sk = mc["sankey"]
    lanes = sk["lanes"]
    gap = 0.025 * max(sk["lanesP977"], 1.0)   # surface gap between lanes
    steps = 24
    rows, lbl_l, lbl_r = [], [], []
    yl = yr = 0.0
    # stack upward smallest-first so the largest lane reads at the top
    for r in reversed(lanes):
        l0, l1 = yl, yl + r["best"]
        r0, r1 = yr, yr + r["p977"]
        for i in range(steps + 1):
            t = i / steps
            e = t * t * (3 - 2 * t)   # smoothstep easing
            rows.append({"wbs": r["wbs"], "x": t,
                         "y0": l0 + (r0 - l0) * e,
                         "y1": l1 + (r1 - l1) * e})
        lbl_l.append({"x": 0.0, "y": (l0 + l1) / 2,
                      "t": f"{r['wbs']}  ${r['best']:,.0f}"})
        lbl_r.append({"x": 1.0, "y": (r0 + r1) / 2,
                      "t": f"${r['p977']:,.0f}"})
        yl, yr = l1 + gap, r1 + gap
    top = max(yl, yr) - gap
    head_l = [{"x": 0.0, "y": top + 3.0 * gap,
               "t": f"Baseline Σ ${sk['totalBest']:,.0f}"}]
    head_r = [{"x": 1.0, "y": top + 3.0 * gap,
               "t": f"2σ Σ ${sk['lanesP977']:,.0f}"}]
    # one shared coordinate system for every layer: x 0..1 is the ribbon
    # span, the margins hold the direct labels; y is dollars (hidden)
    xsc = alt.Scale(domain=[-0.55, 1.4])
    ysc = alt.Scale(domain=[-1.5 * gap, top + 5 * gap])
    ribbons = alt.Chart(alt.Data(values=rows)).mark_area(
        color=ACCENT, opacity=0.82, interpolate="monotone").encode(
        x=alt.X("x:Q", axis=None, scale=xsc),
        y=alt.Y("y0:Q", axis=None, scale=ysc), y2="y1:Q", detail="wbs:N",
        tooltip=[alt.Tooltip("wbs:N", title="WBS element")])
    txt = dict(font=_FONT, fontSize=11)

    def _text(values, align, dx, **kw):
        return alt.Chart(alt.Data(values=values)).mark_text(
            align=align, dx=dx, **txt, **kw).encode(
            x=alt.X("x:Q", axis=None, scale=xsc),
            y=alt.Y("y:Q", axis=None, scale=ysc), text="t:N")

    unit = "WBS element" if sk.get("grouped") else "spec"
    chart = alt.layer(
        ribbons,
        _text(lbl_l, "right", -6, color=INK),
        _text(lbl_r, "left", 6, color=INK),
        _text(head_l, "right", -6, color=MUTED, fontWeight=600),
        _text(head_r, "left", 6, color=MUTED, fontWeight=600),
    ).properties(
        width=470, height=320,
        title=alt.TitleParams(
            text="Cost growth to 2σ by WBS element", anchor="start",
            color=INK,
            subtitle=[f"lane: one {unit}, Best (left) → its own 2σ, "
                      "97.7th pct (right) · " + _provenance(mc),
                      "lane 2σ values exceed the correlated total's 2σ "
                      f"(${sk['totalP977']:,.0f}): quantiles don't add"],
            subtitleColor=MUTED, fontSize=14, subtitleFontSize=11,
            font=_FONT, subtitleFont=_FONT),
    ).configure_view(stroke=None)
    return chart

"""
ui/visuals.py — the visual layer for the Single Stock page.

Five self-contained components. None of them touch scoring or storage;
they only draw what single_stock.py hands them.

  render_hero_gauges   — two dial gauges (PP + Sampat) with verdict text
  render_four_gates    — Quality / Timing / Price / Liquidity traffic lights
  render_bull_bear     — "Why it could work" vs "What worries me", auto-written
                         from the stock's own passed / failed checks
  render_check_mosaic  — one coloured tile per check, grouped by category
  render_price_ladder  — 52w range, CMP, 200 EMA, GTT levels, Graham fair
                         value and analyst targets on ONE price line

All styling is inline so it doesn't depend on ui/styles.py class names.
"""

import html

import streamlit as st
import plotly.graph_objects as go

try:
    from core.bundle import MIN_TRADED_VALUE_CR
except Exception:  # constant not added yet — sensible default
    MIN_TRADED_VALUE_CR = 5

GREEN, AMBER, RED, GREY = "#4ade80", "#fbbf24", "#f87171", "#6b7280"
BLUE, PURPLE, TEAL, GOLD = "#5a8aff", "#a78bfa", "#22d3ee", "#facc15"


def _pct_color(pct):
    return GREEN if pct >= 75 else (AMBER if pct >= 50 else RED)


def _norm_rate(x):
    """build_verdict's fund/tech rates may be 0-1 or 0-100; normalise to 0-100."""
    if x is None:
        return None
    return x * 100 if x <= 1 else x


# ---------------------------------------------------------------------
# 1. Hero gauges
# ---------------------------------------------------------------------

def _gauge(value, title, key):
    fig = go.Figure(go.Indicator(
        mode="gauge+number",
        value=value,
        number={"suffix": "%", "font": {"size": 38, "color": "#f8f9fc"}},
        title={"text": title, "font": {"size": 13, "color": "#9ca3af"}},
        gauge={
            "axis": {"range": [0, 100], "tickcolor": "#6e7284", "tickfont": {"size": 9}},
            "bar": {"color": _pct_color(value), "thickness": 0.28},
            "bgcolor": "rgba(0,0,0,0)",
            "borderwidth": 0,
            "steps": [
                {"range": [0, 50], "color": "rgba(248,113,113,0.13)"},
                {"range": [50, 75], "color": "rgba(251,191,36,0.13)"},
                {"range": [75, 100], "color": "rgba(74,222,128,0.13)"},
            ],
            "threshold": {"line": {"color": "#f8f9fc", "width": 2}, "thickness": 0.8, "value": 75},
        },
    ))
    fig.update_layout(height=215, margin=dict(l=25, r=25, t=45, b=5),
                      paper_bgcolor="rgba(0,0,0,0)", font=dict(color="#c4c8d6"))
    st.plotly_chart(fig, use_container_width=True, key=key)


def render_hero_gauges(pp_pct, verdict_text, icon, color, passed, total, sampat):
    g1, g2 = st.columns(2)
    with g1:
        _gauge(pp_pct, "PP FRAMEWORK", "gauge_pp")
        st.markdown(
            f'<div style="text-align:center; margin-top:-8px;">'
            f'<span style="color:{color}; font-weight:700;">{icon} {html.escape(verdict_text.split(" — ")[0])}</span><br>'
            f'<span style="color:#9ca3af; font-size:12px;">{passed}/{total} checks passed</span></div>',
            unsafe_allow_html=True,
        )
    with g2:
        _gauge(sampat["pct"], "SAMPAT STRICT", "gauge_sampat")
        st.markdown(
            f'<div style="text-align:center; margin-top:-8px;">'
            f'<span style="color:{sampat["color"]}; font-weight:700;">{sampat["icon"]} {html.escape(str(sampat["text"]))}</span><br>'
            f'<span style="color:#9ca3af; font-size:12px;">{sampat["passed"]}/{sampat["total"]} checks passed</span></div>',
            unsafe_allow_html=True,
        )


# ---------------------------------------------------------------------
# 2. Four gates
# ---------------------------------------------------------------------

def compute_gates(fund_rate, tech_rate, traded_value_cr, price, gtt, graham):
    """Returns [(name, True/False/None, detail), ...] for the four gates."""
    fund_pct, tech_pct = _norm_rate(fund_rate), _norm_rate(tech_rate)

    # Quality: same bar as the Deploy-ready verdict (fundamentals 75%+)
    quality = None if fund_pct is None else fund_pct >= 75
    quality_txt = "n/a" if fund_pct is None else f"Fundamentals {fund_pct:.0f}% (needs 75%)"

    # Timing: technicals 60%+
    timing = None if tech_pct is None else tech_pct >= 60
    timing_txt = "n/a" if tech_pct is None else f"Technicals {tech_pct:.0f}% (needs 60%)"

    # Price: at/below nearest GTT trigger OR at/below Graham fair value
    reasons, price_ok = [], None
    if gtt:
        hit = price <= gtt["nearest_gtt"]
        price_ok = hit if price_ok is None else (price_ok or hit)
        reasons.append(f"GTT ₹{gtt['nearest_gtt']}")
    if graham and graham.get("fair_value") is not None:
        hit = price <= graham["fair_value"]
        price_ok = hit if price_ok is None else (price_ok or hit)
        reasons.append(f"fair value ₹{graham['fair_value']}")
    price_txt = f"CMP ₹{price} vs " + " / ".join(reasons) if reasons else "No GTT or fair value to compare"

    # Liquidity
    liq = None if traded_value_cr is None else traded_value_cr >= MIN_TRADED_VALUE_CR
    liq_txt = "n/a" if traded_value_cr is None else f"₹{traded_value_cr} Cr/day (needs ₹{MIN_TRADED_VALUE_CR} Cr)"

    return [("Quality", quality, quality_txt), ("Timing", timing, timing_txt),
            ("Price", price_ok, price_txt), ("Liquidity", liq, liq_txt)]


def render_gates(gates):
    open_count = sum(1 for _, s, _ in gates if s is True)

    st.markdown("**🚦 Four gates to deploy** — all four green means the setup is ready")
    cols = st.columns(4)
    for col, (name, status, detail) in zip(cols, gates):
        light, bg, border = (("🟢", "rgba(74,222,128,0.10)", GREEN) if status is True
                             else ("🔴", "rgba(248,113,113,0.10)", RED) if status is False
                             else ("⚪", "rgba(156,163,175,0.08)", GREY))
        with col:
            st.markdown(
                f'<div style="background:{bg}; border:1px solid {border}; border-radius:10px; '
                f'padding:10px 12px; min-height:84px;">'
                f'<div style="font-size:15px; font-weight:700; color:#f8f9fc;">{light} {name}</div>'
                f'<div style="font-size:11.5px; color:#c4c8d6; margin-top:4px; line-height:1.35;">{html.escape(detail)}</div>'
                f'</div>',
                unsafe_allow_html=True,
            )
    st.caption(f"{open_count} of 4 gates open · Quality: is the business strong? Timing: is the chart supportive? "
               f"Price: is it cheap enough? Liquidity: is it easy to trade?")


def render_four_gates(fund_rate, tech_rate, traded_value_cr, price, gtt, graham):
    """Kept for backward compatibility with the earlier single_stock.py."""
    render_gates(compute_gates(fund_rate, tech_rate, traded_value_cr, price, gtt, graham))


# ---------------------------------------------------------------------
# 3. Bull vs Bear
# ---------------------------------------------------------------------

def render_bull_bear(sections, checks, limit=5):
    check_map = {label: ok for label, ok in checks}
    lookup = {}
    for _title, rows in sections:
        for metric, value, rule, label in rows:
            if label:
                lookup[label] = (metric, value, rule)

    bulls = [(l, lookup[l]) for l, ok in checks if ok is True and l in lookup]
    bears = [(l, lookup[l]) for l, ok in checks if ok is False and l in lookup]

    def card(title, items, border, bg, icon):
        if not items:
            body = '<div style="color:#9ca3af; font-size:12.5px;">Nothing here.</div>'
        else:
            body = "".join(
                f'<div style="font-size:12.5px; color:#e5e7eb; margin:5px 0; line-height:1.35;">'
                f'{icon} <b>{html.escape(m)}</b>: {html.escape(str(v))} '
                f'<span style="color:#9ca3af;">(rule: {html.escape(r)})</span></div>'
                for _l, (m, v, r) in items[:limit]
            )
            if len(items) > limit:
                body += f'<div style="font-size:11.5px; color:#9ca3af; margin-top:4px;">+ {len(items) - limit} more in the scorecard</div>'
        return (f'<div style="border-left:4px solid {border}; background:{bg}; border-radius:8px; padding:10px 14px;">'
                f'<div style="font-weight:700; color:{border}; margin-bottom:4px;">{title}</div>{body}</div>')

    c1, c2 = st.columns(2)
    with c1:
        st.markdown(card("🐂 Why it could work", bulls, GREEN, "rgba(74,222,128,0.07)", "✅"), unsafe_allow_html=True)
    with c2:
        st.markdown(card("🐻 What worries me", bears, RED, "rgba(248,113,113,0.07)", "❌"), unsafe_allow_html=True)


# ---------------------------------------------------------------------
# 4. Check mosaic
# ---------------------------------------------------------------------

def render_check_mosaic(sections, checks, bank_flag=False):
    check_map = {label: ok for label, ok in checks}

    for title, rows in sections:
        scored_rows = [r for r in rows if r[3] is not None]
        if not scored_rows:
            continue
        tiles = ""
        for metric, value, rule, label in scored_rows:
            if label not in check_map:
                bg, border, mark = "rgba(156,163,175,0.07)", GREY, "–"
            elif check_map[label] is None:
                bg, border, mark = "rgba(156,163,175,0.07)", GREY, "–"
            elif check_map[label]:
                bg, border, mark = "rgba(74,222,128,0.14)", GREEN, "✓"
            else:
                bg, border, mark = "rgba(248,113,113,0.14)", RED, "✗"
            tip = html.escape(f"{metric}: {value} · rule: {rule}", quote=True)
            tiles += (
                f'<div title="{tip}" style="flex:1 1 150px; max-width:230px; background:{bg}; '
                f'border:1px solid {border}; border-radius:8px; padding:7px 10px;">'
                f'<div style="font-size:11px; color:#9ca3af;">{mark} {html.escape(metric)}</div>'
                f'<div style="font-size:13px; color:#f8f9fc; font-weight:600; margin-top:2px; '
                f'white-space:nowrap; overflow:hidden; text-overflow:ellipsis;">{html.escape(str(value))}</div>'
                f'</div>'
            )
        st.markdown(
            f'<div style="margin-bottom:10px;">'
            f'<div style="font-size:12.5px; font-weight:700; color:#c4c8d6; margin-bottom:5px;">{html.escape(title)}</div>'
            f'<div style="display:flex; flex-wrap:wrap; gap:6px;">{tiles}</div></div>',
            unsafe_allow_html=True,
        )
    st.caption("Green = pass · Red = fail · Grey = no data / not entered / not applicable. Hover a tile for its rule.")


# ---------------------------------------------------------------------
# 5. Price ladder
# ---------------------------------------------------------------------

def render_price_ladder(d, graham, gtt):
    df = d.get("price_history")
    price = d["current_price"]
    if df is None or df.empty:
        st.caption("Price ladder unavailable — no price history.")
        return

    recent = df.tail(252)
    lo, hi = float(recent["Low"].min()), float(recent["High"].max())

    markers = [("52w low", lo, RED, "triangle-up"), ("52w high", hi, GREEN, "triangle-up"),
               ("Price", price, GOLD, "diamond")]
    if d.get("ema200") is not None:
        markers.append(("200 EMA", float(d["ema200"]), "#9ca3af", "line-ns"))
    if gtt:
        for lvl in gtt["all_levels"]:
            markers.append(("GTT", float(lvl), BLUE, "square"))
    if graham and graham.get("fair_value") is not None:
        markers.append(("Fair value", float(graham["fair_value"]), PURPLE, "star"))
    pt = ((d.get("analyst_consensus") or {}).get("price_targets")) or {}
    if pt.get("low"):
        markers.append(("Target low", float(pt["low"]), TEAL, "circle-open"))
    if pt.get("mean"):
        markers.append(("Target avg", float(pt["mean"]), TEAL, "circle"))
    if pt.get("high"):
        markers.append(("Target high", float(pt["high"]), TEAL, "circle-open"))

    markers.sort(key=lambda m: m[1])
    prices = [m[1] for m in markers]
    span = max(prices) - min(prices) or 1
    x_min, x_max = min(prices) - span * 0.08, max(prices) + span * 0.08

    fig = go.Figure()
    fig.add_shape(type="line", x0=lo, x1=hi, y0=0, y1=0, line=dict(color="#4b5563", width=8))
    # position of CMP within the 52-week band, drawn as a brighter overlay
    fig.add_shape(type="line", x0=lo, x1=min(max(price, lo), hi), y0=0, y1=0,
                  line=dict(color="rgba(250,204,21,0.45)", width=8))

    levels = [0.9, -0.9, 1.6, -1.6]
    for i, (name, x, color, symbol) in enumerate(markers):
        y = levels[i % len(levels)]
        vs_cmp = (x / price - 1) * 100
        fig.add_shape(type="line", x0=x, x1=x, y0=0, y1=y * 0.78, line=dict(color=color, width=1, dash="dot"))
        fig.add_trace(go.Scatter(
            x=[x], y=[y], mode="markers+text",
            marker=dict(size=13 if name == "Price" else 10, color=color, symbol=symbol,
                        line=dict(width=1, color=color)),
            text=[f"<b>{name}</b><br>₹{x:,.0f}"], textposition="top center" if y > 0 else "bottom center",
            textfont=dict(size=10, color="#e5e7eb"),
            hovertemplate=f"{name}: ₹{x:,.2f}<br>{vs_cmp:+.1f}% vs price<extra></extra>",
            showlegend=False,
        ))

    fig.update_layout(
        height=300, margin=dict(l=10, r=10, t=10, b=10),
        paper_bgcolor="#0f0f1a", plot_bgcolor="#0f0f1a", font=dict(color="#9ca3af"),
        xaxis=dict(range=[x_min, x_max], showgrid=False, zeroline=False, tickprefix="₹"),
        yaxis=dict(range=[-2.6, 2.6], visible=False),
    )
    st.plotly_chart(fig, use_container_width=True, key="price_ladder")

    pos = (price - lo) / (hi - lo) * 100 if hi > lo else 0
    st.caption(f"Price sits at {pos:.0f}% of its 52-week range (low ₹{lo:,.0f} → high ₹{hi:,.0f}). "
               f"Everything that matters for entry, on one line.")


# ---------------------------------------------------------------------
# 6. Bottom line — plain-English answer + next steps
# ---------------------------------------------------------------------

def build_bottom_line(sym, verdict_text, passed, total, pp_pct, gates, fails, graham, price, gtt):
    """
    Turns the verdict + four gates into one plain-English headline, a short
    explanation, and concrete next steps. Rule-based, so it never says
    anything the numbers don't support.
    Returns dict: icon, color, headline, detail, steps, suggest_gtt_price.
    """
    status = {name: s for name, s, _ in gates}
    q, t, p, l = status["Quality"], status["Timing"], status["Price"], status["Liquidity"]
    fv = graham.get("fair_value") if graham else None
    score_line = f"{sym} passes {passed} of {total} checks ({pp_pct}%)."
    concern = f" Biggest concern: {fails[0]}." if fails else ""
    suggest_gtt_price = None

    if verdict_text.startswith("Avoid") or q is False:
        icon, color, headline = "🚫", RED, "Skip for now"
        detail = score_line + " That is below the bar for a quality buy." + concern
        steps = ["Read “What worries me” below to see exactly which numbers fail.",
                 "In Detailed view, open More → Alternatives to find stronger peers in the same sector."]

    elif q is True and t is True and p is True and l is not False:
        icon, color, headline = "✅", GREEN, "Ready to buy"
        detail = score_line + " Quality, timing and price all line up."
        steps = ["Use the Deployment Advisor below to size your entry.",
                 "Check the price ladder to see where your nearest GTT and fair value sit."]

    elif q is True and p is False:
        icon, color, headline = "⏳", AMBER, "Good business — wait for a better price"
        if fv is not None and fv < price:
            detail = (score_line + f" The business is strong, but at ₹{price} it trades above the "
                      f"entry levels (fair value ₹{fv}).")
            already = bool(gtt and fv in gtt["all_levels"])
            if not already:
                suggest_gtt_price = round(fv, 2)
                steps = [f"Set a GTT at fair value ₹{fv} so you buy only if the price comes to you."]
            else:
                steps = [f"Your GTT at ₹{fv} is already set — just wait for it to trigger."]
        elif gtt:
            detail = score_line + f" The business is strong, but ₹{price} is above your nearest GTT of ₹{gtt['nearest_gtt']}."
            steps = ["Your GTT is already set — wait for the price to come to it."]
        else:
            detail = score_line + " The business is strong, but the price is not at an attractive level yet."
            steps = ["Set a GTT level in Valuation tools (Detailed view) to define your entry price."]
        if t is False:
            steps.append("Timing is also not ideal right now, so there is no rush.")

    elif q is True and p is None:
        icon, color, headline = "🎯", BLUE, "Good business — set an entry price"
        detail = score_line + " There is no GTT or fair value yet to judge whether the price is attractive."
        steps = ["Add a GTT level in Valuation tools (Detailed view), or enter EPS CAGR in Your inputs so fair value can be calculated."]

    elif q is True and t is False:
        icon, color, headline = "⏳", AMBER, "Good business — timing not ideal yet"
        detail = score_line + " Fundamentals are strong but the chart is not supportive right now."
        steps = ["Wait for momentum to improve (RSI, MACD, price above the 200 EMA), or place a GTT at a level you like."]

    elif l is False and q is True:
        icon, color, headline = "⚠️", AMBER, "Good business, but thinly traded"
        detail = score_line + " Low daily turnover can make buying and selling slow and costly."
        steps = ["If you proceed, use smaller position sizes and limit orders."]

    else:
        icon, color, headline = "👀", AMBER, "Watch closely"
        detail = score_line + concern
        steps = ["Fill in the missing inputs below for a fuller score, then re-check.",
                 "Add the stock to your watchlist with the ☆ button above."]

    return {"icon": icon, "color": color, "headline": headline, "detail": detail,
            "steps": steps, "suggest_gtt_price": suggest_gtt_price}


def render_bottom_line(bl):
    steps_html = "".join(
        f'<div style="font-size:12.5px; color:#e5e7eb; margin:3px 0;">→ {html.escape(s)}</div>' for s in bl["steps"]
    )
    st.markdown(
        f'<div style="border-left:5px solid {bl["color"]}; background:rgba(255,255,255,0.04); '
        f'border-radius:10px; padding:14px 18px; margin-bottom:10px;">'
        f'<div style="font-size:22px; font-weight:800; color:{bl["color"]};">{bl["icon"]} {html.escape(bl["headline"])}</div>'
        f'<div style="font-size:13.5px; color:#d1d5db; margin:6px 0 8px 0; line-height:1.45;">{html.escape(bl["detail"])}</div>'
        f'<div style="font-size:11.5px; color:#9ca3af; font-weight:700; letter-spacing:0.5px; margin-bottom:2px;">WHAT TO DO NEXT</div>'
        f'{steps_html}</div>',
        unsafe_allow_html=True,
    )
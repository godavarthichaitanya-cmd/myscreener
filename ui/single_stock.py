"""
ui/single_stock.py — Single Stock page, redesigned as ONE readable report card.

LAYOUT — one page, one scroll, no tabs. Top = a "bento" dashboard, below = accordions.

  Search (collapses after you load a stock)
  Header: symbol, price, sector, watchlist star
  HERO       plain-English answer card  |  score dial
  GATES      Quality / Timing / Price / Liquidity traffic lights
  KPI CHIPS  10 headline metrics, colour-coded pass / fail / n/a
  BENTO      price ladder  |  portfolio fit (holding, weight, sector exposure, what-if)
  PROS/CONS  top reasons for and against
  DEPLOY     deployment advisor (only when a GTT is active)
  ACCORDIONS full scorecard (grid of collapsible sections), charts, valuation tools,
             Piotroski, your inputs, history, export, peer alternatives, bulk data

Tunable page defaults (CHARTS_OPEN, SCORECARD_OPEN) sit right below the imports.

BEHAVIOUR CHANGES vs the previous version (deliberate):
  - Scoring is LIVE: the verdict computes as soon as you Fetch. There is no
    separate Evaluate step. Logging to score_history.csv now happens only
    when you click "Log this evaluation".
  - Scoring uses your SAVED manual values. A stock with no saved pledge /
    EPS CAGR / shareholding simply skips those checks (shown as
    "Not entered") instead of silently scoring pledge=0 as a pass and
    EPS CAGR=0 as a fail.

Scoring logic itself is unchanged — see core/checks.py, core/verdict.py,
core/bundle.py.
"""

import html

import streamlit as st
import pandas as pd
import plotly.graph_objects as go

from core.cached_bundle import fetch_stock_bundle_cached as fetch_stock_bundle
from core.checks import build_checks, score_checks
from core.verdict import build_verdict, build_sampat_verdict
from core.graham import compute_graham_fair_value, get_fair_value_deviation
from core.gtt import get_gtt_distance, suggest_partial_entry, suggest_fair_value_gtt, FAIR_VALUE_GTT_THRESHOLD
from core.suggestions import get_peer_suggestions
from core.diff import diff_checks
from core.short_term_engine import evaluate_short_term
from core.combined_signal import combine_pp_and_short_term
from config.sectors import is_bank_or_nbfc, get_sector_icon
from config.stock_universe import search_universe
from config.sector_pe import get_sector_pe_benchmark
from config.check_explainers import get_explainer
from storage.manual_data import load_manual_data, save_manual_entry
from storage.holding_changes import load_holding_change, save_holding_change
from storage.history import log_evaluation, load_history
from storage.app_state import load_last_symbol, save_last_symbol
from storage.reject_log import log_rejection, get_last_rejection, days_since_rejection, has_improved
from storage.watchlist import is_watchlisted, toggle_watchlist
from storage.notes import load_note, save_note
from storage.partial_fills import log_partial_fill
from storage.portfolio import get_held_qty
from storage.gtt_levels import add_level as add_gtt_level, remove_level as remove_gtt_level, get_levels as get_stored_gtt_levels
from ui.exports import build_copy_summary, build_csv_bytes, build_pdf_bytes
from data.indicators import calculate_ema
from ui.decision_view import (
    render_red_flag_banner, render_thesis, render_position_card, render_deploy_line,
    render_category_chips, render_what_changed, render_queue_rank,
)
from ui.visuals import (
    render_gauge, compute_gates, render_gates, render_bull_bear, render_kpi_strip,
    render_price_ladder, build_bottom_line, render_bottom_line, render_portfolio_fit,
)


# Checks that are deliberately skipped for banks / NBFCs (see core/checks.py)
BANK_SKIPPED_CHECKS = {
    "ROCE above 15%", "D/E under 0.5x", "Interest coverage above 5x",
    "Operating margin expanding (3yr)", "FCF positive",
}


# Page defaults — flip to True to have these sections open on load
CHARTS_OPEN = False
SCORECARD_OPEN = False


def _card():
    """A bordered 'bento' card; falls back to a plain container on older Streamlit."""
    try:
        return st.container(border=True)
    except TypeError:
        return st.container()


# ---------------------------------------------------------------------
# Small formatting + HTML helpers
# ---------------------------------------------------------------------

def _fmt(v, prefix="", suffix="", nd=None):
    if v is None:
        return "N/A"
    if nd is not None and isinstance(v, (int, float)):
        v = round(v, nd)
    return f"{prefix}{v}{suffix}"


def _fmt_cr(v):
    """Rupee amounts from yfinance are in plain rupees — show in crore."""
    if v is None:
        return "N/A"
    return f"₹{v / 1e7:,.0f} Cr"


def _ticker_strip_html(symbol, price, sector, bank_flag):
    icon = "🏦" if bank_flag else get_sector_icon(sector)
    sector_html = f' <span class="sector-inline">{icon} {sector}</span>' if sector else (
        ' <span class="sector-inline">🏦 Bank/NBFC</span>' if bank_flag else ""
    )
    return (
        f'<div class="ticker-strip">'
        f'<div><span class="ticker-symbol">{symbol}</span>'
        f'<span class="ticker-price">₹{price}</span>{sector_html}</div>'
        f'</div>'
    )


def _score_panel_html(name, icon, verdict_text, color, passed, total, pct):
    return (
        f'<div class="score-panel">'
        f'<div class="score-panel-header">'
        f'<span class="score-panel-name">{name}</span>'
        f'<span class="score-panel-verdict" style="color:{color};">{icon} {verdict_text}</span>'
        f'</div>'
        f'<div class="score-panel-bar-track">'
        f'<div class="score-panel-bar-fill" style="width:{pct}%; background:{color};"></div>'
        f'</div>'
        f'<div class="score-panel-footer">{passed}/{total} checks passed · {pct}%</div>'
        f'</div>'
    )


def _delta_badge_html(current_pct, prev_pct):
    if prev_pct is None:
        return ""
    diff = current_pct - prev_pct
    if diff > 0:
        cls, arrow = "delta-up", "▲"
    elif diff < 0:
        cls, arrow = "delta-down", "▼"
    else:
        cls, arrow = "delta-flat", "–"
    return f'<span class="delta-badge {cls}">{arrow} {abs(diff)}% vs last logged check</span>'


def _completeness_badge_html(checks):
    total_listed = len(checks)
    with_data = sum(1 for _, ok in checks if ok is not None)
    return f'<span class="completeness-badge">{with_data}/{total_listed} checks had data</span>'


def _pp_tier_from_verdict(verdict_text):
    """Maps verdict_text prefix to the green/yellow/red tier that
    core/combined_signal.py expects."""
    if verdict_text.startswith("Deploy"):
        return "green"
    if verdict_text.startswith("Avoid"):
        return "red"
    return "yellow"


def _combined_banner_html(combined):
    return (
        f'<div style="border-left: 4px solid {combined["color"]}; padding: 10px 14px; '
        f'background: rgba(255,255,255,0.03); border-radius: 6px; margin-bottom: 12px;">'
        f'<div style="font-size:16px; font-weight:700; color:{combined["color"]};">{combined["headline"]}</div>'
        f'<div style="font-size:12.5px; color:#c4c8d6; margin-top:4px; line-height:1.4;">{combined["reason"]}</div>'
        f'</div>'
    )


# ---------------------------------------------------------------------
# The scorecard — every data point, grouped, with its rule and result
# ---------------------------------------------------------------------

def _build_scorecard(d, fund, saved, hold, graham):
    """
    Returns a list of (section_title, rows). Each row is
    (metric, value_text, rule_text, check_label_or_None).
    check_label links the row to a scored check in build_checks(); None
    means the row is context only (shown, but not pass/fail scored).
    """
    qg = d.get("quarterly_growth")
    mt = d.get("margin_trend")
    p = d.get("piotroski")
    rs = d.get("rel_strength")
    sector_bm = get_sector_pe_benchmark(fund.get("sector"))

    # --- derived display strings ---
    if mt:
        margin_txt = f"{mt['margin_3yr_ago']}% → {mt['margin_now']}% ({mt['change_pts']:+.1f} pts)"
    else:
        margin_txt = "N/A (needs 4yr data)"

    if qg:
        profit_txt = (
            "loss → profit" if qg["turnaround"]
            else (f"{qg['profit_yoy']:+.1f}%" if qg["profit_yoy"] is not None else "n/a")
        )
        qg_txt = f"Revenue {qg['revenue_yoy']:+.1f}% · Profit {profit_txt} ({qg['quarter']})"
    else:
        qg_txt = "N/A (needs 5 quarters)"

    if hold:
        prom_txt = (f"{hold['promoter_prev']}% → {hold['promoter_now']}% "
                    f"({hold['promoter_now'] - hold['promoter_prev']:+.2f} pts)")
        inst_txt = (f"{hold['inst_prev']}% → {hold['inst_now']}% "
                    f"({hold['inst_now'] - hold['inst_prev']:+.2f} pts)")
    else:
        prom_txt = inst_txt = "Not entered"

    pe = fund.get("pe")
    if pe is not None and sector_bm is not None:
        pe_ctx = f"{sector_bm}x ({'above' if pe > sector_bm else 'below'} sector avg)"
    else:
        pe_ctx = _fmt(sector_bm, suffix="x")

    graham_txt = "N/A"
    if graham and graham.get("fair_value") is not None:
        graham_txt = f"₹{graham['fair_value']} ({graham['margin_pct']:+.1f}% margin)"

    peg_note = " (estimated)" if fund.get("peg_estimated") else ""
    pledge_txt = f"{saved['pledge']}%" if saved.get("pledge") is not None else "Not entered"
    eps_txt = f"{saved['eps_cagr_5yr']}%" if saved.get("eps_cagr_5yr") is not None else "Not entered"

    if d.get("ema200") is not None:
        ema_txt = f"₹{d['current_price']} vs 200 EMA ₹{d['ema200']}"
    else:
        ema_txt = "N/A (under 200 days of history)"

    macd = d.get("macd_bull")
    gc = d.get("golden_cross")

    return [
        ("💰 Valuation", [
            ("P/E", _fmt(pe, suffix="x"), "under 25x", "PE under 25x"),
            ("PEG", _fmt(fund.get("peg"), suffix="x") + peg_note, "under 1.0x (hidden if growth > 50%)", "PEG under 1.0x"),
            ("Sector average P/E", pe_ctx, "approximate context", None),
            ("Graham fair value", graham_txt, "context only", None),
            ("Dividend yield", _fmt(fund.get("dividend_yield"), suffix="%"), "context only", None),
        ]),
        ("📈 Profitability", [
            ("ROE", _fmt(fund.get("roe"), suffix="%"), "above 15%", "ROE above 15%"),
            ("ROCE", _fmt(d.get("roce"), suffix="%"), "above 15%", "ROCE above 15%"),
            ("Operating margin (3yr ago → now)", margin_txt, "expanding", "Operating margin expanding (3yr)"),
        ]),
        ("🚀 Growth", [
            ("Revenue growth (YoY)", _fmt(fund.get("revenue_growth_yoy"), suffix="%"), "above 10%", "Revenue growth above 10%"),
            ("Latest quarter vs year-ago", qg_txt, "revenue and profit both up", "Latest quarter YoY growth positive"),
            ("EPS CAGR 5yr (your entry)", eps_txt, "above 12%", "EPS CAGR above 12%"),
        ]),
        ("🏦 Balance sheet & cash", [
            ("Debt / Equity", _fmt(fund.get("de"), suffix="x"), "under 0.5x", "D/E under 0.5x"),
            ("Interest coverage", _fmt(d.get("interest_coverage"), suffix="x"), "above 5x", "Interest coverage above 5x"),
            ("Free cash flow", _fmt_cr(fund.get("fcf")), "positive", "FCF positive"),
            ("Operating cash flow", _fmt_cr(fund.get("ocf")), "context only", None),
        ]),
        ("🧪 Quality & ownership", [
            ("Piotroski F-Score", f"{p['score']}/{p['max_score']}" if p else "N/A", "7 or higher", "Piotroski F-Score >= 7"),
            ("Promoter pledge (your entry)", pledge_txt, "0%", "Promoter pledge 0%"),
            ("Promoter holding (prev → now)", prom_txt, "no fall of more than 1 pt", "Promoter holding stable (QoQ)"),
            ("FII + DII holding (prev → now)", inst_txt, "context only", None),
            ("Insider holding", _fmt(fund.get("insider_holding_proxy"), suffix="%"), "context only", None),
        ]),
        ("📊 Technicals & momentum", [
            ("Price vs 200 EMA", ema_txt, "price above", "Price above 200 EMA"),
            ("RSI (14)", _fmt(d.get("rsi14")), "between 40 and 60", "RSI in 40-60 zone"),
            ("MACD", "Bullish" if macd else ("Bearish" if macd is not None else "N/A"), "bullish", "MACD bullish"),
            ("Golden cross (50DMA vs 200DMA)", "Yes" if gc else ("No" if gc is not None else "N/A"), "50DMA above 200DMA", "Golden cross (50DMA > 200DMA)"),
            ("Volume vs 20-day avg", _fmt(d.get("volume_ratio"), suffix="x"), "above 1.2x", "Volume confirms move (>1.2x avg)"),
            ("Vs Nifty (3 months)", f"{rs['outperformance']:+.1f}%" if rs else "N/A", "outperforming", "Outperforming Nifty (3mo)"),
        ]),
        ("🔎 Trading context", [
            ("Avg daily traded value (20d)", _fmt(d.get("avg_traded_value_cr"), prefix="₹", suffix=" Cr"), "context · liquidity warning if thin", None),
            ("Distance from 52-week high", f"-{d['pct_below_high']}%", "context only", None),
            ("ATR (14d)", f"₹{d['atr']} ({d['atr_pct']}%)" if d.get("atr") is not None else "N/A", "context only", None),
        ]),
    ]


def _status_text(label, check_map, bank_flag):
    if label is None:
        return "ℹ️ Context"
    if label not in check_map:
        if bank_flag and label in BANK_SKIPPED_CHECKS:
            return "➖ Not applicable (bank)"
        return "➖ Not entered"
    ok = check_map[label]
    if ok is None:
        return "➖ No data"
    return "✅ Pass" if ok else "❌ Fail"


def render_scorecard(sections, checks, bank_flag, explain=False):
    check_map = {label: ok for label, ok in checks}
    per_row = 1 if explain else 2  # explanations need the full width

    for i in range(0, len(sections), per_row):
        cols = st.columns(per_row)
        for col, (title, rows) in zip(cols, sections[i:i + per_row]):
            with col:
                scored = [check_map[l] for _, _, _, l in rows if l in check_map and check_map[l] is not None]
                badge = f" — {sum(1 for x in scored if x)}/{len(scored)} passed" if scored else ""
                st.markdown(f"**{title}{badge}**")
                records = []
                for m, v, r, l in rows:
                    rec = [m, v, r, _status_text(l, check_map, bank_flag)]
                    if explain:
                        rec.append((get_explainer(l) if l else "") or "")
                    records.append(rec)
                names = ["Metric", "Value", "Rule", "Result"] + (["What it means"] if explain else [])
                table = pd.DataFrame(records, columns=names)
                st.dataframe(table, use_container_width=True, hide_index=True,
                             height=35 * (len(table) + 1) + 3)


def render_scorecard_sections(sections, checks, bank_flag, explain=False, open_all=False):
    """Collapsible sections laid out two per row (one per row when explanations
    are on, since they need the width). Each title carries its pass count."""
    check_map = {label: ok for label, ok in checks}
    per_row = 1 if explain else 2

    for i in range(0, len(sections), per_row):
        cols = st.columns(per_row)
        for col, (title, rows) in zip(cols, sections[i:i + per_row]):
            with col:
                scored = [check_map[l] for _, _, _, l in rows if l in check_map and check_map[l] is not None]
                badge = f"  ·  {sum(1 for x in scored if x)}/{len(scored)} passed" if scored else "  ·  context"
                with st.expander(f"{title}{badge}", expanded=open_all):
                    records = []
                    for m, v, r, l in rows:
                        rec = [m, v, r, _status_text(l, check_map, bank_flag)]
                        if explain:
                            rec.append((get_explainer(l) if l else "") or "")
                        records.append(rec)
                    names = ["Metric", "Value", "Rule", "Result"] + (["What it means"] if explain else [])
                    table = pd.DataFrame(records, columns=names)
                    st.dataframe(table, use_container_width=True, hide_index=True,
                                 height=35 * (len(table) + 1) + 3)


# ---------------------------------------------------------------------
# Charts
# ---------------------------------------------------------------------

def render_price_chart(d):
    df = d["price_history"]
    try:
        fig = go.Figure()
        fig.add_trace(go.Scatter(x=df.index, y=df["Close"], name="Price", line=dict(color="#5a8aff", width=2)))
        fig.add_trace(go.Scatter(x=df.index, y=calculate_ema(df, 200), name="200 EMA", line=dict(color="#9ca3af", width=2.0, dash="dot")))
        fig.add_trace(go.Scatter(x=df.index, y=calculate_ema(df, 50), name="50 EMA", line=dict(color="#ffca33", width=1.5, dash="dot")))
        fig.add_trace(go.Scatter(x=df.index, y=calculate_ema(df, 20), name="20 EMA", line=dict(color="#0ca0ca", width=0.5, dash="dot")))
        fig.update_layout(
            height=340, margin=dict(l=10, r=10, t=20, b=10),
            paper_bgcolor="#0f0f1a", plot_bgcolor="#0f0f1a", font=dict(color="#9ca3af"),
            legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1, bgcolor="rgba(0,0,0,0)"),
            xaxis=dict(gridcolor="#2d2d44", showgrid=True),
            yaxis=dict(gridcolor="#2d2d44", showgrid=True, title="Price (₹)"),
        )
        st.plotly_chart(fig, use_container_width=True)
    except Exception:
        st.caption("Chart unavailable for this symbol.")


def render_category_radar(checks):
    categories = {
        "Valuation": ["PE under 25x", "PEG under 1.0x"],
        "Balance Sheet": ["D/E under 0.5x", "Interest coverage above 5x", "FCF positive"],
        "Quality": ["Piotroski F-Score >= 7", "Promoter holding stable (QoQ)"],
        "Profitability": ["ROE above 15%", "ROCE above 15%", "Revenue growth above 10%",
                          "Operating margin expanding (3yr)", "Latest quarter YoY growth positive"],
        "Momentum": ["Price above 200 EMA", "RSI in 40-60 zone", "MACD bullish",
                     "Volume confirms move (>1.2x avg)", "Outperforming Nifty (3mo)", "Golden cross (50DMA > 200DMA)"],
    }
    check_map = {label: ok for label, ok in checks}
    labels, values = [], []
    for cat, fields in categories.items():
        relevant = [check_map.get(f) for f in fields if f in check_map]
        scored = [v for v in relevant if v is not None]
        if not scored:
            continue
        labels.append(cat)
        values.append(round((sum(1 for v in scored if v) / len(scored)) * 100))

    if not labels:
        st.caption("Not enough scored checks yet to plot category strength.")
        return

    fig = go.Figure()
    fig.add_trace(go.Scatterpolar(
        r=values + [values[0]], theta=labels + [labels[0]], fill="toself",
        line=dict(color="#5a8aff", width=2), fillcolor="rgba(90,138,255,0.25)",
        marker=dict(size=6, color="#93b4ff"),
    ))
    fig.update_layout(
        polar=dict(bgcolor="rgba(0,0,0,0)",
                   radialaxis=dict(visible=True, range=[0, 100], showticklabels=True, tickfont=dict(size=9, color="#6e7284"), gridcolor="#2d2d44"),
                   angularaxis=dict(tickfont=dict(size=12, color="#c4c8d6"), gridcolor="#2d2d44")),
        paper_bgcolor="rgba(0,0,0,0)", showlegend=False, height=340, margin=dict(l=40, r=40, t=30, b=30),
    )
    st.plotly_chart(fig, use_container_width=True)


def _find_date_column(hist):
    for candidate in ["date", "timestamp", "checked_at", "evaluated_at", "datetime"]:
        if candidate in hist.columns:
            return candidate
    return None


def render_score_trend_chart(hist):
    if "score_pct" not in hist.columns:
        return
    date_col = _find_date_column(hist)
    if date_col is None:
        st.caption("Trend chart needs a date/timestamp column in score_history.csv — showing table only.")
        return
    fig = go.Figure()
    fig.add_trace(go.Scatter(
        x=hist[date_col], y=hist["score_pct"], mode="lines+markers",
        line=dict(color="#5a8aff", width=2), marker=dict(size=6, color="#93b4ff"),
    ))
    fig.update_layout(
        height=220, margin=dict(l=10, r=10, t=10, b=10),
        paper_bgcolor="#0f0f1a", plot_bgcolor="#0f0f1a", font=dict(color="#9ca3af"),
        xaxis=dict(gridcolor="#2d2d44", showgrid=True),
        yaxis=dict(gridcolor="#2d2d44", showgrid=True, range=[0, 100], title="Score %"),
    )
    st.plotly_chart(fig, use_container_width=True)


# ---------------------------------------------------------------------
# Valuation tools: Graham / GTT / Street view
# ---------------------------------------------------------------------

def render_graham_card(d, graham):
    st.markdown('<div class="cat-card valuation">', unsafe_allow_html=True)
    st.markdown('<div class="cat-title valuation">💰 Graham Fair Value</div>', unsafe_allow_html=True)
    if graham["fair_value"] is None:
        st.caption("N/A — needs a valid PE and either a manual or auto-fetched EPS CAGR.")
    else:
        gc1, gc2, gc3 = st.columns(3)
        gc1.metric("Fair Value", f"₹{graham['fair_value']}")
        gc2.metric("Margin", f"{graham['margin_pct']:+.1f}%")
        gc3.metric("Growth used", f"{graham['growth_used']}%")
        st.caption(f"Source: {graham['growth_source']}. Conservative estimate — quality compounders often trade above this. Context only.")

    deviation = get_fair_value_deviation(d["current_price"], graham["fair_value"])
    if deviation is not None:
        if deviation > 0:
            st.markdown(
                f'<div class="fv-badge fv-above">📈 <span class="fv-pct">{deviation}%</span> above fair value (₹{graham["fair_value"]})</div>',
                unsafe_allow_html=True)
        else:
            st.markdown(
                f'<div class="fv-badge fv-below">📉 <span class="fv-pct">{abs(deviation)}%</span> below fair value (₹{graham["fair_value"]})</div>',
                unsafe_allow_html=True)

        suggestion = suggest_fair_value_gtt(d["current_price"], graham["fair_value"], deviation)
        if suggestion and suggestion["already_below"]:
            st.markdown('<div class="fv-suggestion">🟢 Already at or below fair value — good entry zone.</div>', unsafe_allow_html=True)
        elif deviation > 0:
            if suggestion:
                st.markdown(
                    f'<div class="fv-suggestion">💡 Suggested GTT: <strong>₹{suggestion["suggested_trigger"]}</strong> — {suggestion["reasoning"]}</div>',
                    unsafe_allow_html=True)
                trigger_price = suggestion["suggested_trigger"]
            else:
                st.markdown(
                    f'<div class="fv-suggestion">₹{graham["fair_value"]} would be a GTT at fair value (only {deviation}% away, below the {FAIR_VALUE_GTT_THRESHOLD}% suggestion threshold).</div>',
                    unsafe_allow_html=True)
                trigger_price = graham["fair_value"]
            if st.button("+ Add to GTT levels", key=f"add_fv_gtt_{d['symbol']}"):
                add_gtt_level(d["symbol"], trigger_price)
                st.success(f"Added ₹{trigger_price} as a GTT level for {d['symbol']}")
                st.rerun()
    st.markdown('</div>', unsafe_allow_html=True)


def render_gtt_card(d, use_expander=True):
    st.markdown('<div class="cat-card balance">', unsafe_allow_html=True)
    st.markdown('<div class="cat-title balance">🎯 GTT proximity</div>', unsafe_allow_html=True)
    gtt = get_gtt_distance(d["symbol"], d["current_price"])
    if gtt is None:
        st.caption("No GTT levels set for this symbol yet — add one below.")
    else:
        st.metric(f"Nearest GTT (₹{gtt['nearest_gtt']})", f"{gtt['pct_from_gtt']:+.2f}% from current price")
        if len(gtt["all_levels"]) > 1:
            st.caption("All levels: " + ", ".join(f"₹{lvl}" for lvl in gtt["all_levels"]))

    manage_ctx = st.expander("⚙️ Set / manage GTT levels") if use_expander else st.container()
    with manage_ctx:
        gc1, gc2 = st.columns([2, 1])
        with gc1:
            new_level = st.number_input("Add GTT level (₹)", min_value=0.0, step=5.0, key=f"new_gtt_{d['symbol']}")
        with gc2:
            st.write("")
            if st.button("➕ Add", key=f"add_gtt_{d['symbol']}"):
                if new_level > 0:
                    add_gtt_level(d["symbol"], new_level)
                    st.success(f"Added ₹{new_level} as a GTT level for {d['symbol']}.")
                    st.rerun()
        stored = get_stored_gtt_levels(d["symbol"])
        if stored:
            st.caption("UI-added levels (config/gtt_levels.py entries aren't editable here):")
            for lvl in stored:
                rlc1, rlc2 = st.columns([3, 1])
                rlc1.write(f"₹{lvl}")
                if rlc2.button("🗑️", key=f"remove_gtt_{d['symbol']}_{lvl}"):
                    remove_gtt_level(d["symbol"], lvl)
                    st.rerun()
    st.markdown('</div>', unsafe_allow_html=True)


def render_street_card(d):
    st.markdown('<div class="cat-card street">', unsafe_allow_html=True)
    st.markdown('<div class="cat-title street">📊 Street View</div>', unsafe_allow_html=True)
    consensus = d.get("analyst_consensus")
    if not consensus or not consensus.get("rec_counts"):
        st.caption("N/A — no analyst coverage data available for this stock.")
    else:
        rc = consensus["rec_counts"]
        pt = consensus.get("price_targets")
        buy = rc["strong_buy"] + rc["buy"]
        sell = rc["sell"] + rc["strong_sell"]
        sc1, sc2, sc3 = st.columns(3)
        sc1.metric("Buy", buy)
        sc2.metric("Hold", rc["hold"])
        sc3.metric("Sell", sell)
        if pt and pt.get("mean"):
            upside = ((pt["mean"] / pt["current"]) - 1) * 100 if pt.get("current") else None
            upside_str = f" ({upside:+.1f}% vs CMP)" if upside is not None else ""
            st.caption(f"Avg target ₹{pt['mean']:.0f} (range ₹{pt['low']:.0f}–₹{pt['high']:.0f}){upside_str} · {buy + rc['hold'] + sell} analysts, last {rc['period']}")
    st.markdown('</div>', unsafe_allow_html=True)


def render_piotroski_breakdown(d):
    p = d.get("piotroski")
    if p is None:
        st.caption("Piotroski: N/A — needs multi-year financial statements.")
        return
    st.markdown(f"**Piotroski F-Score: {p['score']}/{p['max_score']}**")
    pc1, pc2 = st.columns(2)
    half = (len(p["breakdown"]) + 1) // 2
    with pc1:
        for label, ok in p["breakdown"][:half]:
            st.markdown(f"{'🟢' if ok else '🔴'} {label}")
    with pc2:
        for label, ok in p["breakdown"][half:]:
            st.markdown(f"{'🟢' if ok else '🔴'} {label}")


# ---------------------------------------------------------------------
# Deployment advisor
# ---------------------------------------------------------------------

def render_deployment_advisor(symbol, cmp, gtt_level, fund_pct, tech_pct):
    if gtt_level is None:
        return

    held_qty = get_held_qty(symbol)

    st.markdown("### 💰 Deployment Advisor")
    col1, col2 = st.columns(2)
    with col1:
        budget = st.number_input("Budget available (₹)", min_value=0, step=500, value=10000, key=f"budget_{symbol}")
    with col2:
        target_qty = st.number_input("Target quantity (V13 queue)", min_value=held_qty, step=1,
                                      value=max(held_qty, 1), key=f"target_{symbol}")
    st.caption(f"Currently held: {held_qty} shares · GTT trigger: ₹{gtt_level}")

    if st.button("Suggest partial entry", key=f"suggest_{symbol}"):
        result = suggest_partial_entry(cmp, gtt_level, budget, target_qty, held_qty, fund_pct, tech_pct)
        if result["stance"] == "already_target":
            st.info(result["reason"])
            st.session_state.pop(f"advisor_result_{symbol}", None)
        else:
            st.session_state[f"advisor_result_{symbol}"] = result

    result = st.session_state.get(f"advisor_result_{symbol}")
    if result:
        gap_str = f"{result['gap_pct']:.1f}%" if result["gap_pct"] is not None else "n/a"
        st.write(f"**Gap vs GTT:** {gap_str}")
        st.write(f"**Suggested now:** {result['suggested_qty']} shares (₹{result['suggested_cost']:,.0f})")
        st.write(f"**Remaining on GTT:** {result['remaining_qty']} shares")
        if result["stance"] == "gtt_only":
            st.warning(result["reason"])
        else:
            st.success(result["reason"])
        if result["suggested_qty"] > 0 and st.button("Log this partial fill", key=f"log_{symbol}"):
            log_partial_fill(symbol, result["suggested_qty"], cmp, result["suggested_cost"])
            st.success(
                "Logged to partial_fills.csv. Add this fill to portfolio_holdings.csv "
                "(update quantity/avg_price) so held_qty reflects it next time."
            )


# ---------------------------------------------------------------------
# Verdict helpers
# ---------------------------------------------------------------------

def render_check_changes(changes, has_prev_data):
    if not has_prev_data:
        st.caption("No earlier logged evaluation with check-level data yet — click “Log this evaluation” to start tracking changes.")
        return
    if not changes:
        st.caption("Compared with your last logged evaluation — no check changes.")
        return

    def fmt(status):
        return "PASS" if status is True else ("FAIL" if status is False else "N/A")

    for label, prev, curr in changes:
        if curr is False and prev is not False:
            arrow = "🔴"
        elif curr is True and prev is not True:
            arrow = "🟢"
        else:
            arrow = "⚪"
        st.markdown(f"{arrow} **{label}** — {fmt(prev)} → {fmt(curr)}")


def render_departures_board(title, checks):
    def sort_key(item):
        _, ok = item
        if ok is None:
            return 1
        return 0 if not ok else 2

    row_html = ""
    for label, ok in sorted(checks, key=sort_key):
        if ok is None:
            cls, status = "board-na", "N/A"
        elif ok:
            cls, status = "board-pass", "PASS"
        else:
            cls, status = "board-fail", "FAIL"
        row_html += (
            f'<div class="board-row {cls}">'
            f'<span class="board-label">{label.upper()}</span>'
            f'<span class="board-dots"></span>'
            f'<span class="board-status">{status}</span>'
            f'</div>'
        )
    st.markdown(f'<div class="board-panel"><div class="board-title">{title}</div>{row_html}</div>', unsafe_allow_html=True)


# ---------------------------------------------------------------------
# Bulk manual data (all symbols)
# ---------------------------------------------------------------------

def render_bulk_manual_data():
    st.caption("Export everything currently saved, or upload a CSV to update promoter pledge / EPS CAGR for many symbols at once.")
    all_manual = load_manual_data()

    if all_manual:
        export_df = pd.DataFrame([
            {"symbol": symbol, "pledge": values.get("pledge", 0.0), "eps_cagr_5yr": values.get("eps_cagr_5yr", 0.0)}
            for symbol, values in all_manual.items()
        ])
        st.download_button("⬇️ Export current manual data", data=export_df.to_csv(index=False).encode("utf-8"),
                           file_name="manual_data_export.csv", mime="text/csv")
    else:
        st.caption("No manual data saved yet.")

    uploaded = st.file_uploader("Upload CSV (columns: symbol, pledge, eps_cagr_5yr)", type="csv", key="bulk_manual_upload")
    if uploaded is not None:
        try:
            upload_df = pd.read_csv(uploaded)
            upload_df.columns = [c.strip().lower() for c in upload_df.columns]
            required = {"symbol", "pledge", "eps_cagr_5yr"}
            if not required.issubset(set(upload_df.columns)):
                st.error("CSV needs columns: symbol, pledge, eps_cagr_5yr")
            else:
                st.dataframe(upload_df, use_container_width=True, hide_index=True)
                if st.button("Apply import", key="bulk_manual_apply"):
                    count = 0
                    for _, row in upload_df.iterrows():
                        save_manual_entry(str(row["symbol"]).strip().upper(), float(row["pledge"]), float(row["eps_cagr_5yr"]))
                        count += 1
                    st.success(f"Imported {count} symbol(s). Reopen a symbol above to see updated values.")
        except Exception as e:
            st.error(f"Could not read CSV: {type(e).__name__}: {str(e)[:150]}")


# ---------------------------------------------------------------------
# Main page
# ---------------------------------------------------------------------

def _load_symbol(symbol):
    """Fetches a symbol into session state. Returns True on success."""
    try:
        with st.spinner(f"Fetching {symbol}..."):
            bundle = fetch_stock_bundle(symbol)
    except ValueError as e:
        st.error(str(e))
        return False
    except Exception as e:
        st.error(f"Could not fetch data: {type(e).__name__}: {str(e)[:150]}")
        return False
    st.session_state["bundle"] = bundle
    save_last_symbol(symbol)
    recent = [x for x in st.session_state.get("recent_symbols", []) if x != symbol]
    st.session_state["recent_symbols"] = ([symbol] + recent)[:6]
    return True


def render_single_stock():
    st.subheader("🔍 Single Stock")

    # ================= 1. SEARCH + FETCH =================
    with st.expander("🔍 Search / switch stock", expanded=("bundle" not in st.session_state)):
        recent = st.session_state.get("recent_symbols", [])
        if recent:
            st.caption("Recently viewed — click to reopen")
            rcols = st.columns(6)
            for i, rs_sym in enumerate(recent):
                if rcols[i].button(rs_sym, key=f"recent_{rs_sym}"):
                    if not _load_symbol(rs_sym):
                        return

        last_symbol = load_last_symbol()
        query = st.text_input("NSE symbol", placeholder="Type a symbol or company name to search...", value=last_symbol or "")
        matches = search_universe(query) if query else []

        symbol = ""
        if matches:
            match_lookup = dict(matches)
            picked_label = st.selectbox(f"{len(matches)} match(es) — pick one", [l for l, _ in matches])
            symbol = match_lookup.get(picked_label, "")
        elif query:
            st.caption("No matches in the known universe — you can still fetch it directly below if you know the exact NSE symbol.")

        manual_symbol = st.text_input("Can't find it? Enter the NSE symbol manually",
                                      placeholder="e.g. a stock not yet in stock_universe.csv").strip().upper()
        if manual_symbol:
            symbol = manual_symbol

        fetch_clicked = st.button("Fetch", type="primary")

        if fetch_clicked and symbol:
            if not _load_symbol(symbol):
                return

    if "bundle" not in st.session_state:
        st.info(
            "**How this works**\n\n"
            "1. Type a company name or NSE symbol above, pick it from the list, and click **Fetch**.\n"
            "2. You get a plain-English answer first: is it a buy, a wait, or a skip — and why.\n"
            "3. Switch to **Detailed** view any time to see every number, chart and tool."
        )
        return

    d = st.session_state["bundle"]
    fund = d["fund"]
    sym = d["symbol"]
    price = d["current_price"]
    # yfinance sometimes returns NaN for the latest bar. If so, fall back to the
    # last valid close in the price history and repair the fields built from it.
    if price is None or price != price:
        try:
            price = round(float(d["price_history"]["Close"].dropna().iloc[-1]), 2)
            d["current_price"] = price
            hi52 = (d.get("range_52wk") or {}).get("high_52wk")
            if hi52:
                d["pct_below_high"] = round(((hi52 - price) / hi52) * 100, 2)
            if d.get("atr"):
                d["atr_pct"] = round((d["atr"] / price) * 100, 2)
        except Exception:
            st.error("Could not read a valid price for this symbol — try Fetch again in a minute.")
            return
    bank_flag = is_bank_or_nbfc(sym)

    # ================= 2. HEADER =================
    st.divider()
    hs1, hs2 = st.columns([5, 1])
    with hs1:
        st.markdown(_ticker_strip_html(sym, price, fund.get("sector"), bank_flag), unsafe_allow_html=True)
    with hs2:
        watchlisted = is_watchlisted(sym)
        if st.button("★ Watchlisted" if watchlisted else "☆ Add", key=f"watchlist_{sym}"):
            toggle_watchlist(sym)
            st.rerun()

    for warn_key in ("data_warning", "liquidity_warning"):
        if d.get(warn_key):
            st.markdown(f'<div class="warning-banner">{d[warn_key]}</div>', unsafe_allow_html=True)

    if fund.get("business_summary"):
        with st.expander("📄 About the business"):
            st.write(fund["business_summary"])
            if fund.get("website"):
                st.caption(fund["website"])

    # ================= LIVE SCORING (uses your SAVED manual values) =================
    manual_data = load_manual_data()
    saved = manual_data.get(sym, {})
    hold = load_holding_change(sym)

    checks = build_checks(
        fund, d["interest_coverage"], price, d["ema200"],
        d["rsi14"], d["macd_bull"],
        pledge=saved.get("pledge"), eps_cagr_5yr=saved.get("eps_cagr_5yr"),
        roce=d["roce"], margin_trend=d["margin_trend"],
        volume_ratio=d["volume_ratio"], rel_strength=d["rel_strength"],
        is_bank=bank_flag, piotroski=d["piotroski"], golden_cross=d["golden_cross"],
        quarterly_growth=d.get("quarterly_growth"),
        promoter_change=hold,
    )
    passed, total = score_checks(checks)
    icon, verdict_text, color, fund_rate, tech_rate = build_verdict(checks, gtt=None, current_price=price)
    sampat = build_sampat_verdict(checks, fund, bank_flag)
    pp_pct = round((passed / total) * 100) if total else 0

    prior_hist = load_history(sym)
    prev_score_pct = int(prior_hist["score_pct"].iloc[-1]) if not prior_hist.empty else None
    prev_checks = prior_hist["checks"].iloc[-1] if (not prior_hist.empty and "checks" in prior_hist.columns) else None
    has_prev_checks = bool(prev_checks)
    check_changes = diff_checks(prev_checks, checks)

    try:
        short_term_eval = evaluate_short_term(d["price_history"], d["rsi14"])
    except Exception:
        short_term_eval = None

    ev = {  # same shape the export helpers expect
        "checks": checks, "passed": passed, "total": total,
        "icon": icon, "verdict_text": verdict_text, "color": color,
        "fund_rate": fund_rate, "tech_rate": tech_rate, "sampat": sampat,
        "prev_score_pct": prev_score_pct, "check_changes": check_changes,
        "has_prev_checks": has_prev_checks, "short_term": short_term_eval,
    }

    graham = compute_graham_fair_value(price, fund.get("pe"), saved.get("eps_cagr_5yr"), d["eps_cagr_3yr_auto"])
    sections = _build_scorecard(d, fund, saved, hold, graham)
    gtt = get_gtt_distance(sym, price)
    gtt_level = gtt["nearest_gtt"] if gtt else None

# ================= 3. COMPUTE THE ANSWER =================
    gates = compute_gates(fund_rate, tech_rate, d.get("avg_traded_value_cr"), price, gtt, graham)
    fails = [label for label, ok in checks if ok is False]
    bl = build_bottom_line(sym, verdict_text, passed, total, pp_pct, gates, fails, graham, price, gtt)
    n_missing = sum([saved.get("pledge") is None, saved.get("eps_cagr_5yr") is None, hold is None])

    # Simple = the decision page. Detailed = everything below the divider as well.
    view_mode = st.radio("View", ["Simple", "Detailed"], horizontal=True, key="view_mode",
                         label_visibility="collapsed")

    render_red_flag_banner(sym, d, fund, saved, hold, bank_flag)
    render_thesis(sym)

    # ================= 4. HERO: position + answer card | score dials =================
    hero_l, hero_r = st.columns([5, 4])
    with hero_l:
        render_position_card(sym, price, d, fund, saved, fund_rate, bank_flag, graham)  # nothing if not held
        with _card():
            render_bottom_line(bl)

            if bl.get("suggest_gtt_price"):
                if st.button(f"➕ Set a GTT at ₹{bl['suggest_gtt_price']} (fair value)", key=f"quick_gtt_{sym}"):
                    add_gtt_level(sym, bl["suggest_gtt_price"])
                    st.success(f"GTT level ₹{bl['suggest_gtt_price']} added for {sym}.")
                    st.rerun()

            if short_term_eval and short_term_eval.get("decision"):
                combined = combine_pp_and_short_term(_pp_tier_from_verdict(verdict_text), short_term_eval["decision"])
                st.markdown(_combined_banner_html(combined), unsafe_allow_html=True)

            notes = []
            if n_missing:
                notes.append(f"ℹ️ {n_missing} of 3 personal inputs not entered yet — add them under ✏️ Your inputs (Detailed view) for a fuller score.")
            past_rejection = get_last_rejection(sym)
            if past_rejection:
                days_ago = days_since_rejection(sym)
                when = "today" if days_ago == 0 else f"{days_ago}d ago"
                if has_improved(sym, pp_pct, verdict_text):
                    notes.append(f"📈 Worth a second look — rejected {when} at {past_rejection['score_pct']}%, now {pp_pct}%.")
                else:
                    notes.append(f"🚫 Rejected {when} (score {past_rejection['score_pct']}%) — still {pp_pct}% today.")
            for n in notes:
                st.caption(n)

    with hero_r:
        with _card():
            gp, gs = st.columns(2)
            with gp:
                render_gauge(pp_pct, "PP FRAMEWORK", "gauge_pp", compact=True)
                st.markdown(
                    f'<div style="text-align:center; margin-top:-8px;">'
                    f'<span style="color:{color}; font-weight:700; font-size:13px;">{icon} {html.escape(verdict_text.split(" — ")[0])}</span><br>'
                    f'<span style="color:#9ca3af; font-size:11.5px;">{passed}/{total} checks</span></div>',
                    unsafe_allow_html=True,
                )
            with gs:
                render_gauge(sampat["pct"], "SAMPAT STRICT", "gauge_sampat", compact=True)
                st.markdown(
                    f'<div style="text-align:center; margin-top:-8px;">'
                    f'<span style="color:{sampat["color"]}; font-weight:700; font-size:13px;">{sampat["icon"]} {html.escape(str(sampat["text"]))}</span><br>'
                    f'<span style="color:#9ca3af; font-size:11.5px;">{sampat["passed"]}/{sampat["total"]} checks</span></div>',
                    unsafe_allow_html=True,
                )
            st.markdown(
                f'<div style="text-align:center; margin-top:6px;">'
                f'{_delta_badge_html(pp_pct, prev_score_pct)} {_completeness_badge_html(checks)}</div>',
                unsafe_allow_html=True,
            )

    # ================= 5. GATES + DEPLOY LINE + CATEGORY CHIPS =================
    render_gates(gates)
    render_deploy_line(gates)
    render_category_chips(sections, checks)
    render_what_changed(prev_score_pct, pp_pct, check_changes, has_prev_checks)

    # ================= 6. BENTO: price map | portfolio fit =================
    bl_col, br_col = st.columns([3, 2])
    with bl_col:
        with _card():
            st.markdown("**🪜 Where the price sits**")
            render_price_ladder(d, graham, gtt)
    with br_col:
        with _card():
            st.markdown("**💼 Portfolio fit**")
            render_portfolio_fit(sym, price, fund.get("sector"), gtt)

    # ================= 7. PROS / CONS (top 3 each) =================
    st.write("")
    render_bull_bear(sections, checks, limit=3)

    # ================= 8. DEPLOYMENT ADVISOR (only when a GTT is active) =================
    if gtt_level is not None:
        st.write("")
        with _card():
            render_deployment_advisor(sym, price, gtt_level, fund_rate, tech_rate)

    with st.expander("🏁 Rank vs my V13 queue"):
        render_queue_rank(sym, pp_pct)

    if view_mode == "Simple":
        return

    # ---- Detailed view continues below ----
    st.write("")
    render_kpi_strip(sections, checks, bank_flag)    # ================= 9. FULL SCORECARD =================
    st.divider()
    st.markdown("### 📋 Full scorecard")
    oc1, oc2, _sp = st.columns([2, 2, 3])
    explain = oc1.checkbox("Explain in plain English", key="explain_metrics")
    open_all = oc2.checkbox("Open all sections", value=SCORECARD_OPEN, key="open_all_sections")
    render_scorecard_sections(sections, checks, bank_flag, explain=explain, open_all=open_all)
    with st.expander("🧮 Sampat strict-mode checks"):
        render_departures_board("SAMPAT MODE", sampat["checks"])

    # ================= 10. CHARTS & VALUATION TOOLS =================
    with st.expander("📈 Charts — price, trend and category strength", expanded=CHARTS_OPEN):
        ch1, ch2 = st.columns([3, 2])
        with ch1:
            st.caption("Price with 20 / 50 / 200 EMA")
            render_price_chart(d)
        with ch2:
            st.caption("Category strength (% of scored checks passed)")
            render_category_radar(checks)

    with st.expander("🎯 Valuation tools — fair value, GTT levels, analyst view"):
        g1, g2, g3 = st.columns(3)
        with g1:
            render_graham_card(d, graham)
        with g2:
            render_gtt_card(d, use_expander=False)
        with g3:
            render_street_card(d)

    with st.expander("🧪 Piotroski F-Score breakdown"):
        render_piotroski_breakdown(d)

    # ================= 11. YOUR INPUTS =================
    with st.expander("✏️ Your inputs & notes" + ("  — some not entered yet" if n_missing else ""), expanded=n_missing > 0):
        st.caption("Checks that depend on these are skipped until you save a value. The score updates immediately after saving.")

        mc1, mc2, mc3 = st.columns([1, 1, 1])
        pledge_in = mc1.number_input("Promoter pledge %", min_value=0.0, max_value=100.0,
                                      value=float(saved.get("pledge", 0.0)), key=f"pledge_{sym}",
                                      help="Share of promoter holding pledged as loan collateral. Lower is safer; 0% is ideal.")
        eps_in = mc2.number_input("EPS CAGR % (5yr)", value=float(saved.get("eps_cagr_5yr", 0.0)), key=f"eps_{sym}",
                                   help="5-year compound growth in earnings per share. Take it from Screener.in.")
        with mc3:
            st.write("")
            if st.button("💾 Save pledge / EPS CAGR", key=f"save_manual_{sym}"):
                save_manual_entry(sym, pledge_in, eps_in)
                st.success("Saved.")
                st.rerun()

        st.caption("Shareholding from Screener.in (%) — used to spot promoters selling")
        saved_hold = hold or {}
        hc1, hc2, hc3, hc4 = st.columns(4)
        prom_now = hc1.number_input("Promoter now", min_value=0.0, max_value=100.0, value=float(saved_hold.get("promoter_now", 0.0)), key=f"pn_{sym}")
        prom_prev = hc2.number_input("Promoter prev qtr", min_value=0.0, max_value=100.0, value=float(saved_hold.get("promoter_prev", 0.0)), key=f"pp_{sym}")
        inst_now = hc3.number_input("FII+DII now", min_value=0.0, max_value=100.0, value=float(saved_hold.get("inst_now", 0.0)), key=f"in_{sym}")
        inst_prev = hc4.number_input("FII+DII prev qtr", min_value=0.0, max_value=100.0, value=float(saved_hold.get("inst_prev", 0.0)), key=f"ip_{sym}")
        if st.button("💾 Save shareholding", key=f"save_hold_{sym}"):
            save_holding_change(sym, prom_now, prom_prev, inst_now, inst_prev)
            st.success("Shareholding saved.")
            st.rerun()

        note_text = st.text_area("📝 Notes", value=load_note(sym), height=70,
                                  placeholder="Why you like/dislike this stock, what to watch for, etc.", key=f"note_{sym}")
        if st.button("💾 Save note", key=f"save_note_{sym}"):
            save_note(sym, note_text)
            st.success("Note saved.")

    # ================= 12. MORE TOOLS =================
    with st.expander("🕑 History & changes"):
        if st.button("💾 Log this evaluation", key=f"log_eval_{sym}"):
            log_evaluation(sym, passed, total, price, verdict_text, checks=checks)
            st.success("Logged to history.")
        st.caption("Scores update live. Logging saves a snapshot so you can track changes over time.")
        render_check_changes(check_changes, has_prev_checks)
        hist = load_history(sym)
        if hist.empty:
            st.caption("No history yet.")
        else:
            render_score_trend_chart(hist)
            st.dataframe(hist.drop(columns=["checks"], errors="ignore")[::-1],
                         use_container_width=True, hide_index=True)

    with st.expander("📤 Export"):
        summary_text = build_copy_summary(sym, price, ev)
        st.code(summary_text, language=None)
        st.caption("Hover the block above and click the copy icon in its top-right corner.")
        exp1, exp2 = st.columns(2)
        with exp1:
            st.download_button("⬇️ Export CSV", data=build_csv_bytes(sym, price, ev),
                               file_name=f"{sym}_evaluation.csv", mime="text/csv")
        with exp2:
            st.download_button("⬇️ Export PDF", data=build_pdf_bytes(sym, price, ev),
                               file_name=f"{sym}_evaluation.pdf", mime="application/pdf")

    with st.expander("🔎 Peer alternatives"):
        if not verdict_text.startswith("Avoid"):
            st.caption("Peer alternatives are only suggested when the PP verdict is Avoid.")
        else:
            rc1, rc2 = st.columns(2)
            with rc1:
                if st.button("🚫 Mark as rejected", key=f"reject_{sym}"):
                    log_rejection(sym, pp_pct, verdict_text)
                    st.success(f"Logged — {sym} marked rejected at {pp_pct}%.")
                    st.rerun()
            with rc2:
                find_clicked = st.button("🔎 Find peer stocks in the same sector", key=f"peers_{sym}")
            if find_clicked:
                with st.spinner("Scanning sector peers..."):
                    st.session_state["peer_suggestions"] = {"symbol": sym, "results": get_peer_suggestions(sym)}

            cached = st.session_state.get("peer_suggestions")
            if cached and cached["symbol"] == sym:
                suggestions = cached["results"]
                if not suggestions:
                    st.caption("No sector match found, or no peer scored well enough to suggest.")
                else:
                    for sg in suggestions:
                        cap_badge = f'<span style="font-size:10.5px; color:#93b4ff; background:rgba(90,138,255,0.12); border:1px solid rgba(90,138,255,0.3); border-radius:20px; padding:2px 9px; margin-left:8px;">{sg["cap_category"]}</span>' if sg.get("same_cap_tier") else ""
                        st.markdown(
                            f'<div class="cat-card momentum">'
                            f'<div style="display:flex; justify-content:space-between; align-items:center;">'
                            f'<div><b style="color:#f8f9fc; font-size:15px;">{sg["symbol"]}</b>{cap_badge} '
                            f'<span style="color:#9ca3af; font-size:12.5px;">— {sg["name"]}</span><br>'
                            f'<span style="color:{sg["color"]}; font-size:12.5px;">{sg["icon"]} {sg["verdict"]}</span></div>'
                            f'<div style="text-align:right; font-size:12.5px; color:#9ca3af;">'
                            f'₹{sg["current_price"]}<br>Fund {sg["fund_pct"]}% · Tech {sg["tech_pct"]}%</div>'
                            f'</div></div>',
                            unsafe_allow_html=True,
                        )

    with st.expander("📥 Bulk manual data (all symbols)"):
        render_bulk_manual_data()
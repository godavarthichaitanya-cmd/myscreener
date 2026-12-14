"""ui/exit_view.py - Exit Planner tab.

Reads the holdings already computed by the Portfolio tab
(st.session_state["portfolio_computed"]) and the 1-hr cached bundle, so it
adds no extra yfinance load. Click Refresh on the Portfolio tab first.
"""
from datetime import datetime

import pandas as pd
import streamlit as st

from config.buckets import BUCKETS, DEFAULT_BUCKET, LADDER_DONE
from core.exit_status import evaluate_portfolio
from core.cached_bundle import fetch_stock_bundle_cached as fetch_stock_bundle
from storage.manual_data import load_manual_data
from core.checks import build_checks
from core.verdict import build_verdict
from storage.holding_changes import load_holding_change
from storage.history import load_history, days_since_last_check
from storage.thesis import load_all as load_all_thesis

ICON = {"HOLD": "🟢", "WATCH": "🔵", "TRIM": "🟡", "REVIEW": "🟠", "EXIT": "🔴"}
GRAHAM_GROWTH_CAP = 20.0
FUND_CHECK_COUNT = 10   # verdict splits the first 10 checks as fundamentals+quality


# ---- small helpers ---------------------------------------------------------
def _score_pct(v):
    """Scores may arrive as 0-1 or 0-100 depending on core/verdict.py; return 0-100."""
    if v is None:
        return None
    return v * 100 if 0 <= v <= 1.5 else v


def _single_stock_fund_pct(sym, b, fund, saved, is_bank):
    """Fundamentals % computed with the SAME inputs the Single Stock page uses
    (saved pledge / EPS CAGR, quarterly growth, promoter change), so both pages agree.
    The Portfolio tab scores missing pledge/EPS as 0, which unfairly lowers the score."""
    checks = build_checks(
        fund, b["interest_coverage"], b["current_price"], b["ema200"], b["rsi14"], b["macd_bull"],
        pledge=saved.get("pledge"), eps_cagr_5yr=saved.get("eps_cagr_5yr"),
        roce=b["roce"], margin_trend=b["margin_trend"], volume_ratio=b["volume_ratio"],
        rel_strength=b["rel_strength"], is_bank=is_bank, piotroski=b["piotroski"],
        golden_cross=b["golden_cross"], quarterly_growth=b.get("quarterly_growth"),
        promoter_change=load_holding_change(sym),
    )
    _i, _v, _c, fund_rate, _t = build_verdict(checks, gtt=None, current_price=b["current_price"])
    return _score_pct(fund_rate)


def _first(d, *keys):
    """First non-None value among several possible key names."""
    for k in keys:
        if d.get(k) is not None:
            return d[k]
    return None


def _to_pct(v):
    """The screener already stores ROE in percent (its own check compares it to 15)."""
    return v


def _norm_de(v):
    """The screener already stores D/E in x (its own check compares it to 0.5)."""
    return v


def _graham_fv(price, pe, manual_cagr, auto_cagr):
    """Local Graham fair value (same formula as core/graham.py). Swap for
    your own function if you prefer: EPS x (8.5 + 2g), g capped at 20%."""
    if not price or not pe or pe <= 0:
        return None
    g = manual_cagr if manual_cagr and manual_cagr > 0 else auto_cagr
    if g is None:
        return None
    g = min(g, GRAHAM_GROWTH_CAP)
    eps = price / pe
    return eps * (8.5 + 2 * g)


def _fund_pct_from_checks(checks):
    sub = [s for _, s in checks[:FUND_CHECK_COUNT] if s is not None]
    return (sum(1 for s in sub if s) / len(sub) * 100) if sub else None


def _fund_history(symbol, current_pct):
    """Past fundamentals % per logged evaluation (needs checks_json in
    score_history.csv), plus the current reading if the latest logged one
    is at least a day old - so one evaluation never counts twice."""
    vals = []
    try:
        hist = load_history(symbol)
        for checks in hist.get("checks", []) if not hist.empty else []:
            if checks:
                p = _fund_pct_from_checks(checks)
                if p is not None:
                    vals.append(p)
        age = days_since_last_check(symbol)
    except Exception:
        age = None
    if current_pct is not None and (age is None or age >= 1):
        vals.append(current_pct)
    return vals


# ---- adapter ---------------------------------------------------------------
def build_holding_inputs():
    computed = st.session_state.get("portfolio_computed") or []
    rows = [r for r in computed if not r.get("error") and not r.get("skipped")]
    if not rows:
        return [], [], []

    total_value = sum(r["current_value"] for r in rows) or 1
    manual = load_manual_data()
    holdings, etfs, unmapped = [], [], []

    for r in rows:
        sym = r["symbol"]
        if r.get("is_etf"):
            etfs.append(sym)
            continue
        bucket = BUCKETS.get(sym)
        if bucket is None:
            bucket = DEFAULT_BUCKET
            unmapped.append(sym)

        try:
            b = fetch_stock_bundle(sym)      # cached 1 hr
        except Exception:
            b = {}
        fund = b.get("fund") or {}
        saved = manual.get(sym, {})
        pe = _first(fund, "pe", "trailing_pe")
        is_bank = bool(r.get("bank_flag"))
        try:
            fund_pct = _single_stock_fund_pct(sym, b, fund, saved, is_bank)
        except Exception:
            fund_pct = _score_pct(r.get("fund_rate"))

        holdings.append({
            "symbol": sym, "bucket": bucket,
            "qty": r["quantity"], "avg_price": r["avg_price"],
            "cmp": r["current_price"],
            "pe": pe,
            "roe": _to_pct(_first(fund, "roe")),
            "de": _norm_de(_first(fund, "de", "debt_to_equity", "debtToEquity")),
            "rev_growth": _first(fund, "revenue_growth_yoy", "revenue_growth"),
            "pledge": float(saved["pledge"]) if "pledge" in saved else None,
            "is_bank": is_bank,
            "fund_pct": fund_pct,
            "fund_history": _fund_history(sym, fund_pct),
            "graham_fv": None if is_bank else _graham_fv(
                r["current_price"], pe,
                float(saved.get("eps_cagr_5yr", 0) or 0),
                b.get("eps_cagr_3yr_auto")),
            "weight_pct": r["current_value"] / total_value * 100,
            "ema200": b.get("ema200"),
            "trail_stop": None,   # needs per-holding highest close since entry
            "ladder_done": LADDER_DONE.get(sym, 0),
        })
    return holdings, etfs, unmapped


# ---- UI --------------------------------------------------------------------
def render_exit_tab():
    st.subheader("🚪 Exit Planner")
    st.caption("Rules-based Hold / Trim / Review / Exit per holding. A framework to "
               "check your own judgement against, not advice. Tune thresholds in config/exit_rules.py.")

    if "portfolio_computed" not in st.session_state:
        st.info("Open the Portfolio tab and click **Refresh prices & compute** first.")
        return

    if st.button("Evaluate all holdings", type="primary"):
        holdings, etfs, unmapped = build_holding_inputs()
        st.session_state["exit_inputs"] = holdings
        st.session_state["exit_rows"] = evaluate_portfolio(holdings)
        st.session_state["exit_meta"] = (etfs, unmapped, datetime.now().strftime("%d %b %H:%M"))

    rows = st.session_state.get("exit_rows")
    if not rows:
        return
    etfs, unmapped, ts = st.session_state.get("exit_meta", ([], [], ""))
    st.caption(f"Evaluated {ts}")

    counts = pd.Series([r["status"] for r in rows]).value_counts()
    cols = st.columns(5)
    for c, s in zip(cols, ["EXIT", "REVIEW", "TRIM", "WATCH", "HOLD"]):
        c.metric(f"{ICON[s]} {s}", int(counts.get(s, 0)))

    thesis = load_all_thesis()
    df = pd.DataFrame([{
        "": ICON[r["status"]], "Symbol": r["symbol"], "Bucket": r["bucket"],
        "Status": r["status"], "Gain %": r["gain_pct"],
        "Sell %": r["sell_pct"], "Sell Qty": r["sell_qty"],
        "Next ladder": (f"₹{r['next_ladder']['price']:,.0f} (+{r['next_ladder']['gain_pct']:.0f}%)"
                        if r["next_ladder"] else "-"),
        "Why": "; ".join(s["message"] for s in r["signals"]) or "-",
        "My reason": thesis.get(r["symbol"], ""),
    } for r in rows])
    st.dataframe(df, use_container_width=True, hide_index=True)

    with st.expander("🔍 Inputs the rules actually used (check these if a status looks wrong)"):
        st.caption("If ROE, D/E or growth look off by 100x or are blank here, the planner is "
                   "reading the wrong data field, not finding a real problem.")
        inp = pd.DataFrame(st.session_state.get("exit_inputs", []))
        keep = [c for c in ["symbol", "bucket", "weight_pct", "pe", "roe", "de", "rev_growth",
                            "fund_pct", "pledge", "graham_fv", "ema200", "cmp"] if c in inp.columns]
        if not inp.empty:
            st.dataframe(inp[keep].round(2), use_container_width=True, hide_index=True)
    st.caption("EXIT = confirmed thesis break · REVIEW = look at the thesis, not a sell order · "
               "TRIM = partial profit or oversize · WATCH = note only · HOLD = nothing flagged")
    if etfs:
        st.caption(f"Skipped (ETF/fund, no PP exit rules): {', '.join(etfs)}")
    if unmapped:
        st.caption(f"Not in config/buckets.py, treated as CORE: {', '.join(unmapped)}")
    gaps = [f"{r['symbol']} ({', '.join(r['missing'])})" for r in rows
            if r["missing"] and r["bucket"] not in ("GOLD", "PSU")]
    if gaps:
        with st.expander("Holdings with missing data (those rules were skipped)"):
            st.write("; ".join(gaps))
    notes = [f"**{r['symbol']}**: {r['tax_note']}" for r in rows if r.get("tax_note")]
    if notes:
        st.caption(" | ".join(notes))
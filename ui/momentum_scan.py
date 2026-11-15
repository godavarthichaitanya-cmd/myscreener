"""
ui/momentum_scan.py   (v2)

Streamlit block for the Short Term View tab.
    from ui.momentum_scan import render_momentum_scan
    render_momentum_scan()
"""
from __future__ import annotations

import pandas as pd
import streamlit as st

from core.momentum_scan import (
    CHECK_COLS,
    DEFAULT_TRADE_AMOUNT,
    RISK_PCT,
    SHORT_TERM_POOL,
    add_decisions,
    add_sizing,
    build_plan,
    get_market_regime,
    scan_symbols,
)

# ---- Adjust these to match your stock_universe.csv ----
UNIVERSE_CSV = "stock_universe.csv"
SYMBOL_COL = "Symbol"
MCAP_COL = "MarketCapCr"

DEFAULT_WATCHLIST = (
    "NAZARA, NATCOPHARM, BLUESTARCO, MEESHO, GVT&D, ELECON, "
    "WAAREEENER, ABREL, PHOENIXLTD, PAYTM, HAL"
)

LABELS = {
    "liquid": "Liquid", "above_sma20": ">20DMA", "above_sma50": ">50DMA",
    "not_extended": "Not extended", "vol_spike": "Volume 1.5x",
    "near_high": "Near 20d high", "rsi_ok": "RSI 55-70",
}


def _load_universe(min_mcap_cr: float) -> list[str]:
    df = pd.read_csv(UNIVERSE_CSV)
    df.columns = [c.strip() for c in df.columns]
    if MCAP_COL in df.columns:
        df = df[pd.to_numeric(df[MCAP_COL], errors="coerce") >= min_mcap_cr]
    return df[SYMBOL_COL].astype(str).str.strip().tolist()


def render_momentum_scan() -> None:
    st.subheader("Momentum scan")
    st.caption(
        "Run after 3:30 pm so today's volume is complete. End-of-day data from "
        "yfinance (NSE). Rule-based signals, not investment advice."
    )

    # ---------- inputs ----------
    source = st.radio("Scan", ["My watchlist", "Universe by market cap"],
                      horizontal=True, key="mom_source")
    symbols: list[str] = []
    if source == "My watchlist":
        raw = st.text_area("Symbols (comma separated, NSE codes)",
                           value=DEFAULT_WATCHLIST, key="mom_watchlist")
        symbols = [s.strip() for s in raw.split(",") if s.strip()]
    else:
        min_mcap = st.number_input("Minimum market cap (Rs crore)", min_value=500,
                                   value=5000, step=500, key="mom_mcap")
        try:
            symbols = _load_universe(float(min_mcap))
            st.caption(f"{len(symbols)} symbols to scan (about 1 minute per 300).")
        except Exception as e:  # noqa: BLE001
            st.error(f"Could not read {UNIVERSE_CSV}: {e}")

    mode_label = st.radio(
        "Position sizing",
        ["Deploy a fixed amount", f"Risk-based ({RISK_PCT:.0%} of pool)"],
        horizontal=True, key="mom_mode",
    )
    mode = "amount" if mode_label.startswith("Deploy") else "risk"
    if mode == "amount":
        amount = st.number_input("Amount to deploy per idea (Rs)", min_value=1000,
                                 value=DEFAULT_TRADE_AMOUNT, step=1000, key="mom_amount")
        pool = float(amount)
    else:
        pool = float(st.number_input("Short-term pool (Rs)", min_value=1000,
                                     value=SHORT_TERM_POOL, step=1000, key="mom_pool"))
        amount = None

    if st.button("Run scan", type="primary", disabled=not symbols, key="mom_run"):
        bar = st.progress(0.0, text="Scanning...")

        def _cb(done: int, total: int) -> None:
            bar.progress(done / max(total, 1), text=f"Scanned {done}/{total}")

        df, no_data, failed = scan_symbols(symbols, progress_cb=_cb)
        regime = get_market_regime()
        bar.empty()
        # Session state only: a failed run is never cached as "no results".
        st.session_state["mom_result"] = (df, no_data, failed, regime)

    if "mom_result" not in st.session_state:
        return
    df, no_data, failed, regime = st.session_state["mom_result"]

    # ---------- messages ----------
    if failed:
        st.warning("Some batches failed (rate limit or network). Re-run to retry:")
        for f in failed:
            st.caption(f"- {f}")
    if no_data:
        st.caption(f"No usable data for {len(no_data)} symbols: "
                   + ", ".join(no_data[:20]) + (" ..." if len(no_data) > 20 else ""))
    if df.empty:
        st.info("No results.")
        return

    if regime is None:
        st.info("Market check: Nifty data unavailable. Look at the index yourself.")
    elif regime["above"]:
        st.success(f"Market: Nifty {regime['price']:,.0f} is above its 20-day average "
                   f"({regime['sma20']:,.0f}). Supportive.")
    else:
        st.warning(f"Market: Nifty {regime['price']:,.0f} is below its 20-day average "
                   f"({regime['sma20']:,.0f}). Deploy signals are downgraded to WAIT.")

    # ---------- decisions ----------
    df = add_sizing(df, pool=pool, mode=mode, amount=amount)
    df, decisions = add_decisions(df, regime)
    rows = {r["symbol"]: r for r in df.to_dict("records")}

    n_dep = int((df["status"] == "DEPLOY").sum())
    n_wait = int((df["status"] == "WAIT").sum())
    n_skip = int((df["status"] == "SKIP").sum())
    c1, c2, c3 = st.columns(3)
    c1.metric("Deploy", n_dep)
    c2.metric("Wait", n_wait)
    c3.metric("Skip", n_skip)

    # ---------- DEPLOY cards ----------
    if n_dep == 0:
        st.info("Nothing qualifies to deploy today. That is a valid result: "
                "no trade is better than a forced trade.")
    else:
        if n_dep > 1:
            st.caption("The amount applies per idea. If you take more than one, "
                       "split it instead of deploying the full amount in each.")
        for sym in df[df["status"] == "DEPLOY"]["symbol"]:
            with st.container(border=True):
                st.markdown(build_plan(rows[sym], decisions[sym], pool, mode, amount))

    # ---------- WAIT list ----------
    wait_df = df[df["status"] == "WAIT"]
    if not wait_df.empty:
        with st.expander(f"Wait list ({len(wait_df)}): what to wait for", expanded=True):
            for sym in wait_df["symbol"]:
                with st.container(border=True):
                    st.markdown(build_plan(rows[sym], decisions[sym], pool, mode, amount))

    # ---------- SKIP list ----------
    skip_df = df[df["status"] == "SKIP"]
    if not skip_df.empty:
        with st.expander(f"Skipped ({len(skip_df)}): reasons"):
            # Event-driven first (most important to read), then closest misses.
            skip_df = skip_df.sort_values(
                ["event_flag", "checks_passed"], ascending=[False, False])
            for sym in skip_df["symbol"].head(30):
                d = decisions[sym]
                st.markdown(f"**{sym}**: {d.headline}")
                for x in d.reasons:
                    st.caption(f"- {x}")
                if d.trigger:
                    st.caption(f"→ {d.trigger}")
            if len(skip_df) > 30:
                st.caption(f"... and {len(skip_df) - 30} more.")

    # ---------- raw numbers ----------
    with st.expander("All numbers"):
        show = df[["symbol", "status", "price", "vol_ratio", "rsi", "pct_vs_sma20",
                   "stop", "target", "qty", "capital", "loss", "gain",
                   "checks_passed"]].rename(columns={
            "symbol": "Symbol", "status": "Status", "price": "Price",
            "vol_ratio": "Vol x", "rsi": "RSI", "pct_vs_sma20": "% vs 20DMA",
            "stop": "Stop", "target": "Target (2R)", "qty": "Qty",
            "capital": "Capital", "loss": "Loss at stop", "gain": "Gain at target",
            "checks_passed": f"Filters (of {len(CHECK_COLS)})"})
        st.dataframe(show, use_container_width=True, hide_index=True)
        st.caption("Filters: " + ", ".join(LABELS[c] for c in CHECK_COLS))

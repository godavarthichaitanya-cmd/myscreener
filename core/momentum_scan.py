"""
core/momentum_scan.py   (v2)

Momentum scan + decision engine for the Short Term View tab.
Pure logic, no Streamlit imports. Run after market close (after 3:30 pm IST)
so today's volume is complete.

STEP 1  Seven filters (see CHECK_COLS)
STEP 2  Event flag: volume >= EVENT_VOL_MULT x normal usually means results/news
STEP 3  Decision: DEPLOY / WAIT / SKIP, each with reasons, cautions and a trigger
STEP 4  Trade plan: quantity, stop, target, max loss, trail and time stop

The decision is rule-based. It cannot see news or results, and the target is a
planned 2:1 level, not a probability.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Callable, Optional

import pandas as pd

# ---------------- Filter settings ----------------
MIN_PRICE = 50
MIN_AVG_VOLUME = 200_000
MAX_ABOVE_SMA20 = 1.05      # close at most 5% above the 20-day average
VOL_SPIKE_MULT = 1.5
NEAR_HIGH_PCT = 0.97        # within 3% of the 20-day closing high
RSI_MIN, RSI_MAX = 55, 70

# ---------------- Decision settings ----------------
EVENT_VOL_MULT = 4.0        # volume this high = probably results/news -> SKIP
DEPLOY_RSI_MAX = 68         # above this, wait for a cool-off even if filters pass
MAX_STOP_PCT = 7.0          # stop wider than this = too volatile for a short trade
PULLBACK_BAND = 1.02        # buy zone = 20DMA up to 20DMA x 1.02
TIME_STOP_DAYS = 10
MAX_LOSS_PCT_OF_AMOUNT = 5.0  # warn if loss at stop exceeds this % of the amount

# ---------------- Sizing settings ----------------
RISK_PCT = 0.02             # used in "risk" mode: loss at stop = 2% of pool
ATR_MULT = 1.5              # stop = entry - 1.5 x ATR(14)
TARGET_R = 2.0              # target = entry + 2 x risk per share
SHORT_TERM_POOL = 20_000
DEFAULT_TRADE_AMOUNT = 20_000

CHUNK_SIZE = 100
MIN_ROWS = 60

CHECK_COLS = [
    "liquid", "above_sma20", "above_sma50", "not_extended",
    "vol_spike", "near_high", "rsi_ok",
]


# ---------------- Indicators ----------------
def _rsi(close: pd.Series, n: int = 14) -> pd.Series:
    delta = close.diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean()
    rs = gain / loss
    return 100 - 100 / (1 + rs)


def _atr(df: pd.DataFrame, n: int = 14) -> pd.Series:
    prev_close = df["Close"].shift(1)
    tr = pd.concat(
        [
            df["High"] - df["Low"],
            (df["High"] - prev_close).abs(),
            (df["Low"] - prev_close).abs(),
        ],
        axis=1,
    ).max(axis=1)
    return tr.ewm(alpha=1 / n, adjust=False).mean()


# ---------------- Single-symbol evaluation ----------------
def evaluate_symbol(symbol: str, df: pd.DataFrame) -> Optional[dict]:
    if df is None or df.empty:
        return None
    df = df.dropna(subset=["Close", "High", "Low", "Volume"])
    if len(df) < MIN_ROWS:
        return None

    close, vol = df["Close"], df["Volume"]
    price = float(close.iloc[-1])
    sma20 = float(close.rolling(20).mean().iloc[-1])
    sma50 = float(close.rolling(50).mean().iloc[-1])
    high20 = float(close.tail(20).max())
    avg_vol20 = float(vol.iloc[:-1].tail(20).mean())   # prior 20 days
    vol_ratio = float(vol.iloc[-1]) / avg_vol20 if avg_vol20 > 0 else 0.0
    rsi = float(_rsi(close).iloc[-1])
    atr = float(_atr(df).iloc[-1])

    # bool() on every comparison: numpy.bool_ breaks `is True` checks later.
    row = {
        "symbol": symbol,
        "price": round(price, 2),
        "sma20": round(sma20, 2),
        "sma50": round(sma50, 2),
        "high20": round(high20, 2),
        "pct_vs_sma20": round((price / sma20 - 1) * 100, 1),
        "vol_ratio": round(vol_ratio, 2),
        "rsi": round(rsi, 1),
        "atr": round(atr, 2),
        "avg_vol20": int(avg_vol20),
        "liquid": bool(price >= MIN_PRICE and avg_vol20 >= MIN_AVG_VOLUME),
        "above_sma20": bool(price > sma20),
        "above_sma50": bool(price > sma50),
        "not_extended": bool(price <= sma20 * MAX_ABOVE_SMA20),
        "vol_spike": bool(vol_ratio >= VOL_SPIKE_MULT),
        "near_high": bool(price >= NEAR_HIGH_PCT * high20),
        "rsi_ok": bool(RSI_MIN <= rsi <= RSI_MAX),
        "event_flag": bool(vol_ratio >= EVENT_VOL_MULT),
    }
    row["checks_passed"] = int(sum(row[c] for c in CHECK_COLS))
    row["full_match"] = row["checks_passed"] == len(CHECK_COLS)
    return row


# ---------------- Data download ----------------
def _download_chunk(symbols: list[str]) -> dict[str, pd.DataFrame]:
    import yfinance as yf  # lazy import so tests don't need the network

    tickers = [f"{s}.NS" for s in symbols]
    data = yf.download(
        tickers, period="6mo", interval="1d", group_by="ticker",
        auto_adjust=True, threads=True, progress=False,
    )
    out: dict[str, pd.DataFrame] = {}
    if data is None or data.empty:
        return out
    if isinstance(data.columns, pd.MultiIndex):
        for sym, tkr in zip(symbols, tickers):
            if tkr in data.columns.get_level_values(0):
                sub = data[tkr].dropna(how="all")
                if not sub.empty:
                    out[sym] = sub
    else:
        out[symbols[0]] = data.dropna(how="all")
    return out


def scan_symbols(
    symbols: list[str],
    progress_cb: Optional[Callable[[int, int], None]] = None,
) -> tuple[pd.DataFrame, list[str], list[str]]:
    """Returns (results_df, no_data_symbols, failed_chunks)."""
    symbols = [s.strip().upper() for s in symbols if s and s.strip()]
    symbols = list(dict.fromkeys(symbols))
    rows: list[dict] = []
    no_data: list[str] = []
    failed: list[str] = []

    total = len(symbols)
    for i in range(0, total, CHUNK_SIZE):
        chunk = symbols[i : i + CHUNK_SIZE]
        try:
            frames = _download_chunk(chunk)
        except Exception as e:  # noqa: BLE001
            failed.append(f"{chunk[0]}..{chunk[-1]} ({type(e).__name__}: {e})")
            if progress_cb:
                progress_cb(min(i + CHUNK_SIZE, total), total)
            continue
        for sym in chunk:
            row = evaluate_symbol(sym, frames.get(sym))
            if row is None:
                no_data.append(sym)
            else:
                rows.append(row)
        if progress_cb:
            progress_cb(min(i + CHUNK_SIZE, total), total)

    return pd.DataFrame(rows), no_data, failed


def get_market_regime() -> Optional[dict]:
    """Nifty 50 vs its 20-day average. Returns None if it cannot be fetched."""
    try:
        import yfinance as yf

        d = yf.download("^NSEI", period="3mo", interval="1d",
                        auto_adjust=True, progress=False)
        if d is None or d.empty:
            return None
        close = d["Close"]
        if isinstance(close, pd.DataFrame):      # newer yfinance: 1-column frame
            close = close.iloc[:, 0]
        close = close.dropna()
        if len(close) < 25:
            return None
        price = float(close.iloc[-1])
        sma20 = float(close.tail(20).mean())
        return {"price": round(price, 2), "sma20": round(sma20, 2),
                "above": bool(price > sma20)}
    except Exception:  # noqa: BLE001
        return None


# ---------------- Position sizing ----------------
def size_position(price: float, atr: float, pool: float,
                  mode: str = "amount", amount: Optional[float] = None) -> Optional[dict]:
    """
    mode "amount": buy as many shares as `amount` allows (fixed deployment).
    mode "risk"  : qty = min(pool x RISK_PCT / stop distance, pool / price).
    """
    stop_dist = ATR_MULT * atr
    if stop_dist <= 0 or price <= 0:
        return None
    if mode == "risk":
        qty = min(math.floor(pool * RISK_PCT / stop_dist), math.floor(pool / price))
    else:
        qty = math.floor((amount or pool) / price)
    qty = max(0, int(qty))
    capital = qty * price
    loss = qty * stop_dist
    return {
        "qty": qty,
        "capital": capital,
        "stop": price - stop_dist,
        "target": price + TARGET_R * stop_dist,
        "stop_pct": stop_dist / price * 100,
        "target_pct": TARGET_R * stop_dist / price * 100,
        "loss": loss,
        "gain": qty * TARGET_R * stop_dist,
        "loss_pct_of_capital": (loss / capital * 100) if capital else 0.0,
        "trail_trigger": price + stop_dist,   # +1R: move stop to entry here
    }


def add_sizing(df: pd.DataFrame, pool: float = SHORT_TERM_POOL,
               mode: str = "amount", amount: Optional[float] = None) -> pd.DataFrame:
    if df.empty:
        return df
    df = df.copy()
    cols = {"qty": [], "capital": [], "stop": [], "target": [], "loss": [],
            "gain": [], "stop_pct": []}
    for p, a in zip(df["price"], df["atr"]):
        s = size_position(p, a, pool, mode, amount)
        if s is None:
            s = {"qty": 0, "capital": 0, "stop": p, "target": p, "loss": 0,
                 "gain": 0, "stop_pct": 0}
        for k in cols:
            cols[k].append(s[k])
    for k, v in cols.items():
        df[k] = v
    df["stop"] = df["stop"].round(2)
    df["target"] = df["target"].round(2)
    df["capital"] = df["capital"].round(0)
    df["loss"] = df["loss"].round(0)
    df["gain"] = df["gain"].round(0)
    df["stop_pct"] = df["stop_pct"].round(1)
    return df


# ---------------- Decision engine ----------------
@dataclass
class Decision:
    status: str                 # DEPLOY / WAIT / SKIP
    headline: str
    reasons: list = field(default_factory=list)
    cautions: list = field(default_factory=list)
    trigger: str = ""


def _rs(x: float) -> str:
    return f"₹{x:,.2f}"


def classify(r: dict, regime: Optional[dict] = None) -> Decision:
    sym, price, atr = r["symbol"], r["price"], r["atr"]
    stop_pct = (ATR_MULT * atr / price * 100) if price else 0.0
    lo, hi = round(r["sma20"], 2), round(r["sma20"] * PULLBACK_BAND, 2)
    s_hi = hi - ATR_MULT * atr
    t_hi = hi + TARGET_R * ATR_MULT * atr
    pullback = (
        f"Wait for a pullback into {_rs(lo)}–{_rs(hi)} (near the 20-day average). "
        f"Buying at {_rs(hi)} would put the stop near {_rs(s_hi)} "
        f"and the target near {_rs(t_hi)}."
    )

    # ----- hard SKIPs -----
    if not r["liquid"]:
        return Decision(
            "SKIP", "Too cheap or too thinly traded",
            [f"Price {_rs(price)} and average volume {r['avg_vol20']:,} are below "
             f"the minimum (₹{MIN_PRICE}, {MIN_AVG_VOLUME:,} shares). "
             "Exits can be slow and costly."])

    if r["event_flag"]:
        return Decision(
            "SKIP", "Volume spike looks event-driven",
            [f"Volume is {r['vol_ratio']}x normal (limit {EVENT_VOL_MULT}x). A spike this "
             "big usually means results, an order win, a block deal or news, "
             "not quiet buying.",
             "The day after such a move can gap either way, and an ATR stop "
             "can sit inside that day's range."],
            trigger="Read the news first. If the stock holds its gains for "
                    "2-3 sessions, scan again.")

    if not (r["above_sma20"] and r["above_sma50"]):
        which = []
        if not r["above_sma20"]:
            which.append(f"20-day average ({_rs(r['sma20'])})")
        if not r["above_sma50"]:
            which.append(f"50-day average ({_rs(r['sma50'])})")
        return Decision(
            "SKIP", "Trend is not up",
            [f"Price {_rs(price)} is below its " + " and ".join(which) +
             ". Momentum trades work with the trend, not against it."])

    fails = [c for c in CHECK_COLS if not r[c]]

    if len(fails) >= 2:
        names = {
            "not_extended": "stretched above the 20-day average",
            "vol_spike": "no volume confirmation",
            "near_high": "far from its 20-day high",
            "rsi_ok": "RSI outside 55-70",
        }
        return Decision(
            "SKIP", f"Only {r['checks_passed']} of {len(CHECK_COLS)} filters pass",
            ["Not ready: " + "; ".join(names[c] for c in fails) + "."])

    # ----- WAIT: exactly one timing filter fails -----
    if len(fails) == 1:
        c = fails[0]
        if c == "not_extended":
            return Decision(
                "WAIT", "Trend is fine, but price is stretched",
                [f"{r['pct_vs_sma20']}% above the 20-day average (limit "
                 f"{(MAX_ABOVE_SMA20 - 1) * 100:.0f}%). Chasing here gives a poor "
                 "risk-reward."], trigger=pullback)
        if c == "vol_spike":
            return Decision(
                "WAIT", "Trend is fine, but no volume confirmation",
                [f"Volume is only {r['vol_ratio']}x normal (need {VOL_SPIKE_MULT}x). "
                 "Moves without volume fail more often."],
                trigger=f"Wait for a close above {_rs(r['high20'])} on volume "
                        f"of at least {VOL_SPIKE_MULT}x normal.")
        if c == "near_high":
            return Decision(
                "WAIT", "Trend is fine, but far from its high",
                [f"Price {_rs(price)} is more than "
                 f"{(1 - NEAR_HIGH_PCT) * 100:.0f}% below its 20-day high "
                 f"({_rs(r['high20'])}), so there is no breakout yet."],
                trigger=f"Wait until it trades within {(1 - NEAR_HIGH_PCT) * 100:.0f}% "
                        f"of {_rs(r['high20'])} with rising volume.")
        if r["rsi"] > RSI_MAX:
            return Decision(
                "WAIT", "Trend is fine, but momentum is overheated",
                [f"RSI {r['rsi']} is above {RSI_MAX}. Short-term pullbacks are "
                 "common from here."], trigger=pullback)
        return Decision(
            "WAIT", "Trend is fine, but momentum is weak",
            [f"RSI {r['rsi']} is below {RSI_MIN}. Buyers are not in control yet."],
            trigger=f"Wait for RSI to cross above {RSI_MIN} with a rising price.")

    # ----- all 7 filters pass: extra gates -----
    if regime is not None and regime.get("above") is False:
        return Decision(
            "WAIT", "Stock is fine, but the market is weak",
            [f"Nifty ({regime['price']:,.0f}) is below its 20-day average "
             f"({regime['sma20']:,.0f}). Momentum trades fail more often then."],
            trigger="Wait for Nifty to close back above its 20-day average.")

    if r["rsi"] > DEPLOY_RSI_MAX:
        return Decision(
            "WAIT", "All filters pass, but RSI is near the top of the range",
            [f"RSI {r['rsi']} is close to overbought (> {RSI_MAX})."],
            trigger=pullback)

    if stop_pct > MAX_STOP_PCT:
        return Decision(
            "WAIT", "Too volatile for a tight stop",
            [f"The stop would be {stop_pct:.1f}% away (limit {MAX_STOP_PCT:.0f}%). "
             "A wide stop means a big loss if wrong."],
            trigger="Wait for the daily range to narrow, or take a smaller size.")

    # ----- DEPLOY -----
    reasons = [
        f"Trend: price {_rs(price)} is above its 20-day ({_rs(r['sma20'])}) and "
        f"50-day ({_rs(r['sma50'])}) averages.",
        f"Participation: volume is {r['vol_ratio']}x its 20-day average, so buyers "
        "are active.",
        f"Breakout zone: within {(1 - NEAR_HIGH_PCT) * 100:.0f}% of the 20-day high "
        f"({_rs(r['high20'])}).",
        f"Momentum: RSI {r['rsi']} is inside {RSI_MIN}-{RSI_MAX}: strong, not overheated.",
        f"Not stretched: {r['pct_vs_sma20']}% above the 20-day average "
        f"(limit {(MAX_ABOVE_SMA20 - 1) * 100:.0f}%).",
    ]
    if regime is not None:
        reasons.append(
            f"Market: Nifty ({regime['price']:,.0f}) is above its 20-day average "
            f"({regime['sma20']:,.0f}).")
    else:
        reasons.append("Market trend could not be checked: look at Nifty yourself.")

    cautions = []
    if r["pct_vs_sma20"] >= 4.0:
        cautions.append(
            f"Already {r['pct_vs_sma20']}% above the 20-day average (limit 5%). "
            f"A dip toward {_rs(hi)} would give a better entry; consider buying "
            "half now and half on a dip.")
    if r["vol_ratio"] < 1.8:
        cautions.append(f"Volume is only {r['vol_ratio']}x normal, so confirmation is thin.")
    if r["rsi"] >= 65:
        cautions.append(f"RSI {r['rsi']} is in the upper part of the range.")
    if stop_pct >= 5:
        cautions.append(f"The stop is {stop_pct:.1f}% away, so the loss if wrong is larger.")
    cautions.append(
        "Check results dates and news for the next few days. The scan cannot see them.")

    return Decision("DEPLOY", f"Deploy: all {len(CHECK_COLS)} filters pass",
                    reasons, cautions)


def add_decisions(df: pd.DataFrame, regime: Optional[dict] = None
                  ) -> tuple[pd.DataFrame, dict[str, Decision]]:
    """Adds status/headline columns. Returns (df, {symbol: Decision})."""
    if df.empty:
        return df, {}
    df = df.copy()
    decisions = {row["symbol"]: classify(row, regime) for row in df.to_dict("records")}
    df["status"] = df["symbol"].map(lambda s: decisions[s].status)
    df["headline"] = df["symbol"].map(lambda s: decisions[s].headline)
    order = {"DEPLOY": 0, "WAIT": 1, "SKIP": 2}
    df["_o"] = df["status"].map(order)
    df = df.sort_values(["_o", "vol_ratio"], ascending=[True, False]).drop(columns="_o")
    return df.reset_index(drop=True), decisions


# ---------------- Trade plan text ----------------
def build_plan(r: dict, d: Decision, pool: float,
               mode: str = "amount", amount: Optional[float] = None) -> str:
    """Markdown trade plan for one row."""
    sym = r["symbol"]
    if d.status != "DEPLOY":
        lines = [f"### {d.status}: {sym}", f"**{d.headline}**", ""]
        lines += [f"- {x}" for x in d.reasons]
        if d.trigger:
            lines += ["", f"**What would change this:** {d.trigger}"]
        return "\n".join(lines)

    s = size_position(r["price"], r["atr"], pool, mode, amount)
    if s is None or s["qty"] < 1:
        return (f"### WAIT: {sym}\nOne share costs more than the amount you set "
                f"({_rs(r['price'])}), so there is nothing to deploy.")

    lines = [
        f"### DEPLOY: {sym}",
        f"**Buy** about **{s['qty']} shares** near {_rs(r['price'])} "
        f"(≈ ₹{s['capital']:,.0f})",
        f"**Stop-loss** {_rs(s['stop'])} (−{s['stop_pct']:.1f}%) → max loss ≈ "
        f"₹{s['loss']:,.0f} ({s['loss_pct_of_capital']:.1f}% of the amount)",
        f"**Target** {_rs(s['target'])} (+{s['target_pct']:.1f}%) → gain ≈ "
        f"₹{s['gain']:,.0f}  (reward : risk = {TARGET_R:.0f} : 1)",
        f"**Trail:** once price reaches {_rs(s['trail_trigger'])}, move the stop "
        "up to your entry price.",
        f"**Time stop:** if neither level is hit within {TIME_STOP_DAYS} trading days, "
        "exit and re-scan. Also exit if Nifty closes below its 20-day average.",
        "",
        "**Why deploy**",
    ]
    lines += [f"- {x}" for x in d.reasons]

    cautions = list(d.cautions)
    if s["loss_pct_of_capital"] > MAX_LOSS_PCT_OF_AMOUNT:
        cautions.insert(
            0, f"Loss at the stop is {s['loss_pct_of_capital']:.1f}% of the amount "
               f"(over {MAX_LOSS_PCT_OF_AMOUNT:.0f}%). Consider a smaller size.")
    lines += ["", "**Watch-outs**"] + [f"- {x}" for x in cautions]
    lines += ["", "_The target is a planned 2:1 level based on recent volatility "
                  "(ATR), not a prediction or a probability. Rule-based, not advice._"]
    return "\n".join(lines)
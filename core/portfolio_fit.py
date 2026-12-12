"""
core/portfolio_fit.py — how one stock fits your ACTUAL portfolio.

Two layers, so the page stays fast:

  basic_fit()    INSTANT. Reads your holdings only: shares held, avg price,
                 P&L %, whether the symbol is in your V13 queue.

  compute_fit()  Needs a current price + sector for EVERY holding, so it makes
                 one price call and one fundamentals call per holding (both are
                 already cached for 1hr in data/fetch.py). First run can take
                 10-30 seconds with ~20 holdings; after that it is instant for
                 the rest of the hour. The UI only calls it after you click.

WHERE HOLDINGS COME FROM (first one that yields rows wins):
  1. portfolio_holdings.csv — looked for at the path in storage.portfolio, then
     in ./, ./data, ./storage, ./storage/data, then any subfolder up to 3 deep.
     Column names are flexible:
       symbol   : symbol / ticker / stock / scrip
       quantity : quantity / qty / shares / units
       avg price: avg_price / avg price / average_price / avg_cost / buy_price
  2. storage.portfolio helpers (get_portfolio_symbols + get_held_qty), if the CSV
     can't be used.

Nothing here caches a failure: a holding whose price can't be fetched is simply
listed as "excluded" for that run and retried next time.

Tune the two alert levels below to match how you size positions.
"""

import os

import pandas as pd

try:
    from storage.portfolio import HOLDINGS_CSV
except Exception:
    HOLDINGS_CSV = "portfolio_holdings.csv"

try:
    from config.queue import CORE_V13_QUEUE
except Exception:
    CORE_V13_QUEUE = []

from data.fetch import get_current_price, fetch_fundamentals, fetch_price_history

# Alert levels (percent of total portfolio value) — adjust to your own rules
POSITION_WARN_PCT = 10.0   # one stock above this share of the portfolio
SECTOR_WARN_PCT = 30.0     # one sector above this share of the portfolio

_SYMBOL_COLS = ["symbol", "ticker", "stock", "scrip"]
_QTY_COLS = ["quantity", "qty", "shares", "units"]
_AVG_COLS = ["avg_price", "avg price", "average_price", "average price", "avg_cost", "avg cost", "buy_price", "buy price"]
_FILE_NAME = "portfolio_holdings.csv"


def _pick(columns, options):
    for o in options:
        if o in columns:
            return o
    return None


def find_holdings_file():
    """Returns (path_or_None, list_of_places_checked)."""
    candidates = [
        HOLDINGS_CSV, _FILE_NAME,
        os.path.join("data", _FILE_NAME),
        os.path.join("storage", _FILE_NAME),
        os.path.join("storage", "data", _FILE_NAME),
    ]
    checked = []
    for c in candidates:
        if c not in checked:
            checked.append(c)
    for c in checked:
        if os.path.isfile(c):
            return c, checked

    for root, dirs, files in os.walk("."):
        dirs[:] = [d for d in dirs if not d.startswith(".")
                   and d not in ("venv", "env", "node_modules", "__pycache__", "site-packages")]
        if root.count(os.sep) >= 3:
            dirs[:] = []
        if _FILE_NAME in files:
            return os.path.join(root, _FILE_NAME), checked
    return None, checked


def load_holdings_info():
    """
    {rows: [{symbol, quantity, avg_price|None}], source: str|None,
     problem: str|None, columns: [...]} — `problem` explains an empty result.
    """
    path, checked = find_holdings_file()
    info = {"rows": [], "source": None, "problem": None, "columns": []}

    if path:
        try:
            df = pd.read_csv(path)
        except Exception as e:
            info["problem"] = f"Found {os.path.abspath(path)} but couldn't read it ({type(e).__name__})."
        else:
            df.columns = [str(c).strip().lower() for c in df.columns]
            info["columns"] = list(df.columns)
            sc, qc, ac = _pick(df.columns, _SYMBOL_COLS), _pick(df.columns, _QTY_COLS), _pick(df.columns, _AVG_COLS)
            if sc and qc:
                rows = []
                for _, r in df.iterrows():
                    sym = str(r[sc]).strip().upper()
                    qty = pd.to_numeric(r[qc], errors="coerce")
                    if not sym or sym == "NAN" or pd.isna(qty) or qty <= 0:
                        continue
                    avg = pd.to_numeric(r[ac], errors="coerce") if ac else float("nan")
                    rows.append({"symbol": sym, "quantity": float(qty),
                                 "avg_price": None if pd.isna(avg) or avg <= 0 else float(avg)})
                if rows:
                    info["rows"], info["source"] = rows, os.path.abspath(path)
                else:
                    info["problem"] = f"Found {os.path.abspath(path)} but no rows with a symbol and a positive quantity."
            else:
                info["problem"] = (f"Found {os.path.abspath(path)} but it needs a symbol column and a quantity column. "
                                   f"Columns seen: {', '.join(df.columns)}.")

    if not info["rows"]:  # fallback: the app's own storage helpers
        try:
            from storage.portfolio import get_portfolio_symbols, get_held_qty
            rows = []
            for sym in get_portfolio_symbols():
                q = get_held_qty(sym)
                if q and q > 0:
                    rows.append({"symbol": str(sym).strip().upper(), "quantity": float(q), "avg_price": None})
            if rows:
                info.update(rows=rows, source="storage.portfolio", problem=None)
        except Exception:
            pass

    if not info["rows"] and info["problem"] is None:
        info["problem"] = ("Couldn't find your holdings file. Looked for: "
                           + ", ".join(checked) + " (and subfolders).")
    return info


def load_holdings():
    return load_holdings_info()["rows"]


def _in_queue(symbol):
    try:
        return symbol.upper() in {str(s).strip().upper() for s in CORE_V13_QUEUE}
    except Exception:
        return False


def basic_fit(symbol, price):
    """Instant, no network. Always safe to call on every render."""
    info = load_holdings_info()
    holdings = info["rows"]
    mine = next((h for h in holdings if h["symbol"] == symbol.upper()), None)

    qty = mine["quantity"] if mine else 0
    avg = mine["avg_price"] if mine else None
    value = qty * price if qty else 0.0
    pnl_pct = ((price / avg) - 1) * 100 if (avg and qty) else None

    return {
        "file_found": bool(holdings),
        "holdings_count": len(holdings),
        "source": info["source"],
        "problem": info["problem"],
        "held_qty": int(qty) if qty == int(qty) else qty,
        "avg_price": avg,
        "value": value,
        "pnl_pct": pnl_pct,
        "in_queue": _in_queue(symbol),
    }


def _valid_price(symbol):
    """
    A usable positive price, or None. yfinance can return NaN for the latest bar,
    so a NaN from get_current_price falls back to the last valid close in the
    price history. Never raises.
    """
    try:
        p = float(get_current_price(symbol))
        if p == p and p > 0:
            return p
    except Exception:
        pass
    try:
        closes = fetch_price_history(symbol)["Close"].dropna()
        if not closes.empty:
            p = float(closes.iloc[-1])
            if p == p and p > 0:
                return p
    except Exception:
        pass
    return None


def _snapshot(holdings):
    """Current price + sector per holding. Failures are left as None, never cached."""
    rows = []
    for h in holdings:
        price = _valid_price(h["symbol"])
        sector = None
        try:
            sector = fetch_fundamentals(h["symbol"]).get("sector")
        except Exception:
            pass
        rows.append({"symbol": h["symbol"], "quantity": h["quantity"], "price": price, "sector": sector})
    return rows


def compute_fit(symbol, price, sector, extra_investment=0.0):
    """
    Portfolio weight and sector weight for `symbol`, now and after adding
    `extra_investment` rupees. Returns None when there are no holdings at all
    and nothing is being added.
    """
    symbol = symbol.upper()
    if price is None or price != price or price <= 0:  # NaN / missing price for this stock
        price = _valid_price(symbol) or 0.0
    holdings = load_holdings()
    if not holdings and not extra_investment:
        return None

    rows = _snapshot(holdings)
    excluded = [r["symbol"] for r in rows if r["price"] is None]
    priced = [r for r in rows if r["price"] is not None]

    held_qty = next((r["quantity"] for r in rows if r["symbol"] == symbol), 0)
    this_value = held_qty * price

    others = [r for r in priced if r["symbol"] != symbol]
    others_total = sum(r["quantity"] * r["price"] for r in others)
    total_now = others_total + this_value

    same_sector = [r for r in others if sector and r["sector"] == sector]
    sector_now = sum(r["quantity"] * r["price"] for r in same_sector) + (this_value if sector else 0.0)
    sector_count = len(same_sector) + (1 if (held_qty and sector) else 0)

    total_after = total_now + extra_investment
    this_after = this_value + extra_investment
    sector_after = (sector_now + extra_investment) if sector else None

    def pct(part, whole):
        return (part / whole) * 100 if whole and whole > 0 else None

    return {
        "total_now": total_now,
        "weight_now": pct(this_value, total_now),
        "weight_after": pct(this_after, total_after),
        "sector": sector,
        "sector_now": pct(sector_now, total_now) if sector else None,
        "sector_after": pct(sector_after, total_after) if sector else None,
        "sector_holdings": sector_count,
        "excluded": excluded,
        "position_warn": POSITION_WARN_PCT,
        "sector_warn": SECTOR_WARN_PCT,
    }
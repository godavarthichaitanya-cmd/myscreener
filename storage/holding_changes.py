"""
storage/holding_changes.py — manually entered shareholding changes
(promoter + FII/DII, current vs previous quarter), one row per symbol.
Kept separate from manual_data.csv so the pledge/EPS CAGR bulk import
and save_manual_entry() signature stay untouched.
"""
import csv
import os

HOLDING_CSV = "holding_changes.csv"
_COLUMNS = ["symbol", "promoter_now", "promoter_prev", "inst_now", "inst_prev"]


def _read_all() -> dict:
    if not os.path.exists(HOLDING_CSV):
        return {}
    out = {}
    with open(HOLDING_CSV, newline="") as f:
        for row in csv.DictReader(f):
            try:
                out[row["symbol"].upper()] = {k: float(row[k]) for k in _COLUMNS[1:]}
            except (KeyError, ValueError):
                continue
    return out


def load_holding_change(symbol: str):
    """Returns the saved dict for this symbol, or None if never entered."""
    return _read_all().get(symbol.upper())


def save_holding_change(symbol, promoter_now, promoter_prev, inst_now, inst_prev):
    data = _read_all()
    data[symbol.upper()] = {
        "promoter_now": promoter_now, "promoter_prev": promoter_prev,
        "inst_now": inst_now, "inst_prev": inst_prev,
    }
    with open(HOLDING_CSV, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=_COLUMNS)
        w.writeheader()
        for sym, vals in data.items():
            w.writerow({"symbol": sym, **vals})
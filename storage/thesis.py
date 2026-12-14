"""storage/thesis.py - one-line 'why I own / want this' per symbol (thesis.csv)."""
import csv
import os

THESIS_CSV = "thesis.csv"


def load_all():
    if not os.path.exists(THESIS_CSV):
        return {}
    out = {}
    with open(THESIS_CSV, "r", newline="", encoding="utf-8") as f:
        for row in csv.reader(f):
            if len(row) >= 2:
                out[row[0]] = row[1]
    return out


def load_thesis(symbol):
    return load_all().get(symbol, "")


def save_thesis(symbol, text):
    data = load_all()
    text = (text or "").strip()
    if text:
        data[symbol] = text
    else:
        data.pop(symbol, None)
    with open(THESIS_CSV, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        for s, t in data.items():
            w.writerow([s, t])
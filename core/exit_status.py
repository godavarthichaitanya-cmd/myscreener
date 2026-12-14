"""Sell-side evaluation: Exit / Review / Trim / Watch / Hold per holding.

Pure logic, plain dict in, plain dict out. Missing data (None) never triggers
a rule. Statuses mean:
  EXIT    hard thesis break confirmed by weak numbers - decide to sell
  REVIEW  thesis needs a look (hard flag, or 2+ soft flags) - not a sell order
  TRIM    take partial profit / cut oversize position
  WATCH   one soft flag or a valuation/weight note - no action
  HOLD    nothing flagged (or bucket has no rule-based exit)
"""
from __future__ import annotations
from config import exit_rules as R

RANK = {"HOLD": 0, "WATCH": 1, "TRIM": 2, "REVIEW": 3, "EXIT": 4}


def _s(rule, kind, msg, sell_pct=0):
    return {"rule": rule, "kind": kind, "message": msg, "sell_pct": sell_pct}


def evaluate_exit(h: dict) -> dict:
    bucket = (h.get("bucket") or "").upper()
    cmp_, qty, avg = h.get("cmp"), h.get("qty"), h.get("avg_price")
    gain_pct = (cmp_ / avg - 1) * 100 if cmp_ and avg else None
    base = {"symbol": h.get("symbol"), "bucket": bucket,
            "gain_pct": None if gain_pct is None else round(gain_pct, 1),
            "next_ladder": None, "signals": [], "tax_note": None, "missing": []}

    if bucket in R.SKIP_BUCKETS:
        note = "Permanent hold" if bucket == "GOLD" else "Exit handled by your staged GTT plan"
        return {**base, "status": "HOLD", "sell_pct": 0, "sell_qty": 0,
                "signals": [_s("skip", "WATCH", note)]}

    hard, soft, trims, watch, extra_review = [], [], [], [], []
    missing = []

    # ---- thesis: hard flags ----
    hist = h.get("fund_history") or []
    if len(hist) >= R.FUND_AVOID_STREAK and all(x < R.FUND_AVOID_PCT for x in hist[-R.FUND_AVOID_STREAK:]):
        hard.append(_s("streak", "HARD",
            f"Fundamentals below {R.FUND_AVOID_PCT}% in last {R.FUND_AVOID_STREAK} logged evaluations"))
    pledge = h.get("pledge")
    if pledge is not None and pledge > R.PLEDGE_MAX:
        hard.append(_s("pledge", "HARD", f"Promoter pledge {pledge:.1f}%"))

    # ---- thesis: soft flags ----
    fp = h.get("fund_pct")
    if fp is not None and fp < R.FUND_AVOID_PCT:
        soft.append(_s("fund_now", "SOFT", f"Fundamentals score {fp:.0f}% now"))
    roe = h.get("roe")
    if roe is None: missing.append("roe")
    elif roe < R.ROE_HOLD_MIN:
        soft.append(_s("roe", "SOFT", f"ROE {roe:.1f}% < {R.ROE_HOLD_MIN:.0f}%"))
    if not h.get("is_bank"):
        de = h.get("de")
        if de is None: missing.append("de")
        elif de > R.DE_HOLD_MAX:
            soft.append(_s("de", "SOFT", f"D/E {de:.2f}x > {R.DE_HOLD_MAX}x"))
    rg = h.get("rev_growth")
    if rg is not None and rg < R.REV_GROWTH_HOLD_MIN:
        soft.append(_s("growth", "SOFT", f"Revenue growth {rg:.1f}% < {R.REV_GROWTH_HOLD_MIN:.0f}%"))

    # ---- valuation: TRIM only if BOTH rich PE and well above Graham FV ----
    pe, fv = h.get("pe"), h.get("graham_fv")
    rich_pe = pe is not None and pe > R.PE_TRIM_ABOVE
    over = (cmp_ / fv - 1) * 100 if (fv and cmp_ and not h.get("is_bank")) else None
    if rich_pe and over is not None and over >= R.FV_TRIM_ABOVE_PCT:
        pct = R.TRIM_HEAVY if over >= R.FV_TRIM_HEAVY_PCT else R.TRIM_LIGHT
        trims.append(_s("valuation", "TRIM",
            f"PE {pe:.0f}x and CMP {over:.0f}% above Graham FV", pct))
    elif rich_pe:
        watch.append(_s("pe", "WATCH", f"PE {pe:.0f}x is rich"))
    elif over is not None and over >= R.FV_TRIM_ABOVE_PCT:
        watch.append(_s("fv", "WATCH", f"CMP {over:.0f}% above Graham FV (formula is harsh on compounders)"))

    # ---- profit ladder (Growth / Satellite only) ----
    if bucket in R.LADDER_BUCKETS and avg:
        done = h.get("ladder_done") or 0
        for i, (g, sell) in enumerate(R.LADDER):
            if i < done:
                continue
            if gain_pct is not None and gain_pct >= g:
                trims.append(_s("ladder", "TRIM", f"Ladder step {i+1}: +{g:.0f}% from cost", sell))
            else:
                base["next_ladder"] = {"step": i + 1, "gain_pct": g,
                                       "price": round(avg * (1 + g / 100), 2), "sell_pct": sell}
                break

    # ---- position size ----
    w = h.get("weight_pct")
    if w is not None and qty:
        if w > R.WEIGHT_TRIM_PCT:
            trims.append(_s("cap", "TRIM", f"Weight {w:.1f}% > {R.WEIGHT_TRIM_PCT:.0f}% cap",
                            round((w - R.WEIGHT_TRIM_PCT) / w * 100)))
        elif w > R.WEIGHT_WATCH_PCT:
            watch.append(_s("weight", "WATCH", f"Weight {w:.1f}% (above {R.WEIGHT_WATCH_PCT:.0f}%)"))

    # ---- satellite trend ----
    if bucket == "SATELLITE" and cmp_:
        e200, ts = h.get("ema200"), h.get("trail_stop")
        if e200 and cmp_ < e200:
            extra_review.append(_s("sat_ema", "REVIEW", f"Below 200 EMA ({e200:.1f})"))
        if ts and cmp_ < ts:
            extra_review.append(_s("sat_trail", "REVIEW", f"Below ATR trailing stop ({ts:.1f})"))

    # ---- aggregate ----
    if hard and (len(soft) >= 2 or len(hard) >= 2):
        status = "EXIT"
    elif hard or len(soft) >= 2 or extra_review:
        status = "REVIEW"
    elif trims:
        status = "TRIM"
    elif watch or soft:
        status = "WATCH"
    else:
        status = "HOLD"

    # one soft flag is shown as a note
    signals = hard + soft + extra_review + trims + watch

    ladder_total = sum(s["sell_pct"] for s in trims if s["rule"] == "ladder")
    other_max = max([s["sell_pct"] for s in trims if s["rule"] != "ladder"] + [0])
    sell_pct = 100 if status == "EXIT" else (min(100, max(ladder_total, other_max)) if status == "TRIM" else 0)
    sell_qty = int(round(qty * sell_pct / 100)) if qty and sell_pct else 0

    if sell_qty and h.get("holding_days") is not None:
        d = h["holding_days"]
        base["tax_note"] = (f"Short-term holding ({d}d); LTCG after {R.LTCG_DAYS - d} more days"
                            if d < R.LTCG_DAYS else "Long-term holding")

    return {**base, "status": status, "sell_pct": sell_pct, "sell_qty": sell_qty,
            "signals": signals, "missing": sorted(set(missing))}


def evaluate_portfolio(holdings):
    return sorted((evaluate_exit(h) for h in holdings), key=lambda r: -RANK[r["status"]])
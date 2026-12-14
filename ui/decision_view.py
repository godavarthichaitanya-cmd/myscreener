"""
ui/decision_view.py - the 'simple view' building blocks for the Single Stock page.

  render_red_flag_banner       red banner, only when something is actually wrong
  render_thesis          your one-line reason for the stock (edit in place)
  render_position_card   if you OWN the stock: position + Exit Planner status (else renders nothing)
  render_deploy_line     one-line answer under the four gates: OK to deploy / blocked by X
  render_category_chips  5 colour-coded areas; pick one to see only its checks
  render_what_changed    score change + checks that flipped since your last logged evaluation
  render_queue_rank      rank vs your V13 queue, from last logged scores (no fetching)

Nothing here touches scoring. It only reads what single_stock.py already computed.
"""
import html

import streamlit as st

from ui.visuals import GREEN, AMBER, RED, GREY, BLUE, _norm_rate
from storage.thesis import load_thesis, save_thesis
from storage.history import load_history
from config.buckets import BUCKETS, DEFAULT_BUCKET, LADDER_DONE
from core.exit_status import evaluate_exit
from ui.exit_view import _first, _fund_history

try:
    from config.queue import CORE_V13_QUEUE
except Exception:
    CORE_V13_QUEUE = []

ORANGE = "#fb923c"
STATUS_COLOR = {"HOLD": GREEN, "WATCH": BLUE, "TRIM": AMBER, "REVIEW": ORANGE, "EXIT": RED}
STATUS_ICON = {"HOLD": "🟢", "WATCH": "🔵", "TRIM": "🟡", "REVIEW": "🟠", "EXIT": "🔴"}

CATEGORIES = {
    "Valuation": ["PE under 25x", "PEG under 1.0x"],
    "Balance sheet": ["D/E under 0.5x", "Interest coverage above 5x", "FCF positive"],
    "Quality": ["Piotroski F-Score >= 7", "Promoter holding stable (QoQ)", "Promoter pledge 0%"],
    "Growth": ["ROE above 15%", "ROCE above 15%", "Revenue growth above 10%",
               "Operating margin expanding (3yr)", "Latest quarter YoY growth positive", "EPS CAGR above 12%"],
    "Momentum": ["Price above 200 EMA", "RSI in 40-60 zone", "MACD bullish",
                 "Volume confirms move (>1.2x avg)", "Outperforming Nifty (3mo)", "Golden cross (50DMA > 200DMA)"],
}


def _strip(border, bg, body_html):
    st.markdown(
        f'<div style="border-left:5px solid {border}; background:{bg}; border-radius:10px; '
        f'padding:10px 16px; margin-bottom:10px;">{body_html}</div>',
        unsafe_allow_html=True,
    )


# ---------------------------------------------------------------------
# 1. Red flags (only when needed)
# ---------------------------------------------------------------------
def render_red_flag_banner(sym, d, fund, saved, hold, bank_flag):
    flags = []
    pledge = saved.get("pledge")
    if pledge is not None and pledge > 0:
        flags.append(f"Promoter pledge is {pledge:g}% (ideal is 0%)")
    if hold and hold.get("promoter_now") is not None and hold.get("promoter_prev") is not None:
        drop = hold["promoter_prev"] - hold["promoter_now"]
        if hold["promoter_prev"] > 0 and drop > 1:
            flags.append(f"Promoters sold {drop:.1f} points of their holding last quarter")
    if not bank_flag:
        ic = d.get("interest_coverage")
        if ic is not None and ic < 1.5:
            flags.append(f"Interest coverage only {ic:.1f}x: profit barely covers interest")
        de = fund.get("de")
        if de is not None and de > 2:
            flags.append(f"Debt/Equity is {de:.1f}x: heavily borrowed")
        fcf = fund.get("fcf")
        if fcf is not None and fcf < 0:
            flags.append("Free cash flow is negative")
    p = d.get("piotroski")
    if p and p.get("score") is not None and p["score"] <= 3:
        flags.append(f"Piotroski F-Score is {p['score']}/{p['max_score']} (weak financial health)")
    if not flags:
        return
    items = "".join(f'<div style="font-size:12.5px; color:#fecaca; margin:2px 0;">• {html.escape(f)}</div>' for f in flags[:4])
    if len(flags) > 4:
        items += f'<div style="font-size:11.5px; color:#9ca3af;">+ {len(flags) - 4} more</div>'
    _strip(RED, "rgba(248,113,113,0.10)",
           f'<div style="font-weight:700; color:{RED}; margin-bottom:2px;">🚩 Red flags</div>{items}')


# ---------------------------------------------------------------------
# 2. Thesis
# ---------------------------------------------------------------------
def render_thesis(sym):
    saved = load_thesis(sym)
    if saved:
        st.markdown(
            f'<div style="color:#c4c8d6; font-size:13.5px; margin:2px 0 6px 2px;">'
            f'💭 <b>My reason:</b> {html.escape(saved)}</div>', unsafe_allow_html=True)
    with st.expander("✍️ Edit my reason" if saved else "✍️ Add my reason for this stock"):
        txt = st.text_input("In one line: why do I want or own this?", value=saved,
                            key=f"thesis_{sym}", max_chars=160)
        if st.button("💾 Save reason", key=f"thesis_save_{sym}"):
            save_thesis(sym, txt)
            st.rerun()


# ---------------------------------------------------------------------
# 3. Position card (only if you own it)
# ---------------------------------------------------------------------
def _action_text(res, qty):
    s = res["status"]
    why = "; ".join(x["message"] for x in res["signals"][:3])
    if s == "HOLD":
        return "Nothing flagged. Keep holding."
    if s == "WATCH":
        return f"Keep holding, but watch: {why}."
    if s == "TRIM":
        return f"Consider selling {res['sell_qty']} of your {qty} shares ({res['sell_pct']}%): {why}."
    if s == "REVIEW":
        return f"Re-check why you own it: {why}."
    return f"Thesis looks broken: {why}."


def render_position_card(sym, price, d, fund, saved, fund_rate, bank_flag, graham):
    """Returns the exit-planner result dict if the stock is held, else None (renders nothing)."""
    try:
        from core.portfolio_fit import basic_fit
        b = basic_fit(sym, price)
    except Exception:
        return None
    qty = b.get("held_qty")
    if not qty:
        return None

    fund_pct = _norm_rate(fund_rate)
    holding = {
        "symbol": sym, "bucket": BUCKETS.get(sym, DEFAULT_BUCKET),
        "qty": qty, "avg_price": b.get("avg_price"), "cmp": price,
        "pe": _first(fund, "pe", "trailing_pe"),
        "roe": fund.get("roe"), "de": _first(fund, "de", "debt_to_equity"),
        "rev_growth": _first(fund, "revenue_growth_yoy", "revenue_growth"),
        "pledge": saved.get("pledge"), "is_bank": bank_flag,
        "fund_pct": fund_pct, "fund_history": _fund_history(sym, fund_pct),
        "graham_fv": (graham or {}).get("fair_value"),
        "weight_pct": None,                      # needs a full portfolio price pull; skipped here
        "ema200": d.get("ema200"), "trail_stop": None,
        "ladder_done": LADDER_DONE.get(sym, 0),
    }
    res = evaluate_exit(holding)
    color = STATUS_COLOR[res["status"]]

    avg = b.get("avg_price")
    pnl = b.get("pnl_pct")
    line1 = f"You hold <b>{qty}</b> shares"
    if avg:
        line1 += f" · avg ₹{avg:,.2f}"
    if pnl is not None:
        line1 += f" · P&amp;L <b style='color:{GREEN if pnl >= 0 else RED};'>{pnl:+.1f}%</b>"

    thesis = load_thesis(sym)
    reminder = ""
    if thesis and res["status"] != "HOLD":
        reminder = (f'<div style="font-size:12px; color:#9ca3af; margin-top:6px;">'
                    f'💭 Your reason was: {html.escape(thesis)}</div>')

    _strip(color, "rgba(255,255,255,0.04)",
           f'<div style="font-size:11px; color:#9ca3af; letter-spacing:0.5px; font-weight:700;">YOUR POSITION</div>'
           f'<div style="font-size:20px; font-weight:800; color:{color};">{STATUS_ICON[res["status"]]} {res["status"]}</div>'
           f'<div style="font-size:13px; color:#d1d5db; margin-top:2px;">{line1}</div>'
           f'<div style="font-size:13px; color:#e5e7eb; margin-top:6px;">{html.escape(_action_text(res, qty))}</div>'
           f'{reminder}')
    return res


# ---------------------------------------------------------------------
# 4. Deploy line (answer under the four gates)
# ---------------------------------------------------------------------
def render_deploy_line(gates):
    blocked = [n for n, s, _ in gates if s is False]
    unknown = [n for n, s, _ in gates if s is None]
    if not blocked and not unknown:
        _strip(GREEN, "rgba(74,222,128,0.10)",
               f'<b style="color:{GREEN};">✅ OK to deploy</b> <span style="color:#d1d5db;">— all four gates are open.</span>')
    elif not blocked:
        _strip(AMBER, "rgba(251,191,36,0.08)",
               f'<b style="color:{AMBER};">No gate is failing</b> <span style="color:#d1d5db;">'
               f'but I cannot check: {html.escape(", ".join(unknown))}.</span>')
    else:
        detail = next(dt for n, s, dt in gates if n == blocked[0])
        _strip(RED, "rgba(248,113,113,0.08)",
               f'<b style="color:{RED};">⛔ Not yet — blocked by {html.escape(" + ".join(blocked))}</b>'
               f'<div style="font-size:12.5px; color:#d1d5db; margin-top:2px;">{html.escape(blocked[0])}: {html.escape(detail)}</div>')


# ---------------------------------------------------------------------
# 5. Category chips
# ---------------------------------------------------------------------
def render_category_chips(sections, checks):
    check_map = {label: ok for label, ok in checks}
    lookup = {}
    for _t, rows in sections:
        for metric, value, rule, label in rows:
            if label:
                lookup[label] = (metric, value, rule)

    stats = {}
    for cat, labels in CATEGORIES.items():
        scored = [check_map[l] for l in labels if l in check_map and check_map[l] is not None]
        stats[cat] = (sum(1 for x in scored if x), len(scored))

    def chip(cat):
        p, t = stats[cat]
        if t == 0:
            return f"⚪ {cat}"
        pct = p / t * 100
        return f"{'🟢' if pct >= 75 else ('🟡' if pct >= 50 else '🔴')} {cat} {p}/{t}"

    st.markdown("**Check areas** — pick one to see only its checks")
    choice = st.radio("Check areas", ["Close"] + list(CATEGORIES), horizontal=True, key="cat_choice",
                      format_func=lambda c: "✕ Close" if c == "Close" else chip(c),
                      label_visibility="collapsed")
    if choice == "Close":
        return
    for label in CATEGORIES[choice]:
        if label not in check_map:
            continue
        ok = check_map[label]
        mark = "➖" if ok is None else ("✅" if ok else "❌")
        metric, value, rule = lookup.get(label, (label, "", ""))
        st.markdown(f"{mark} **{metric}**: {value}  \n<span style='color:#9ca3af; font-size:12px;'>rule: {rule}</span>",
                    unsafe_allow_html=True)


# ---------------------------------------------------------------------
# 6. What changed
# ---------------------------------------------------------------------
def render_what_changed(prev_score_pct, pp_pct, changes, has_prev_checks):
    if prev_score_pct is None:
        return
    diff = pp_pct - prev_score_pct
    color = GREEN if diff > 0 else (RED if diff < 0 else GREY)
    arrow = "▲" if diff > 0 else ("▼" if diff < 0 else "–")
    flipped = [(l, p, c) for l, p, c in (changes or []) if p != c][:5]

    def f(x):
        return "PASS" if x is True else ("FAIL" if x is False else "N/A")

    body = (f'<b style="color:{color};">{arrow} Score {prev_score_pct}% → {pp_pct}%</b> '
            f'<span style="color:#9ca3af; font-size:12px;">since your last logged check</span>')
    if flipped:
        body += "".join(
            f'<div style="font-size:12.5px; color:#e5e7eb; margin-top:2px;">'
            f'{"🟢" if c is True else ("🔴" if c is False else "⚪")} {html.escape(l)}: {f(p)} → {f(c)}</div>'
            for l, p, c in flipped)
    elif has_prev_checks:
        body += '<div style="font-size:12.5px; color:#9ca3af; margin-top:2px;">No individual check changed.</div>'
    _strip(color, "rgba(255,255,255,0.03)", body)


# ---------------------------------------------------------------------
# 7. Queue rank
# ---------------------------------------------------------------------
def render_queue_rank(sym, pp_pct):
    if not CORE_V13_QUEUE:
        st.caption("No queue found (config/queue.py CORE_V13_QUEUE).")
        return
    st.caption("Ranks by each stock's LAST LOGGED score (no live fetching). This stock uses today's live score.")
    if not st.button("🏁 Rank now", key=f"rank_{sym}"):
        return
    rows, missing = [], []
    for s in CORE_V13_QUEUE:
        if s == sym:
            continue
        h = load_history(s)
        if h is None or h.empty:
            missing.append(s)
        else:
            rows.append((s, int(h["score_pct"].iloc[-1])))
    rows.append((sym, pp_pct))
    rows.sort(key=lambda r: -r[1])
    rank = [r[0] for r in rows].index(sym) + 1
    st.markdown(f"**{sym} ranks {rank} of {len(rows)}** in your queue by score.")
    st.dataframe([{"Rank": i + 1, "Symbol": ("▶ " + s) if s == sym else s, "Score %": sc}
                  for i, (s, sc) in enumerate(rows)], use_container_width=True, hide_index=True)
    if missing:
        st.caption(f"No logged score yet: {', '.join(missing)}")
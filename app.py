"""
app.py — thin entrypoint. Single Stock, Batch, Compare, Portfolio,
Alerts, Signals, Short Term View, and Reference are wired up so far;
Mutual Funds comes back in a later step once this core pipeline is
confirmed working end to end.

NAVIGATION NOTE: back on streamlit-option-menu (the plain-HTML/query-
param version didn't land well). Tightened as far as this approach
technically allows: streamlit-option-menu renders inside an iframe —
a genuinely separate embedded document — and Streamlit wraps every
element (including that iframe) in its own container that carries a
default top/bottom margin. Targeting the iframe's own CSS (the
previous pass) doesn't touch that outer wrapper margin. This pass
targets the wrapper itself via `div.element-container:has(iframe)`,
which pulls the whole component block up/together instead.

Caveat: :has() is a modern CSS selector (Chrome/Edge 105+, Safari 15.4+,
Firefox 121+) — on an older browser this rule is silently ignored and
you'd see the previous (slightly larger) gap again, not a broken page.

Batch's "⚖️ Go to Compare" button still uses the same nav_target
handoff as before — see the manual_select block below, unchanged from
the last option_menu pass.
"""

import streamlit as st
from streamlit_option_menu import option_menu

from ui.styles import inject_custom_css
from ui.single_stock import render_single_stock
from ui.batch import render_batch_tab
from ui.compare import render_compare_tab
from ui.portfolio import render_portfolio_tab
from ui.alerts import render_alerts_tab
from ui.signals import render_signals_tab
from ui.reference import render_reference_tab
from ui.short_term_view import render_short_term_view_tab
from ui.momentum_scan import render_momentum_scan
from ui.exit_view import render_exit_tab

st.set_page_config(page_title="My Screener", layout="wide", page_icon="📊")
inject_custom_css()

st.markdown(
    """
    <style>
    .block-container {
        padding-top: 1.25rem !important;
        padding-bottom: 1rem !important;
    }
    .app-header {
        display: flex;
        align-items: center;
        gap: 10px;
        margin-bottom: 0px;   /* was 10px — the wrapper rule below now owns the spacing */
        padding-left: 2px;
    }
    .app-header .logo {
        font-size: 26px;
        line-height: 1;
    }
    .app-header .title {
        font-size: 25px;
        font-weight: 800;
        color: #f8f9fc;
        letter-spacing: -0.4px;
        line-height: 1;
    }
    /* The actual fix: target the wrapper Streamlit puts around the
       option_menu iframe (not the iframe itself) and pull its default
       top margin up so it sits close to the header above. Modern
       browsers only — see NAVIGATION NOTE. */
    div.element-container:has(> iframe) {
        margin-top: -18px !important;
        margin-bottom: -6px !important;
    }
    </style>
    """,
    unsafe_allow_html=True,
)
st.markdown('<div class="app-header"><span class="logo">📊</span><span class="title">My Screener</span></div>', unsafe_allow_html=True)

PAGES = ["Single Stock", "Batch", "Compare", "Portfolio", "Alerts", "Signals", "Short Term View", "Reference", "Exit Planner"]
# Bootstrap icon names (streamlit-option-menu uses the Bootstrap Icons set,
# not emoji) — swap any of these for whatever fits better at
# https://icons.getbootstrap.com/
ICONS = ["search", "list-task", "bar-chart-line", "briefcase", "bell", "broadcast", "lightning", "book", "box-arrow-right"]

# Translate a pending nav_target (set by Batch's "Go to Compare" button,
# or anywhere else that wants to force a page jump) into an index for
# manual_select. Popped so it only fires once.
manual_index = None
if "nav_target" in st.session_state:
    target = st.session_state.pop("nav_target")
    if target in PAGES:
        manual_index = PAGES.index(target)

active_page = option_menu(
    menu_title=None,
    options=PAGES,
    icons=ICONS,
    orientation="horizontal",
    manual_select=manual_index,
    default_index=0,
    key="active_page_menu",
    styles={
        "container": {
            "padding": "5px",
            "background-color": "#12121f",
            "border": "1px solid #2d2d44",
            "border-radius": "10px",
            "width": "100%",
            "box-shadow": "0 4px 16px rgba(0,0,0,0.25)",
        },
        "icon": {"color": "#93b4ff", "font-size": "13px"},
        "nav-link": {
            "font-size": "13px",
            "font-weight": "500",
            "text-align": "center",
            "flex-grow": "1",
            "margin": "0px 3px",
            "padding": "9px 6px",
            "border-radius": "7px",
            "color": "#9ca3af",
            "--hover-color": "#1c1c2e",
        },
        "nav-link-selected": {
            "background-color": "#5a8aff",
            "color": "#f8f9fc",
            "font-weight": "700",
            "box-shadow": "0 2px 10px rgba(90,138,255,0.35)",
        },
    },
)

if active_page == "Single Stock":
    render_single_stock()
elif active_page == "Batch":
    render_batch_tab()
elif active_page == "Compare":
    render_compare_tab()
elif active_page == "Portfolio":
    render_portfolio_tab()
elif active_page == "Alerts":
    render_alerts_tab()
elif active_page == "Signals":
    render_signals_tab()
elif active_page == "Short Term View":
    render_short_term_view_tab()
    render_momentum_scan()
elif active_page == "Reference":
    render_reference_tab()
elif active_page == "Exit Planner":
    render_exit_tab()
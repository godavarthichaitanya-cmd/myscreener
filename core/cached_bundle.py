"""
core/cached_bundle.py - cached wrapper around core/bundle.py's fetch_stock_bundle(),
used by every tab instead of calling fetch_stock_bundle() directly.

CACHE RULE: a bundle whose fundamentals came back completely empty (P/E, ROE, D/E
and revenue growth all missing) is NOT cached. That pattern means Yahoo's summary
endpoint failed (typical on shared cloud IPs) rather than the stock genuinely
having no data. Caching it would freeze "N/A" on screen for a full hour even after
Yahoo recovers. The individual fetchers underneath are still cached on success, so
a retry only repeats the part that failed.
"""

import streamlit as st
from core.bundle import fetch_stock_bundle as _fetch_stock_bundle_uncached

_KEY_FIELDS = ("pe", "roe", "de", "revenue_growth_yoy")


class _IncompleteBundle(Exception):
    """Carries a fundamentals-less bundle out of the cached function so it is NOT cached."""
    def __init__(self, bundle):
        super().__init__("fundamentals missing")
        self.bundle = bundle


def _fundamentals_missing(bundle):
    fund = (bundle or {}).get("fund") or {}
    return all(fund.get(k) is None for k in _KEY_FIELDS)


@st.cache_data(ttl=3600, show_spinner=False)
def _fetch_complete_bundle(symbol):
    bundle = _fetch_stock_bundle_uncached(symbol)
    if _fundamentals_missing(bundle):
        raise _IncompleteBundle(bundle)      # exceptions are never cached by st.cache_data
    return bundle


def fetch_stock_bundle_cached(symbol):
    try:
        return _fetch_complete_bundle(symbol)
    except _IncompleteBundle as e:
        return e.bundle
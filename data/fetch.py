import yfinance as yf
import pandas as pd
import streamlit as st

# ---------------------------------------------------------------------------
# CACHE-POISONING PATTERN USED THROUGHOUT THIS FILE
# ---------------------------------------------------------------------------
# Every yfinance-backed fetcher below is split into two functions:
#   1. A cached "_raw" function that does the actual network call. If
#      something goes wrong (rate limit, network blip, bad symbol), it lets
#      the exception propagate UNCAUGHT. st.cache_data only ever caches a
#      successful return value, never an exception — so a transient failure
#      is retried on the very next call instead of being locked in as a
#      false "no data" result for the full 1hr cache TTL.
#   2. An uncached public wrapper that calls the _raw function and catches
#      the exception, returning a safe fallback (None or an all-None dict)
#      ONLY at this outer, uncached layer.
# This split matters: if the fallback were built and returned *inside* the
# cached function, a single bad fetch (e.g. a mid-run rate limit) would get
# cached as if it were a genuine "no data" result for a real, healthy stock
# for up to an hour. Keep this pattern for any new fetcher added here.
# ---------------------------------------------------------------------------


@st.cache_data(ttl=3600)
def fetch_price_history(symbol: str, period: str = "1y") -> pd.DataFrame:
    ticker = f"{symbol.upper()}.NS"
    stock = yf.Ticker(ticker)
    df = stock.history(period=period)
    if df.empty or "Close" not in df:
        raise ValueError(f"Symbol '{symbol.upper()}' not found on NSE. Check the spelling.")
    df = df.dropna(subset=["Close"])   # drop incomplete bars (NaN close)
    if df.empty:
        raise ValueError(f"No valid price data for '{symbol.upper()}' right now. Try again shortly.")
    return df


@st.cache_data(ttl=3600)
def get_current_price(symbol: str) -> float:
    ticker = f"{symbol.upper()}.NS"
    stock = yf.Ticker(ticker)
    recent_data = stock.history(period="5d")
    if recent_data.empty or "Close" not in recent_data:
        raise ValueError(f"Symbol '{symbol.upper()}' not found on NSE. Check the spelling.")
    closes = recent_data["Close"].dropna()   # skip a NaN latest bar
    if closes.empty:
        raise ValueError(f"No valid price for '{symbol.upper()}' right now. Try again shortly.")
    return round(float(closes.iloc[-1]), 2)


@st.cache_data(ttl=3600)
def _fetch_fundamentals_raw(symbol: str) -> dict:
    """
    Pulls the core fundamentals bundle from yfinance's `.info` payload:
    PE, ROE, D/E, PEG (falling back to a manually estimated PEG from PE
    and earnings growth if yfinance doesn't supply one directly), revenue
    growth, free cash flow (and whether it's positive), dividend yield,
    sector/industry classification, and business summary text.
    See the module docstring above for why exceptions propagate uncaught
    here rather than being swallowed inside this cached function.
    """
    ticker = f"{symbol.upper()}.NS"
    stock = yf.Ticker(ticker)
    info = stock.info
    if not info:
        raise ValueError(f"No info returned for {symbol}")

    de_raw = info.get("debtToEquity")
    de_ratio = round(de_raw / 100, 2) if de_raw is not None else None

    fcf = info.get("freeCashflow")
    ocf = info.get("operatingCashflow")

    peg = info.get("pegRatio")
    peg_estimated = False
    if peg is None:
        pe = info.get("trailingPE")
        growth = info.get("earningsGrowth")
        if pe is not None and growth is not None and growth > 0:
            peg = round(pe / (growth * 100), 2)
            peg_estimated = True
    elif peg is not None:
        peg = round(peg, 2)

    div_yield_raw = info.get("dividendYield")
    div_yield = round(div_yield_raw, 2) if div_yield_raw is not None else None

    return {
        "pe": round(info.get("trailingPE"), 2) if info.get("trailingPE") else None,
        "roe": round(info.get("returnOnEquity") * 100, 2) if info.get("returnOnEquity") else None,
        "de": de_ratio,
        "peg": peg,
        "peg_estimated": peg_estimated,
        "revenue_growth_yoy": round(info.get("revenueGrowth") * 100, 2) if info.get("revenueGrowth") else None,
        "fcf": fcf,
        "ocf": ocf,
        "fcf_positive": fcf is not None and fcf > 0,
        "insider_holding_proxy": round(info.get("heldPercentInsiders") * 100, 2) if info.get("heldPercentInsiders") else None,
        "dividend_yield": div_yield,
        "sector": info.get("sector"),
        "industry": info.get("industry"),
        "business_summary": info.get("longBusinessSummary"),
        "employees": info.get("fullTimeEmployees"),
        "website": info.get("website"),
    }


# ---------------------------------------------------------------------------
# STATEMENT-BASED FALLBACK for the fundamentals bundle
# ---------------------------------------------------------------------------
# Yahoo's `.info` summary is the endpoint most often blocked/throttled on
# shared cloud IPs (e.g. Streamlit Community Cloud), while price history and
# financial statements usually still work. When `.info` fails or comes back
# without any of the key fields, P/E, ROE, D/E, revenue growth and FCF are
# ESTIMATED from the statements instead. Same cache-poisoning rule as above:
# the _raw function lets errors propagate (never cached); the public wrapper
# catches them.

_KEY_FIELDS = ("pe", "roe", "de", "revenue_growth_yoy")
_FALLBACK_FIELDS = ("pe", "roe", "de", "revenue_growth_yoy", "fcf", "ocf")


def _num(x):
    try:
        v = float(x)
        return None if v != v else v
    except Exception:
        return None


def _newest_first(df):
    if df is None or getattr(df, "empty", True):
        return None
    try:
        return df.sort_index(axis=1, ascending=False)
    except Exception:
        return df


def _row(df, names):
    if df is None:
        return None
    for n in names:
        if n in df.index:
            return df.loc[n]
    return None


def _first_val(df, names, pos=0):
    r = _row(df, names)
    if r is None or len(r) <= pos:
        return None
    return _num(r.iloc[pos])


@st.cache_data(ttl=3600)
def _fetch_fundamentals_from_statements_raw(symbol: str) -> dict:
    stock = yf.Ticker(f"{symbol.upper()}.NS")
    fin = _newest_first(stock.financials)
    bs = _newest_first(stock.balance_sheet)
    cf = _newest_first(stock.cashflow)
    qis = _newest_first(stock.quarterly_income_stmt)
    if fin is None and bs is None:
        raise ValueError(f"No statements returned for {symbol}")

    hist = stock.history(period="5d")
    price = None
    if hist is not None and not hist.empty and "Close" in hist:
        closes = hist["Close"].dropna()
        if not closes.empty:
            price = float(closes.iloc[-1])

    ni_names = ["Net Income", "Net Income Common Stockholders"]

    # Net income: trailing 4 quarters if available, else latest annual
    ni = None
    q_ni = _row(qis, ni_names)
    if q_ni is not None and len(q_ni) >= 4:
        vals = [_num(v) for v in q_ni.iloc[:4]]
        if all(v is not None for v in vals):
            ni = sum(vals)
    if ni is None:
        ni = _first_val(fin, ni_names)

    # Shares for EPS
    shares = (_first_val(qis, ["Diluted Average Shares", "Basic Average Shares"])
              or _first_val(fin, ["Diluted Average Shares", "Basic Average Shares"])
              or _first_val(bs, ["Ordinary Shares Number", "Share Issued"]))

    pe = None
    if price and ni and shares and ni > 0:
        pe = round(price / (ni / shares), 2)

    # Equity, ROE, D/E
    eq_names = ["Stockholders Equity", "Common Stock Equity"]
    eq0, eq1 = _first_val(bs, eq_names, 0), _first_val(bs, eq_names, 1)
    eqs = [e for e in (eq0, eq1) if e is not None and e > 0]
    roe = round(ni / (sum(eqs) / len(eqs)) * 100, 2) if (ni is not None and eqs) else None

    debt = _first_val(bs, ["Total Debt"])
    de = round(debt / eq0, 2) if (debt is not None and eq0 and eq0 > 0) else None

    # Revenue growth: latest quarter vs same quarter last year, else latest annual YoY
    rev_names = ["Total Revenue", "Operating Revenue"]
    growth = None
    q_rev = _row(qis, rev_names)
    if q_rev is not None and len(q_rev) >= 5:
        a, b = _num(q_rev.iloc[0]), _num(q_rev.iloc[4])
        if a is not None and b and b > 0:
            growth = round((a / b - 1) * 100, 2)
    if growth is None:
        a, b = _first_val(fin, rev_names, 0), _first_val(fin, rev_names, 1)
        if a is not None and b and b > 0:
            growth = round((a / b - 1) * 100, 2)

    # Cash flow
    ocf = _first_val(cf, ["Operating Cash Flow", "Cash Flow From Continuing Operating Activities"])
    fcf = _first_val(cf, ["Free Cash Flow"])
    if fcf is None and ocf is not None:
        capex = _first_val(cf, ["Capital Expenditure"])
        if capex is not None:
            fcf = ocf + capex      # capex is reported as a negative number

    return {"pe": pe, "roe": roe, "de": de, "revenue_growth_yoy": growth, "fcf": fcf, "ocf": ocf}


def fetch_fundamentals(symbol: str) -> dict:
    """
    Public, uncached entry point. Uses Yahoo's `.info` summary when it works.
    If it fails (or has none of the key fields), fills P/E, ROE, D/E, revenue
    growth and FCF from the financial statements and tags the result with
    data_source = "statements (estimated)". Otherwise returns an all-None dict
    of the same shape. `data_source` is "info" for a normal result.
    """
    empty_result = {
        "pe": None, "roe": None, "de": None, "peg": None, "peg_estimated": False,
        "revenue_growth_yoy": None, "fcf": None, "ocf": None,
        "fcf_positive": False, "insider_holding_proxy": None,
        "dividend_yield": None, "sector": None, "industry": None,
        "business_summary": None, "employees": None, "website": None,
        "data_source": None,
    }
    result = None
    try:
        result = _fetch_fundamentals_raw(symbol)
    except Exception:
        result = None

    if result is not None and any(result.get(k) is not None for k in _KEY_FIELDS):
        result = dict(result)
        result["data_source"] = "info"
        return result

    base = dict(result) if result else dict(empty_result)
    base.setdefault("data_source", None)
    try:
        fb = _fetch_fundamentals_from_statements_raw(symbol)
    except Exception:
        fb = None
    if fb and any(fb.get(k) is not None for k in _FALLBACK_FIELDS):
        for k in _FALLBACK_FIELDS:
            if base.get(k) is None and fb.get(k) is not None:
                base[k] = fb[k]
        base["fcf_positive"] = base.get("fcf") is not None and base["fcf"] > 0
        base["data_source"] = "statements (estimated)"
    return base
    
@st.cache_data(ttl=3600)
def _fetch_interest_coverage_raw(symbol: str):
    """
    Interest Coverage = EBIT / interest expense — how many times over a
    company's operating profit could cover its interest payments. Tries
    a couple of possible yfinance row-name variants since financial
    statement labeling isn't perfectly standardized across companies.
    Returns None when the rows genuinely aren't present (e.g. banks
    report this differently) — that's a legitimate result, not a failure.
    """
    ticker = f"{symbol.upper()}.NS"
    stock = yf.Ticker(ticker)
    financials = stock.financials
    ebit = None
    interest_expense = None
    for row_name in ["EBIT", "Operating Income"]:
        if row_name in financials.index:
            ebit = financials.loc[row_name].iloc[0]
            break
    for row_name in ["Interest Expense", "Interest Expense Non Operating"]:
        if row_name in financials.index:
            interest_expense = abs(financials.loc[row_name].iloc[0])
            break
    if ebit is not None and interest_expense not in (None, 0):
        return round(ebit / interest_expense, 2)
    return None


def fetch_interest_coverage(symbol: str):
    """Uncached wrapper — see module docstring for the cache-poisoning fix pattern."""
    try:
        return _fetch_interest_coverage_raw(symbol)
    except Exception:
        return None


@st.cache_data(ttl=3600)
def _fetch_roce_raw(symbol: str):
    """
    ROCE = EBIT / Capital Employed, where Capital Employed = Total Assets
    minus Current Liabilities. A truer efficiency measure than ROE alone
    since it accounts for the total capital base (debt + equity), so it
    can't be flattered purely by leverage the way ROE sometimes can.
    """
    ticker = f"{symbol.upper()}.NS"
    stock = yf.Ticker(ticker)
    financials = stock.financials
    balance_sheet = stock.balance_sheet

    ebit = None
    for row_name in ["EBIT", "Operating Income"]:
        if row_name in financials.index:
            ebit = financials.loc[row_name].iloc[0]
            break

    total_assets = None
    current_liabilities = None
    for row_name in ["Total Assets"]:
        if row_name in balance_sheet.index:
            total_assets = balance_sheet.loc[row_name].iloc[0]
            break
    for row_name in ["Current Liabilities", "Total Current Liabilities"]:
        if row_name in balance_sheet.index:
            current_liabilities = balance_sheet.loc[row_name].iloc[0]
            break

    if ebit is not None and total_assets is not None and current_liabilities is not None:
        capital_employed = total_assets - current_liabilities
        if capital_employed > 0:
            return round((ebit / capital_employed) * 100, 2)
    return None


def fetch_roce(symbol: str):
    """Uncached wrapper — see module docstring for the cache-poisoning fix pattern."""
    try:
        return _fetch_roce_raw(symbol)
    except Exception:
        return None


@st.cache_data(ttl=3600)
def _fetch_margin_trend_raw(symbol: str):
    """
    Compares operating margin (Operating Income / Revenue) today against
    the same figure 3 annual periods ago, to see whether profitability
    per rupee of sales is expanding or eroding over time — revenue can
    grow while margins quietly shrink from competition or rising costs.
    Needs at least 4 annual periods of data (yfinance's typical depth);
    returns None for newer listings that don't have that history yet.
    """
    ticker = f"{symbol.upper()}.NS"
    stock = yf.Ticker(ticker)
    financials = stock.financials
    op_income_row = None
    for row_name in ["Operating Income"]:
        if row_name in financials.index:
            op_income_row = financials.loc[row_name]
            break
    revenue_row = None
    for row_name in ["Total Revenue", "Operating Revenue"]:
        if row_name in financials.index:
            revenue_row = financials.loc[row_name]
            break

    if op_income_row is None or revenue_row is None:
        return None
    if len(op_income_row) < 4 or len(revenue_row) < 4:
        return None

    margin_now = op_income_row.iloc[0] / revenue_row.iloc[0]
    margin_3yr_ago = op_income_row.iloc[3] / revenue_row.iloc[3]

    if pd.isna(margin_now) or pd.isna(margin_3yr_ago):
        return None

    change = round((margin_now - margin_3yr_ago) * 100, 2)
    return {
        "margin_now": round(margin_now * 100, 2),
        "margin_3yr_ago": round(margin_3yr_ago * 100, 2),
        "change_pts": change,
    }


def fetch_margin_trend(symbol: str):
    """Uncached wrapper — see module docstring for the cache-poisoning fix pattern."""
    try:
        return _fetch_margin_trend_raw(symbol)
    except Exception:
        return None


def fetch_volume_confirmation(df: pd.DataFrame):
    """
    Compares today's trading volume against the trailing 20-day average
    volume (excluding today itself) to check whether a price move is
    backed by real conviction or happening on thin, unconvincing volume.
    Operates on an already-fetched price DataFrame — no network call of
    its own, so there's no cache-poisoning risk here; left uncached.
    """
    try:
        if len(df) < 21:
            return None
        recent_volume = df["Volume"].iloc[-1]
        avg_volume_20d = df["Volume"].iloc[-21:-1].mean()
        if avg_volume_20d == 0:
            return None
        return round(recent_volume / avg_volume_20d, 2)
    except Exception:
        return None


@st.cache_data(ttl=3600)
def _fetch_relative_strength_raw(symbol: str, period: str = "3mo"):
    """
    Compares a stock's own price return over `period` against the Nifty
    50's (^NSEI) return over the same window, isolating genuine stock-
    specific outperformance from the stock simply drifting up because the
    whole market is up.
    """
    ticker = f"{symbol.upper()}.NS"
    stock_df = yf.Ticker(ticker).history(period=period)
    nifty_df = yf.Ticker("^NSEI").history(period=period)

    if stock_df.empty or nifty_df.empty:
        return None

    stock_return = ((stock_df["Close"].iloc[-1] - stock_df["Close"].iloc[0]) / stock_df["Close"].iloc[0]) * 100
    nifty_return = ((nifty_df["Close"].iloc[-1] - nifty_df["Close"].iloc[0]) / nifty_df["Close"].iloc[0]) * 100

    return {
        "stock_return": round(stock_return, 2),
        "nifty_return": round(nifty_return, 2),
        "outperformance": round(stock_return - nifty_return, 2),
    }


def fetch_relative_strength(symbol: str, period: str = "3mo"):
    """Uncached wrapper — see module docstring for the cache-poisoning fix pattern."""
    try:
        return _fetch_relative_strength_raw(symbol, period)
    except Exception:
        return None


@st.cache_data(ttl=3600)
def _fetch_piotroski_score_raw(symbol: str):
    """
    Simplified 9-point Piotroski F-Score — a balance-sheet and earnings-
    quality checklist covering profitability (positive/improving ROA,
    cash-backed earnings), leverage (decreasing debt, improving current
    ratio), and operating efficiency (no dilution, improving gross margin
    and asset turnover). Each of the 9 criteria only counts toward the
    score if its underlying data is actually available for this stock —
    the returned score is out of however many criteria could be computed
    (max_score), not always a fixed 9, so a newer/thinly-covered stock
    naturally gets a smaller denominator rather than a misleading fail.
    """
    ticker = f"{symbol.upper()}.NS"
    stock = yf.Ticker(ticker)
    financials = stock.financials
    balance_sheet = stock.balance_sheet
    cashflow = stock.cashflow

    if financials.empty or balance_sheet.empty:
        return None

    points = 0
    max_points = 0
    breakdown = []

    def get_row(df, names):
        for n in names:
            if n in df.index:
                return df.loc[n]
        return None

    net_income = get_row(financials, ["Net Income"])
    total_assets = get_row(balance_sheet, ["Total Assets"])
    ocf = get_row(cashflow, ["Operating Cash Flow", "Cash Flow From Continuing Operating Activities"])
    current_assets = get_row(balance_sheet, ["Current Assets", "Total Current Assets"])
    current_liab = get_row(balance_sheet, ["Current Liabilities", "Total Current Liabilities"])
    long_term_debt = get_row(balance_sheet, ["Long Term Debt", "Total Debt"])
    shares = get_row(financials, ["Diluted Average Shares", "Basic Average Shares"])
    revenue = get_row(financials, ["Total Revenue", "Operating Revenue"])
    gross_profit = get_row(financials, ["Gross Profit"])

    # 1. Positive ROA (Net Income / Total Assets > 0) — is the company profitable at all, per rupee of assets?
    if net_income is not None and total_assets is not None and len(net_income) > 0 and len(total_assets) > 0:
        max_points += 1
        roa = net_income.iloc[0] / total_assets.iloc[0]
        if roa > 0:
            points += 1
        breakdown.append(("Positive ROA", roa > 0))

    # 2. Positive Operating Cash Flow — is the core business actually generating cash, not just accounting profit?
    if ocf is not None and len(ocf) > 0:
        max_points += 1
        ok = ocf.iloc[0] > 0
        if ok:
            points += 1
        breakdown.append(("Positive operating cash flow", ok))

    # 3. ROA improving YoY — is profitability-per-asset getting better, not just positive?
    if net_income is not None and total_assets is not None and len(net_income) > 1 and len(total_assets) > 1:
        max_points += 1
        roa_now = net_income.iloc[0] / total_assets.iloc[0]
        roa_prev = net_income.iloc[1] / total_assets.iloc[1]
        ok = roa_now > roa_prev
        if ok:
            points += 1
        breakdown.append(("ROA improving YoY", ok))

    # 4. OCF > Net Income — earnings quality check: is reported profit backed by real cash, or inflated by non-cash items?
    if ocf is not None and net_income is not None and len(ocf) > 0 and len(net_income) > 0:
        max_points += 1
        ok = ocf.iloc[0] > net_income.iloc[0]
        if ok:
            points += 1
        breakdown.append(("OCF exceeds net income (quality)", ok))

    # 5. Leverage decreasing — is long-term debt shrinking relative to total assets?
    if long_term_debt is not None and total_assets is not None and len(long_term_debt) > 1 and len(total_assets) > 1:
        max_points += 1
        lev_now = long_term_debt.iloc[0] / total_assets.iloc[0]
        lev_prev = long_term_debt.iloc[1] / total_assets.iloc[1]
        ok = lev_now < lev_prev
        if ok:
            points += 1
        breakdown.append(("Leverage decreasing YoY", ok))

    # 6. Current ratio improving — is short-term liquidity (ability to cover near-term liabilities) getting healthier?
    if current_assets is not None and current_liab is not None and len(current_assets) > 1 and len(current_liab) > 1:
        max_points += 1
        cr_now = current_assets.iloc[0] / current_liab.iloc[0]
        cr_prev = current_assets.iloc[1] / current_liab.iloc[1]
        ok = cr_now > cr_prev
        if ok:
            points += 1
        breakdown.append(("Current ratio improving", ok))

    # 7. No significant share dilution — has the company avoided issuing a meaningful number of new shares (1% tolerance)?
    if shares is not None and len(shares) > 1:
        max_points += 1
        ok = shares.iloc[0] <= shares.iloc[1] * 1.01
        if ok:
            points += 1
        breakdown.append(("No significant share dilution", ok))

    # 8. Gross margin improving — is per-unit profitability before overhead getting better?
    if gross_profit is not None and revenue is not None and len(gross_profit) > 1 and len(revenue) > 1:
        max_points += 1
        gm_now = gross_profit.iloc[0] / revenue.iloc[0]
        gm_prev = gross_profit.iloc[1] / revenue.iloc[1]
        ok = gm_now > gm_prev
        if ok:
            points += 1
        breakdown.append(("Gross margin improving", ok))

    # 9. Asset turnover improving — is the company generating more revenue per rupee of assets over time (operating efficiency)?
    if revenue is not None and total_assets is not None and len(revenue) > 1 and len(total_assets) > 1:
        max_points += 1
        at_now = revenue.iloc[0] / total_assets.iloc[0]
        at_prev = revenue.iloc[1] / total_assets.iloc[1]
        ok = at_now > at_prev
        if ok:
            points += 1
        breakdown.append(("Asset turnover improving", ok))

    if max_points == 0:
        return None

    return {"score": points, "max_score": max_points, "breakdown": breakdown}


def fetch_piotroski_score(symbol: str):
    """Uncached wrapper — see module docstring for the cache-poisoning fix pattern."""
    try:
        return _fetch_piotroski_score_raw(symbol)
    except Exception:
        return None


@st.cache_data(ttl=3600)
def _fetch_eps_cagr_raw(symbol: str):
    """
    Auto-fetched EPS CAGR, computed as a 3-year compound annual growth
    rate (yfinance's annual financials only cover ~4 periods, so this is
    iloc[0] vs iloc[3] — a 3yr figure, NOT a true 5yr CAGR). EPS itself
    isn't reported directly by yfinance's financials — it's derived per
    period as Net Income / (Diluted or Basic) Average Shares.

    This is a FALLBACK ONLY: your manually entered 5yr EPS CAGR (sourced
    from Screener.in) always takes priority over this when set, because
    this auto-fetched version has no way to detect corporate actions
    (stock splits, bonus issues, mergers) that distort a naive period-
    over-period share-count comparison — confirmed concretely on HDFC
    Bank, whose 2023 merger with HDFC Ltd added ~311 crore new shares
    non-organically and produced a misleadingly negative growth reading
    despite the underlying business being healthy.

    Returns None if data is insufficient, or if the base-year EPS was
    <= 0 (CAGR isn't meaningful off a loss-making or zero base) — both
    are legitimate computed results worth caching, not fetch failures.
    """
    ticker = f"{symbol.upper()}.NS"
    stock = yf.Ticker(ticker)
    financials = stock.financials
    if financials.empty:
        return None

    def get_row(df, names):
        for n in names:
            if n in df.index:
                return df.loc[n]
        return None

    net_income = get_row(financials, ["Net Income"])
    shares = get_row(financials, ["Diluted Average Shares", "Basic Average Shares"])

    if net_income is None or shares is None:
        return None
    if len(net_income) < 4 or len(shares) < 4:
        return None

    eps_now_shares = shares.iloc[0]
    eps_base_shares = shares.iloc[3]
    if pd.isna(eps_now_shares) or pd.isna(eps_base_shares) or eps_now_shares == 0 or eps_base_shares == 0:
        return None

    eps_now = net_income.iloc[0] / eps_now_shares
    eps_base = net_income.iloc[3] / eps_base_shares

    if pd.isna(eps_now) or pd.isna(eps_base) or eps_base <= 0:
        return None

    cagr = ((eps_now / eps_base) ** (1 / 3) - 1) * 100
    return round(cagr, 2)


def fetch_eps_cagr(symbol: str):
    """Uncached wrapper — see module docstring for the cache-poisoning fix pattern."""
    try:
        return _fetch_eps_cagr_raw(symbol)
    except Exception:
        return None

@st.cache_data(ttl=3600)
def _fetch_analyst_consensus_raw(symbol: str) -> dict:
    """Raw fetch — let exceptions propagate so failures aren't cached as success."""
    ticker = yf.Ticker(f"{symbol}.NS")
    
    # Recommendation counts (Strong Buy/Buy/Hold/Sell/Strong Sell, most recent period)
    rec_df = ticker.recommendations
    rec_counts = None
    if rec_df is not None and not rec_df.empty:
        latest = rec_df.iloc[0]  # most recent period row
        rec_counts = {
            "strong_buy": int(latest.get("strongBuy", 0)),
            "buy": int(latest.get("buy", 0)),
            "hold": int(latest.get("hold", 0)),
            "sell": int(latest.get("sell", 0)),
            "strong_sell": int(latest.get("strongSell", 0)),
            "period": str(latest.get("period", "0m")),
        }
        period_map = {"0m": "this month", "-1m": "1mo ago", "-2m": "2mo ago", "-3m": "3mo ago"}
        rec_counts["period"] = period_map.get(str(latest.get("period", "0m")), str(latest.get("period", "0m")))

    # Price targets (mean/high/low/current, analyst count)
    pt = ticker.analyst_price_targets
    price_targets = None
    if pt:
        price_targets = {
            "mean": pt.get("mean"),
            "high": pt.get("high"),
            "low": pt.get("low"),
            "current": pt.get("current"),
            "num_analysts": pt.get("numberOfAnalystOpinions"),
        }

    return {"rec_counts": rec_counts, "price_targets": price_targets}


def fetch_analyst_consensus(symbol: str) -> dict | None:
    """
    Wrapper — catches fetch failures and returns None instead of caching
    a fake-empty dict as if it were a real (but empty) result.
    """
    try:
        data = _fetch_analyst_consensus_raw(symbol)
        # If both pieces are empty, treat as "no coverage" not "fetch failed"
        if not data["rec_counts"] and not data["price_targets"]:
            return None
        return data
    except Exception:
        return None
        
@st.cache_data(ttl=3600)
def _fetch_quarterly_growth_raw(symbol: str):
    """
    Latest quarter vs the same quarter a year earlier (YoY) for revenue and
    net profit. Needs 5 quarterly columns (latest + the one 4 quarters back).
    Returns None when that history isn't available — a legitimate result.
    Profit growth off a loss-making base isn't a meaningful percentage, so
    a loss -> profit swing is flagged as `turnaround` instead.
    """
    stock = yf.Ticker(f"{symbol.upper()}.NS")
    q = stock.quarterly_income_stmt
    if q is None or q.empty:
        return None
    q = q.sort_index(axis=1, ascending=False)  # newest quarter first

    def get_row(names):
        for n in names:
            if n in q.index:
                return q.loc[n]
        return None

    revenue = get_row(["Total Revenue", "Operating Revenue"])
    profit = get_row(["Net Income", "Net Income Common Stockholders"])
    if revenue is None or profit is None or len(revenue) < 5 or len(profit) < 5:
        return None

    rev_now, rev_prev = revenue.iloc[0], revenue.iloc[4]
    pat_now, pat_prev = profit.iloc[0], profit.iloc[4]
    if any(pd.isna(x) for x in (rev_now, rev_prev, pat_now, pat_prev)) or rev_prev <= 0:
        return None

    return {
        "quarter": q.columns[0].strftime("%b %Y"),
        "revenue_yoy": round(float((rev_now / rev_prev - 1) * 100), 2),
        "profit_yoy": round(float((pat_now / pat_prev - 1) * 100), 2) if pat_prev > 0 else None,
        "turnaround": bool(pat_prev <= 0 < pat_now),
    }


def fetch_quarterly_growth(symbol: str):
    """Uncached wrapper — see module docstring for the cache-poisoning fix pattern."""
    try:
        return _fetch_quarterly_growth_raw(symbol)
    except Exception:
        return None
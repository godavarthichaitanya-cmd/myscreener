"""Tunable exit rules. Edit numbers here, not in logic.

Principle: the HOLD bar is looser than the ENTRY bar. A stock that no longer
qualifies as a new buy is not automatically a sell.
"""

# --- Thesis flags (hold bar, looser than your 15% / 0.5x / 10% entry bar) ---
FUND_AVOID_PCT = 50          # fundamentals % below this is a weak reading
FUND_AVOID_STREAK = 2        # consecutive LOGGED evaluations below it = hard flag
ROE_HOLD_MIN = 12.0          # soft flag below this (%)
DE_HOLD_MAX = 1.0            # soft flag above this (x, non-banks)
REV_GROWTH_HOLD_MIN = 5.0    # soft flag below this (%)
PLEDGE_MAX = 0.0             # hard flag above this (%), only if you entered pledge

# --- Valuation: a TRIM needs BOTH rich PE and CMP well above Graham FV ---
PE_TRIM_ABOVE = 40.0
FV_TRIM_ABOVE_PCT = 30.0
FV_TRIM_HEAVY_PCT = 50.0
TRIM_LIGHT = 25              # % of holding
TRIM_HEAVY = 33

# --- Profit ladder: these buckets only (Core is thesis/valuation only; PSU included so
#     large gains show as a reason) ---
LADDER = [(50.0, 25), (100.0, 25), (150.0, 25)]
LADDER_BUCKETS = {"GROWTH", "SATELLITE", "PSU"}

# --- Position size ---
WEIGHT_WATCH_PCT = 12.0      # note only
WEIGHT_TRIM_PCT = 20.0       # trim the excess above this

# --- Satellite ---
SATELLITE_ATR_MULT = 1.5

# --- Buckets with no rule-based exit ---
SKIP_BUCKETS = {"GOLD"}   # gold = permanent hold. PSU is now judged on its own numbers

LTCG_DAYS = 365

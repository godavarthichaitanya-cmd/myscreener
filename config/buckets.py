"""Symbol -> V13 bucket mapping for the Exit Planner.

Edit freely. Spelling must match the symbols in your Portfolio tab
(NSE symbols as yfinance/your holdings table use them). Anything not listed
here is treated as CORE and shown in a caption so you can classify it.
"""

BUCKETS = {
    # CORE
    "HDFCBANK": "CORE", "TITAN": "CORE", "RELIANCE": "CORE", "INFY": "CORE",
    "SBIN": "CORE", "TCS": "CORE", "ICICIBANK": "CORE", "BHARTIARTL": "CORE",
    # GROWTH
    "PIDILITIND": "GROWTH", "ZYDUSLIFE": "GROWTH", "TATACONSUM": "GROWTH",
    "CIPLA": "GROWTH", "CASTROLIND": "GROWTH", "BLS": "GROWTH",
    "HEROMOTOCO": "GROWTH", "EMMVEE": "GROWTH",
    # SATELLITE
    "ADANIPOWER": "SATELLITE", "SUZLON": "SATELLITE", "LATENTVIEW": "SATELLITE",
    "ASIANPAINT": "SATELLITE", "TATATECH": "SATELLITE",
    "TATAMOTORS": "SATELLITE", "TMCV": "SATELLITE", "TMPV": "SATELLITE",
    # PSU exit queue (exits handled by your staged GTT plan)
    "IOC": "PSU", "IOCL": "PSU", "IRCON": "PSU", "IRFC": "PSU", "NHPC": "PSU",
    "HUDCO": "PSU", "RVNL": "PSU", "ONGC": "PSU", "NTPC": "PSU",
    "POWERGRID": "PSU", "GAIL": "PSU",
    # GOLD (permanent hold)
    "SGB2031": "GOLD", "SETFGOLD": "GOLD",
}

DEFAULT_BUCKET = "CORE"

# Profit-ladder steps you have ALREADY sold, per symbol (0-3). Edit by hand
# after you execute a ladder sell, e.g. {"TITAN": 1}.
LADDER_DONE = {}
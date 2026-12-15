"""Usage (from the project root):  python apply_fallback_patch.py
1. data/fetch.py   - replaces fetch_fundamentals() with the statement-fallback block (backup: fetch.py.bak)
2. core/bundle.py  - adds an 'estimated from statements' note to the existing data_warning (backup: bundle.py.bak)
core/cached_bundle.py is a whole-file replacement: just copy the new file over the old one."""
import shutil, sys

def patch(path, start, end, new_block, keep_end=True, insert_before=None):
    src = open(path, encoding="utf-8").read()
    if "data_source" in src:
        print(f"{path}: already patched, skipped"); return
    if insert_before is None:
        if start not in src or end not in src:
            sys.exit(f"{path}: markers not found, file not changed.")
        i, j = src.index(start), src.index(end)
        out = src[:i] + new_block + src[j:]
    else:
        if insert_before not in src:
            print(f"{path}: marker not found, skipped (optional)"); return
        i = src.index(insert_before)
        out = src[:i] + new_block + src[i:]
    shutil.copy(path, path + ".bak")
    open(path, "w", encoding="utf-8").write(out)
    print(f"{path}: patched (backup {path}.bak)")

block = open("fetch_block.txt", encoding="utf-8").read()
patch("data/fetch.py",
      "def fetch_fundamentals(symbol: str) -> dict:",
      "@st.cache_data(ttl=3600)\ndef _fetch_interest_coverage_raw",
      block)

warn = '''    if (fund.get("data_source") or "").startswith("statements"):
        data_warning = ((data_warning + " ") if data_warning else "") + (
            "ℹ️ Yahoo's summary data was unavailable, so P/E, ROE, D/E, growth and FCF "
            "are estimated from the financial statements.")

'''
patch("core/bundle.py", None, None, warn,
      insert_before="    # ---- Liquidity: 20-day average daily traded value, in ₹ crore ----")
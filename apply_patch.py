"""Usage:  python apply_patch.py ui/single_stock.py
Backs up the file to single_stock.py.bak, adds one import, and swaps sections 3-8
of render_single_stock for the new simple/detailed layout. Safe to run once."""
import shutil, sys

path = sys.argv[1] if len(sys.argv) > 1 else "ui/single_stock.py"
src = open(path, encoding="utf-8").read()
if "ui.decision_view" in src:
    sys.exit("Already patched - nothing to do.")

START = "    # ================= 3. COMPUTE THE ANSWER ================="
END = "    # ================= 9. FULL SCORECARD ================="
ANCHOR = "from data.indicators import calculate_ema\n"
for name, m in (("start marker", START), ("end marker", END), ("import anchor", ANCHOR)):
    if m not in src:
        sys.exit(f"Could not find {name}: {m.strip()!r}. File not changed.")

block = open("patch_block.txt", encoding="utf-8").read()
imp = ("from ui.decision_view import (\n"
       "    render_red_flags, render_thesis, render_position_card, render_deploy_line,\n"
       "    render_category_chips, render_what_changed, render_queue_rank,\n)\n")

i, j = src.index(START), src.index(END)
new = src[:i] + block + src[j:]
new = new.replace(ANCHOR, ANCHOR + imp, 1)

shutil.copy(path, path + ".bak")
open(path, "w", encoding="utf-8").write(new)
print("Patched. Backup at", path + ".bak")
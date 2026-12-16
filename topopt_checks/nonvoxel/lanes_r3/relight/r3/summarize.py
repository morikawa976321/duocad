"""r3/scores/*.json を表にする。 <python> r3/summarize.py [接頭辞]"""
import json, sys
from pathlib import Path
HERE = Path(__file__).resolve().parent
rows = []
for p in sorted((HERE / "scores").glob("*.json")):
    r = json.loads(p.read_text(encoding="utf-8"))
    if len(sys.argv) > 1 and not p.stem.startswith(sys.argv[1]):
        continue
    reasons = [x for x in r.get("reasons", [])]
    n = len(reasons)
    kind = "合格" if n == 0 else ("惜しい" if n == 1 else "遠い")
    f = lambda x, d=2: "-" if x is None else f"{x:.{d}f}"
    rows.append((r["case"], r.get("tag", p.stem), kind, f(r.get("volume_mm3"), 0), f(r.get("safety_factor")), f(r.get("safety_factor_fine")),
                 f(r.get("min_width_mm")) + f"({r.get('min_width_requested_mm')})", f(r.get("sf_tilt15_worst")),
                 f(r.get("clip_removed_mm3"), 0) if "clip_removed_mm3" in r else "-", ",".join(reasons)[:70]))
print("case | tag | 判定 | 体積 | SF0.667 | SF0.5 | 最小幅(要求) | 15° | 切除mm3 | 落ちた項目")
for row in sorted(rows):
    print(" | ".join(map(str, row)))

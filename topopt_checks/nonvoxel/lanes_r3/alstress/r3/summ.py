"""out/*_score.json を表にする。"""
import json, sys
from pathlib import Path
out = Path(__file__).resolve().parent / "out"
rows = []
for p in sorted(out.glob("*_score.json")):
    d = json.loads(p.read_text(encoding="utf-8"))
    f = lambda k, n=3: (round(d[k], n) if d.get(k) is not None else None)
    rows.append((p.stem[:-6], d.get("case"), d.get("valid"), f("volume_mm3", 0), f("safety_factor"), f("safety_factor_fine"), f("min_width_mm", 2),
                 d.get("width_status"), f("sf_tilt15_worst", 2), f("keepout_mm3", 1), d.get("spacing_mm") and round(d["spacing_mm"], 3), ",".join(d.get("reasons", []))[:60]))
print("tag case valid vol sf sf_fine minw wstat tilt15 keepout spacing reasons")
for r in rows:
    print(*r)

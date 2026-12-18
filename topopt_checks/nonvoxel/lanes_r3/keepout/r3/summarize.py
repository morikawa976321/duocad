"""e2e の探索結果(r3/out/e2e/*.json)と score2 の採点(r3/out/score/*.json)、手置き(ref/baseline_keepout/A_*)を1つの表にする。"""
import json, sys
from pathlib import Path
R = Path(__file__).resolve().parent / "out"
REF = Path("<lab>/ref/baseline_keepout")

def load(p):
    try:
        return json.loads(Path(p).read_text(encoding="utf-8"))
    except Exception:
        return None

def row(tag, case):
    e = load(R / "e2e" / f"{tag}_{case}.json") or {}
    s = load(R / "score" / f"{tag}_{case}.json") or {}
    return (tag, case, e.get("state"), s.get("volume_mm3") and round(s["volume_mm3"]), s.get("safety_factor") and round(s["safety_factor"], 3),
            s.get("safety_factor_fine") and round(s["safety_factor_fine"], 3), s.get("keepout_mm3") is not None and round(s["keepout_mm3"], 2),
            s.get("min_width_mm") and round(s["min_width_mm"], 2), e.get("search_seconds"), e.get("evaluations"), ",".join(s.get("reasons", [])))

print("tag, case, state, volume, sf0.667, sf0.5, keepout_mm3, minwidth, search_s, evals, reasons")
for case in ("dilution120", "dilution300", "path600", "path3000", "hanger90"):
    a = load(REF / f"A_{case}.json")
    if a:
        print(("A(hand)", case, "done", round(a["volume_mm3"]), round(a["safety_factor"], 3), None, a.get("removed_by_clip_mm3") and round(a["removed_by_clip_mm3"], 2),
               round(a["min_width_mm"], 2), a.get("search_seconds"), a.get("evaluations"), ""))
    tags = sorted({p.name.rsplit("_", 1)[0] for p in (R / "e2e").glob(f"*_{case}.json")})
    for t in tags:
        print(row(t, case))

import json, sys, pathlib, numpy as np
import score
c = sys.argv[1]
p = pathlib.Path(__file__).parent / "baseline" / f"{c}.json"
old = json.loads(p.read_text(encoding="utf-8"))
d = np.load(p.with_suffix(".npz"))
new = score.score(c, d["vertices"], d["faces"])
new["search_seconds"], new["evaluations"] = old.get("search_seconds"), old.get("evaluations")
p.write_text(json.dumps(new, ensure_ascii=False, indent=2, default=float), encoding="utf-8")
print(c, new["valid"], new["reasons"], new["outside_design_space_cells"], round(new["volume_mm3"]), round(new["safety_factor"], 3), new["width_status"])

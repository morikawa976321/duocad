import json, sys
from pathlib import Path
d = Path(__file__).resolve().parent / "out/zones"
rows = []
for f in sorted(d.glob("*.json")):
    j = json.loads(f.read_text(encoding="utf-8"))
    fx, ld = j["classes"]["fix"], j["classes"]["load"]
    row = (j["model"].replace(".json", "").replace("topopt_idle_", "").replace("hanger_bar_attachment", "hanger"), j["spacing_mm"], j["rules"],
           round(j["domain_mm3"]), round(fx["truth_mm3"]), round(fx["R_mm3"]), round(fx["O_mm3"]), round(ld["truth_mm3"]), round(ld["R_mm3"]), round(ld["O_mm3"]),
           j.get("same_change_ratio"))
    rows.append(row)
    if "-v" in sys.argv:
        print(f.name, "fix R_by:", {k: round(v) for k, v in fx["R_by_component"].items() if v}, "load R_by:", {k: round(v) for k, v in ld["R_by_component"].items() if v})
print("model, h, rules, domain, fix_truth, fix_R, fix_O, load_truth, load_R, load_O, same_change")
for r in rows:
    print(r)

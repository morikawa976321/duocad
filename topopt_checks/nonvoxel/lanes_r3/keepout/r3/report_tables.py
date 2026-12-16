"""REPORT_r3.md の域の表(r3/out/zones/*.json から)。使い方: python r3/report_tables.py"""
import json
from pathlib import Path
d = Path(__file__).resolve().parent / "out/zones"
SHORT = {"topopt_idle_dilution_small": "dilution", "topopt_idle_path_small": "path", "hanger_bar_attachment_200n": "hanger_200n",
         "hanger_bar_attachment": "hanger", "hanger_test": "hanger_test"}
rows = []
for f in sorted(d.glob("*.json")):
    j = json.loads(f.read_text(encoding="utf-8"))
    m = SHORT[j["model"].replace(".json", "")]
    fx, ld = j["classes"]["fix"], j["classes"]["load"]
    dom = j["domain_mm3"]
    rows.append((m, round(j["spacing_mm"], 2), j["rules"], round(dom), round(fx["truth_mm3"]), round(fx["R_mm3"]), round(fx["O_mm3"]),
                 round(100 * fx["O_mm3"] / dom, 2), round(ld["truth_mm3"]), round(ld["R_mm3"]), round(ld["O_mm3"]),
                 None if j.get("same_change_ratio") is None else round(100 * j["same_change_ratio"], 2)))
print("| 題材 | h mm | 規則 | D mm³ | 固定側の正解 | 残る R | 消す O | O/D % | 荷重側の正解 | 残る R(L) | 消す O(L) | 手置きとの差 % |")
print("|---|---|---|---|---|---|---|---|---|---|---|---|")
for r in rows:
    print("| " + " | ".join("" if v is None else f"{v:,}" if isinstance(v, int) else str(v) for v in r) + " |")

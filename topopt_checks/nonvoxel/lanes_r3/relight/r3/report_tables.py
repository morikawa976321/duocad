"""r3/scores/*.json から REPORT_r3.md の表を作る。 <python> r3/report_tables.py"""
import json
from pathlib import Path
HERE = Path(__file__).resolve().parent
S = {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in (HERE / "scores").glob("*.json")}
CASES = ["dilution120", "dilution300", "path600", "path3000"]
METHODS = ["levelset", "levelset-2", "neural", "designer", "groundstructure", "groundstructure-2", "surface", "components", "cadparam", "tetdensity", "cao3"]
SHORT = {"sf_below_target": "SF", "sf_fine_below_target": "SF0.5", "width": "幅", "keepout": "置", "repair_failed": "修理失敗"}


def cell(r):
    if r is None:
        return "-"
    v = r.get("volume_mm3")
    vs = "-" if v is None else f"{v:,.0f}"
    if r.get("valid"):
        return f"**{vs}** 合格"
    rs = r.get("reasons", [])
    kind = "惜しい" if len(rs) == 1 else "遠い"
    return f"{vs} {kind}({'+'.join(SHORT.get(x, x) for x in rs)})"


def find_rep(m, case):
    out = []
    for k, r in S.items():
        if k.startswith(f"rep-{m}-") and r.get("case") == case:
            out.append(r)
    return out


print("| 方式 | " + " | ".join(CASES) + " |")
print("|---|" + "---|" * len(CASES))
for m in METHODS:
    cells = []
    for c in CASES:
        base = S.get(f"{m}_{c}")
        reps = find_rep(m, c)
        t = cell(base)
        if reps:
            t += " → 修理 " + " / ".join(cell(r) for r in reps)
        cells.append(t)
    print(f"| {m} | " + " | ".join(cells) + " |")

# 表B: 各条件の、合格した形の軽い順(上位)
TARGET = {"dilution120": 10624, "dilution300": 18423, "path600": 10365}
BASE = {"dilution120": 15091, "dilution300": 19524, "path600": 10403}
print()
print("| 条件 | 形 | 体積 | 目標比 | SF 0.667 | SF 0.5 | 最小幅(要求) | 15° 最悪 |")
print("|---|---|---|---|---|---|---|---|")
for c in CASES:
    ok = sorted([(k, r) for k, r in S.items() if r.get("case") == c and r.get("valid") and not k.startswith(("NOCLIP-smoke", "NOCLIP-base"))],
                key=lambda kr: kr[1]["volume_mm3"])
    for k, r in ok[:5]:
        t = TARGET.get(c)
        rel = "-" if t is None else f"{(r['volume_mm3'] / t - 1) * 100:+.0f}%"
        print(f"| {c} | {k} | {r['volume_mm3']:,.0f} | {rel} | {r['safety_factor']:.2f} | {r['safety_factor_fine']:.2f} | "
              f"{r['min_width_mm']:.2f}({r['min_width_requested_mm']}) | {r['sf_tilt15_worst']:.2f} |")

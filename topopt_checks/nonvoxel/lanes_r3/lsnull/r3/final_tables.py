"""最終の表: 更新(quant / slp / q3)× 条件 ×(設定 S0-S3 の 4 通り、S0-S4 の 5 通り)で、体積の平均・最小・最大・最大/最小・変動係数・score2 合格数・15°傾きの最悪を出す。
事前の線(analyze.py)は、合格 = 全部合格・最大/最小 ≤ 1.05・平均が2回目以下、失敗 = 最大/最小 > 1.10 か不合格が混じる。   python r3/final_tables.py"""
import json
import re
from pathlib import Path
import numpy as np

OUT = Path(__file__).resolve().parent / "out"
SECOND = {"dilution120": 13334, "dilution300": 18423, "path600": 11905}


def load(upd, case, s):
    p = OUT / f"{upd}_{case}_{s}_s2.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


for sets in (("S0", "S1", "S2", "S3"), ("S0", "S1", "S2", "S3", "S4")):
    print(f"\n== 設定 {'+'.join(sets)}")
    print(f"{'条件':12s} {'更新':6s} {'n':>2s} {'平均':>7s} {'最小':>7s} {'最大':>7s} {'最大/最小':>8s} {'CV%':>5s} {'合格':>5s} {'傾き15°最悪(平均/最小)':>22s} {'判定':>8s}")
    for case in ("dilution120", "dilution300", "path600"):
        for upd in ("quant", "slp", "q3"):
            R = [(s, load(upd, case, s)) for s in sets]
            R = [(s, d) for s, d in R if d]
            if not R:
                continue
            v = np.array([d["volume_mm3"] for _, d in R])
            ok = sum(bool(d["valid"]) for _, d in R)
            t = np.array([d["sf_tilt15_worst"] for _, d in R if d.get("sf_tilt15_worst")])
            r = v.max() / v.min()
            full = len(R) == len(sets)
            verdict = "失敗" if (r > 1.10 or ok < len(R)) else ("合格" if r <= 1.05 and v.mean() <= SECOND[case] else "どちらでもない")
            print(f"{case:12s} {upd:6s} {len(R):2d} {v.mean():7.0f} {v.min():7.0f} {v.max():7.0f} {r:8.3f} {100 * v.std(ddof=0) / v.mean():5.1f} {ok:2d}/{len(R):<2d} {t.mean():10.2f}/{t.min():<10.2f} {verdict:>8s}{'' if full else ' (設定が足りない)'}")

"""条件ごとの比 R(= 探索の格子の安全率 / 最終検査の安全率。最終検査は 0.667 と 0.5 mm の小さい方)の最大・中央・最小。

    python r3/by_case.py r3/out/eval_*.jsonl [--measures h8c-q1,h8f-q4,i9f-q4]
最大 R が、その測り方で全形を覆うのに要る係数(探索の目標 = 2.0 × 係数)。
"""
import argparse
import json
from pathlib import Path

import numpy as np

ap = argparse.ArgumentParser()
ap.add_argument("paths", nargs="+")
ap.add_argument("--measures", default="h8c-q1,h8c-q2,h8f-q1,h8f-q2,h8f-q4,i9f-q2,i9f-q4")
ap.add_argument("--band", type=float, default=9.6)
args = ap.parse_args()
rows = []
for p in args.paths:
    for line in Path(p).read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(json.loads(line))
rows = [r for r in rows if r.get("truth", {}).get("sf667") and r["truth"].get("sf500") and r["search_sf_recorded"] <= args.band]
print("形", len(rows), "(帯 探索SF<=%g)" % args.band)
print("| 測り方 | 条件 | 形 | R 最小 | R 中央 | R 最大 |")
print("|---|---|---|---|---|---|")
for m in args.measures.split(","):
    for case in ["dilution120", "dilution300", "path600", "path3000", "全部"]:
        sel = [r for r in rows if case == "全部" or r["case"] == case]
        if not sel:
            continue
        R = np.array([r["search"][m] / min(r["truth"]["sf667"], r["truth"]["sf500"]) for r in sel])
        print(f"| {m} | {case} | {len(sel)} | {R.min():.2f} | {np.median(R):.2f} | {R.max():.2f} |")

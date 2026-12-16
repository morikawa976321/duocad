"""探索の最終形での R = 探索の安全率(その測り方) / 完成形検査の安全率(0.667 mm)を、実行ごとに出す。

    python r3/end_r.py
標本の途中の形で測った R(analyze.py)は、探索の目標が 4.8 付近の太い形のもの。探索が終わる形はもっと細く、係数を下げると R が変わりうるので、
実際に探索を最後まで回した記録(r3/out/*.json)から取り直す。探索の最終形が最終検査で落ちて手戻しした実行は、その最初の形の最終検査値を使う
(`backtrack.first_final_safety_factor`)。手戻し無しで通った実行は `final_safety_factor`。測れなかった実行は含めない。
"""
import collections
import json
import os
from pathlib import Path

OUT = Path(__file__).resolve().parent / "out"
rows = collections.defaultdict(list)
for f in sorted(OUT.glob("*.json")):
    n = f.stem
    if n.endswith("_score2") or n.startswith(("eval_", "fin_", "fcn_")):
        continue
    d = json.loads(f.read_text(encoding="utf-8"))
    if "search_safety_factor" not in d:
        continue
    bt = d.get("backtrack") or {}
    ff = bt.get("first_final_safety_factor") if bt else d.get("final_safety_factor")
    if not ff:
        continue
    rows[(d.get("measure"), d.get("factor"))].append((d["search_safety_factor"] / ff, d.get("case"), n))
print("| 測り方 | 係数 | 実行数 | R の値(昇順) | 係数より R が大きい(=探索の最終形が最終検査を割る) |")
print("|---|---|---|---|---|")
for (m, c), v in sorted(rows.items(), key=lambda kv: (str(kv[0][0]), -(kv[0][1] or 0))):
    v.sort()
    over = sum(1 for r, _, _ in v if r > c)
    print(f"| {m} | {c} | {len(v)} | {' '.join(f'{r:.2f}' for r, _, _ in v)} | {over}/{len(v)} |")

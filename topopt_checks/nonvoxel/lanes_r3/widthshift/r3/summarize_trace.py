"""out/trace/*.json を、段(格子 → 生の MC → 平滑化 → 保持の合成 → 完成形)ごとの局所の最小幅の変化にまとめる(問い1の「保証が破れる所」)。
使い方: python r3/summarize_trace.py [case_tag ...]。細い塊 = 完成形の中軸の最小が 要求 - 0.5 mm 未満。"""
import json
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
tags = sys.argv[1:] or ["path600_s0", "dilution120_s0", "dilution300_s0"]
STAGES = ["voxel", "raw", "smooth", "smooth+keep", "final"]
print("| 形 | 要求 | 塊(最終で細い/全) | 格子段で既に細い | 生MCで細い | 平滑化後で細い | 保持の合成後で細い | 完成形で細い | 格子段の最小(中央) | 生MC | 平滑化 | 保持の合成 | 完成形 | 軸の連続が m 未満のセルがある塊 | 保持に頼る被覆のセルがある塊 | 格子の被覆されないセル |")
print("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
for tag in tags:
    d = json.loads((HERE / "out" / "trace" / f"{tag}.json").read_text(encoding="utf-8"))
    req = d["required_mm"]
    thr = req - 0.5
    cs = d["clusters"]
    fin = [c for c in cs if c["medial_local_min"]["final"] < thr]
    n_below = {s: sum(1 for c in fin if c["medial_local_min"][s] < thr) for s in STAGES}
    med = {s: np.median([c["medial_local_min"][s] for c in fin]) if fin else float("nan") for s in STAGES}
    mn = {s: min((c["medial_local_min"][s] for c in fin), default=float("nan")) for s in STAGES}
    low_run = sum(1 for c in fin if c.get("voxel_cells_run_below_m", 0) > 0)
    reliant = sum(1 for c in fin if c.get("voxel_cells_reliant_on_keep", 0) > 0)
    print(f"| {tag} | {req} | {len(fin)}/{len(cs)} | {n_below['voxel']} | {n_below['raw']} | {n_below['smooth']} | {n_below['smooth+keep']} | {n_below['final']} | "
          + " | ".join(f"{mn[s]:.2f} ({med[s]:.2f})" for s in STAGES)
          + f" | {low_run} | {reliant} | {d['voxel_uncovered_cells']} |")
    # 段ごとの変化(最終で細い塊)
    dl = {f"{a}->{b}": [c["medial_local_min"][b] - c["medial_local_min"][a] for c in fin] for a, b in zip(STAGES, STAGES[1:])}
    print("  変化(中央/最小/最大):", "; ".join(f"{k} {np.median(v):+.2f}/{min(v):+.2f}/{max(v):+.2f}" for k, v in dl.items() if v))

"""out/width/A_*.json の塊を、種別ごとにまとめる(問い1の表)。使い方: python r3/summarize_clusters.py [label ...]"""
import json
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
labels = sys.argv[1:] or ["A_dilution120", "A_dilution300", "A_path600", "base_dilution120", "base_dilution300", "base_path600"]
print("| 形 | 種別 | 塊数 | 点数 | 中軸の最小 | 弦の最小(中央) | 弦の最大 | 球の最小 | 除外面2.5mm以内 | 荷重・固定面2.5mm以内 | 鋭い辺あり | P1が確認 |")
print("|---|---|---|---|---|---|---|---|---|---|---|---|")
for lab in labels:
    d = json.loads((HERE / "out" / "width" / f"{lab}.json").read_text(encoding="utf-8"))
    for kl, name in (("thin", "本当に細い"), ("keep", "保持体の塊"), ("overpick", "拾いすぎ")):
        cs = [c for c in d["clusters"] if c["klass"] == kl]
        if not cs:
            continue
        ac = [c["aligned_chord_min"] for c in cs]
        ball = [c["ball_min"] for c in cs]
        print(f"| {lab} | {name} | {len(cs)} | {sum(c['n_points'] for c in cs)} | {min(c['min_width_mm'] for c in cs):.2f} | "
              f"{min(ac):.2f} ({np.median(ac):.2f}) | {max(ac):.2f} | {min(ball):.2f} | "
              f"{sum(1 for c in cs if c['excl_dist_mm'] < 2.5)} | {sum(1 for c in cs if min(c['load_dist_mm'], c['fixed_dist_mm']) < 2.5)} | "
              f"{sum(1 for c in cs if c['n_sharp_edges'] > 0)} | {sum(1 for c in cs if c.get('p1_confirmed'))} |")

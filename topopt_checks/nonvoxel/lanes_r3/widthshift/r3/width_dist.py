"""ずらして探索した各形(out/shift/<case>_<tag>.npz の完成メッシュ)の中軸の幅の分布。製品の測定と同じ点(final_width と同じ規則)で、
最小・5%点・中央値・最大・標準偏差と、細い点(要求 - 標本間隔 未満)の数を出す。使い方: python r3/width_dist.py  → out/width_dist.json と表。"""
import json
from pathlib import Path

import numpy as np

import widthlib as W

HERE = Path(__file__).resolve().parent
REQ = {"dilution120": 4.0, "dilution300": 4.0, "path600": 6.0, "path3000": 6.0}
SPACING = 2.0


def main() -> None:
    out = {}
    rows = []
    for p in sorted((HERE / "out" / "shift").glob("*.npz")):
        case, tag = p.stem.rsplit("_", 1)
        if case not in REQ:
            continue
        d = np.load(p)
        inside, grid = W.sample_inside(np.asarray(d["vertices"], float), np.asarray(d["faces"], np.int64), SPACING)
        m = W.medial_points(inside, grid)
        w = m["width"]
        thin = int((w < REQ[case] - m["h"]).sum())
        rec = dict(n=int(len(w)), h=m["h"], min=float(w.min()), p5=float(np.percentile(w, 5)), median=float(np.median(w)),
                   max=float(w.max()), std=float(w.std()), thin_points=thin)
        out[f"{case}_{tag}"] = rec
        rows.append((case, tag, rec))
        print(f"{case}_{tag} n={rec['n']} min={rec['min']:.2f} p5={rec['p5']:.2f} med={rec['median']:.2f} max={rec['max']:.2f} std={rec['std']:.2f} thin={thin}", flush=True)
    (HERE / "out" / "width_dist.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
    for case in REQ:
        rs = [r for c, _, r in rows if c == case]
        if len(rs) < 2:
            continue
        print(f"\n{case} (要求 {REQ[case]}): 形ごとの値の 最小/中央/最大/標準偏差")
        for k in ("min", "p5", "median", "thin_points"):
            a = np.array([r[k] for r in rs], float)
            print(f"- {k}: {a.min():.3g} / {np.median(a):.3g} / {a.max():.3g} / {a.std(ddof=1):.3g}")


if __name__ == "__main__":
    main()

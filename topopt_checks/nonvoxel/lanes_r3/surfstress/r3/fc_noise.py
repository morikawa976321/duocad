"""同じ最終メッシュを、完成形検査の格子の原点だけずらして測る(格子の位置合わせへの感度)。

    python r3/fc_noise.py <case> <mesh.npz> [--shifts 0,0.125,0.25,0.375,0.5,0.625,0.75,0.875] --out r3/out/fcn_<名前>.json
原点は探索格子の要素(2 mm)の割合で、全軸の負の向きへずらす(完成形検査は探索格子を細分した格子を使うので、その原点が動く)。
score.score(LAB/ref/score.py)の経路から 15° 傾きの評価(重い)だけ外している。ほかは採点と同じ。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

LAB = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(LAB / "ref"))
import numpy as np  # noqa: E402
import score  # noqa: E402  (LAB/ref/score.py。ref/repo の duocad を使う)
from duocad.topopt import design_space, voxelize  # noqa: E402

_ORIG = design_space.grid_for_frame
_SHIFT = [0.0]


def _shifted(box_lo, box_hi, **kwargs):
    g = _ORIG(box_lo, box_hi, **kwargs)
    d = _SHIFT[0] * float(g.spacing)
    return voxelize.Grid(origin=tuple(float(o) - d for o in g.origin), spacing=g.spacing, shape=tuple(int(n) for n in g.shape))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("case")
    ap.add_argument("mesh")
    ap.add_argument("--shifts", default="0,0.125,0.25,0.375,0.5,0.625,0.75,0.875")
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    z = np.load(args.mesh)
    design_space.grid_for_frame = _shifted
    score.evaluate_off_axis_sf = lambda *a, **k: {}
    rows = []
    for s in [float(x) for x in args.shifts.split(",")]:
        _SHIFT[0] = s
        out = score.score(args.case, z["vertices"], z["faces"])
        rows.append(dict(shift=s, sf=out.get("safety_factor"), spacing=out.get("spacing_mm"), reasons=out.get("reasons")))
        print(rows[-1], flush=True)
    sf = np.array([r["sf"] for r in rows if r["sf"]])
    summary = dict(case=args.case, mesh=args.mesh, rows=rows, min=float(sf.min()), max=float(sf.max()), max_over_min=float(sf.max() / sf.min()),
                   sd_ln=float(np.log(sf).std(ddof=1)))
    Path(args.out).write_text(json.dumps(summary, ensure_ascii=False), encoding="utf-8")
    print("max/min", summary["max_over_min"], "sd_ln", summary["sd_ln"])


if __name__ == "__main__":
    main()

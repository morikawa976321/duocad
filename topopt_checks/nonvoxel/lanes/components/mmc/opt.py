"""部品の太さを全応力設計で、節点の位置を形状感度で動かし、安全率 2 ちょうどの最小体積へ寄せる。

使い方: python mmc/opt.py <case> [--init layout.json] [--iters N] [--out runs/<case>]
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common  # noqa: E402
from cases import initial_layout, make_domain  # noqa: E402  # noqa: E402
from geom import Layout, attribute_faces  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


def evaluate(dom, lay, tilt=None):
    phi, mat = dom.material(lay)
    t0 = time.perf_counter()
    res = common.strength(dom.case, mat, tilt_deg=tilt)
    res["seconds"] = time.perf_counter() - t0
    res["volume_cells"] = common.volume_mm3(mat, dom.case)
    return phi, mat, res


def resize(lay, per_bar, sigma_t, r_min, r_max, beta=0.4, lo=0.85, hi=1.2):
    bars = []
    for b, (i, j, r) in enumerate(lay.bars):
        s = per_bar.get(b, 0.0)
        ratio = (max(s, 1e-6) / sigma_t) ** beta
        r_new = float(np.clip(r * np.clip(ratio, lo, hi), r_min, r_max))
        bars.append((i, j, r_new))
    return Layout(lay.nodes.copy(), bars, lay.movable, lay.blend, lay.note, lay.kfac, lay.blend_keep, lay.opening, lay.pads)


def write_submission(dom, phi, mat, path):
    v, f = dom.mesh(phi, mat)
    path.parent.mkdir(parents=True, exist_ok=True)
    np.savez(path, vertices=v, faces=f)
    return v, f


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("case")
    ap.add_argument("--init")
    ap.add_argument("--variant", default="truss")
    ap.add_argument("--iters", type=int, default=12)
    ap.add_argument("--sf-goal", type=float, default=2.06)
    ap.add_argument("--rmin-margin", type=float, default=0.3, help="半径の下限 = 最小幅/2 + これ")
    ap.add_argument("--out")
    ap.add_argument("--submit", action="store_true", help="最良の合格形を submissions/<case>.npz へ書く")
    args = ap.parse_args()
    out = Path(args.out or ROOT / "mmc" / "runs" / args.case)
    out.mkdir(parents=True, exist_ok=True)
    note = Layout.load(args.init).note if args.init else ""
    dom = make_domain(args.case, wrap="wrap" in note, cover="cover" in note)
    lay = Layout.load(args.init) if args.init else initial_layout(args.case, args.variant)
    sigma_t = dom.case.allowable / args.sf_goal
    r_min = dom.case.min_width / 2 + args.rmin_margin
    best = None
    log = []
    for it in range(args.iters):
        phi, mat, res = evaluate(dom, lay)
        if res.get("sf") is None:
            print(f"[{it}] conditions fail: {res.get('report', {}).get('status')}", flush=True)
            break
        per_bar, hot = attribute_faces(dom, lay, res)
        rec = dict(it=it, sf=round(res["sf"], 4), vol=round(res["volume_cells"]), sec=round(res["seconds"], 1),
                   radii=[round(r, 2) for _, _, r in lay.bars], per_bar={k: round(v, 1) for k, v in per_bar.items()}, hot=hot)
        log.append(rec)
        print(json.dumps({k: rec[k] for k in ("it", "sf", "vol", "sec")}), "hot", hot[:2], flush=True)
        lay.save(out / f"layout_{it:02d}.json")
        if res["sf"] >= 2.0 and (best is None or res["volume_cells"] < best[0]):
            best = (res["volume_cells"], it, phi, mat)
            lay.save(out / "best.json")
        lay = resize(lay, per_bar, sigma_t, r_min, r_max=12.0)
    (out / "log.json").write_text(json.dumps(log, indent=1), encoding="utf-8")
    if best is not None and args.submit:
        write_submission(dom, best[2], best[3], ROOT / "submissions" / f"{args.case}.npz")
        print("submitted it", best[1], "vol_cells", round(best[0]))
    dom.case.prob.cleanup()


if __name__ == "__main__":
    main()

"""骨組み代理で配置と太さを決め、細格子の採点で棒ごとの係数を直す外側ループ。

使い方: python mmc/run.py <case> [--init layout.json] [--rounds N] [--tilt-sf 1.0] [--submit]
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
from cases import frame_problem, initial_layout, make_domain  # noqa: E402
from frame import optimize_layout, prune  # noqa: E402
from geom import Layout, attribute_faces  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


def voxel_eval(dom, lay):
    phi, mat = dom.material(lay)
    t0 = time.perf_counter()
    res = common.strength(dom.case, mat)
    res["seconds"] = time.perf_counter() - t0
    res["volume_cells"] = common.volume_mm3(mat, dom.case)
    return phi, mat, res


def finish_scale(dom, lay, r_min, target=2.01, tol=0.025, max_evals=6, log=print):
    """全部の棒の半径に同じ倍率を掛け、細格子の安全率が target〜target+tol に入る倍率を割線法で探す。"""
    def scaled(sc):
        return Layout(lay.nodes, [(i, j, max(r * sc, r_min)) for i, j, r in lay.bars], lay.movable, lay.blend, lay.note, lay.kfac, lay.blend_keep, lay.opening, lay.pads)
    pts, best = [], None
    sc = 1.0
    for _ in range(max_evals):
        cand = scaled(sc)
        phi, mat, res = voxel_eval(dom, cand)
        sf = res.get("sf") or 0.0
        log(f"scale {sc:.4f} sf {sf:.4f} vol {res['volume_cells']:.0f}")
        if sf >= 2.0 and (best is None or res["volume_cells"] < best[0]):
            best = (res["volume_cells"], cand, phi, mat, sf)
        if target <= sf <= target + tol:
            break
        pts.append((np.log(sc), np.log(max(sf, 1e-3))))
        if len(pts) == 1:
            sc = sc * (target / max(sf, 1e-3)) ** (1 / 2.5)
        else:
            (x0, y0), (x1, y1) = pts[-2], pts[-1]
            slope = (y1 - y0) / (x1 - x0) if abs(x1 - x0) > 1e-9 else 2.5
            slope = float(np.clip(slope, 0.5, 4.0))
            sc = float(np.exp(x1 + (np.log(target + tol / 2) - y1) / slope))
    return best


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("case")
    ap.add_argument("--init")
    ap.add_argument("--variant", default="truss")
    ap.add_argument("--rounds", type=int, default=6)
    ap.add_argument("--sf-goal", type=float, default=2.05)
    ap.add_argument("--tilt-sf", type=float, default=0.0, help="骨組みで傾いた荷重にも課す安全率(0 なら課さない)")
    ap.add_argument("--prune", action="store_true")
    ap.add_argument("--cover", action="store_true", help="path の荷重面の前を空けない")
    ap.add_argument("--finish", action="store_true", help="最後の配置を一様な倍率で安全率 2 に合わせる")
    ap.add_argument("--k0", type=float, default=1.5)
    ap.add_argument("--opening", type=float, default=None, help="最小幅/2 に対する opening 半径の比(例 0.95)")
    ap.add_argument("--rmin-margin", type=float, default=0.3, help="半径の下限 = 最小幅/2 + これ")
    ap.add_argument("--out")
    ap.add_argument("--submit", action="store_true")
    args = ap.parse_args()
    out = Path(args.out or ROOT / "mmc" / "runs" / args.case)
    out.mkdir(parents=True, exist_ok=True)
    note0 = Layout.load(args.init).note if args.init else args.variant
    cover = args.cover or "cover" in note0
    dom = make_domain(args.case, wrap="wrap" in note0, cover=cover)
    lay = Layout.load(args.init) if args.init else initial_layout(args.case, args.variant)
    fp = frame_problem(dom, pads=lay.pads)
    if cover and "cover" not in lay.note:
        lay.note += " cover"
    if args.opening is not None:
        lay.opening = args.opening * dom.case.min_width / 2
    allow = dom.case.allowable
    sigma_t = allow / args.sf_goal
    tilt_sigma = allow / args.tilt_sf if args.tilt_sf > 0 else None
    r_min = dom.case.min_width / 2 + args.rmin_margin
    nf = len(fp.faces)
    kfac = np.asarray(lay.kfac, float) if lay.kfac is not None and len(lay.kfac) == len(lay.bars) + nf else np.full(len(lay.bars) + nf, args.k0)
    best, log = None, []
    for rd in range(args.rounds):
        t0 = time.perf_counter()
        if args.prune and rd < args.rounds - 1:
            lay, info, kfac = prune(fp, lay, kfac, sigma_t, r_min, 12.0, tilt_sigma=tilt_sigma)
        else:
            lay, info = optimize_layout(fp, lay, kfac, sigma_t, r_min, 12.0, tilt_sigma=tilt_sigma)
        tf = time.perf_counter() - t0
        phi, mat, res = voxel_eval(dom, lay)
        if res.get("sf") is None:
            print(f"[{rd}] conditions fail", flush=True)
            break
        per_bar, hot = attribute_faces(dom, lay, res, [fc["region"] for fc in fp.faces])
        s_frame = fp.solve(lay.nodes, [(b[0], b[1]) for b in lay.bars], [b[2] for b in lay.bars])
        sf_nom = s_frame[0].max(1)
        k_obs = np.array([per_bar.get(b, 0.0) for b in range(len(lay.bars) + nf)]) / np.maximum(sf_nom, 1e-6)
        util = kfac * sf_nom / sigma_t
        s_vox = np.array([per_bar.get(b, 0.0) for b in range(len(lay.bars) + nf)])
        active = (util > 0.5) | (s_vox > 0.5 * sigma_t)
        k_new = np.where(active, k_obs, kfac)
        kfac = np.clip(kfac ** 0.3 * np.maximum(k_new, 1e-3) ** 0.7, 0.3, 10.0)
        rec = dict(round=rd, sf=round(res["sf"], 3), vol=round(res["volume_cells"]), frame_vol=round(info["vol"]),
                   frame_s=round(tf, 1), fem_s=round(res["seconds"], 1), opt=info["msg"],
                   k=[round(x, 2) for x in kfac], r=[round(b[2], 2) for b in lay.bars], hot=hot[:3])
        log.append(rec)
        print(json.dumps({k: rec[k] for k in ("round", "sf", "vol", "frame_vol", "frame_s", "fem_s", "opt")}), "hot", hot[:2], flush=True)
        lay.kfac = list(kfac)
        lay.save(out / f"round_{rd:02d}.json")
        if res["sf"] >= 2.0 and (best is None or res["volume_cells"] < best[0]):
            best = (res["volume_cells"], rd)
            lay.save(out / "best.json")
            if args.submit:
                v, f = dom.mesh(phi, mat)
                np.savez(ROOT / "submissions" / f"{args.case}.npz", vertices=v, faces=f)
    if args.finish:
        fin = finish_scale(dom, lay, r_min)
        if fin is not None:
            fin[1].save(out / "finished.json")
            print("finished vol", round(fin[0]), "sf", round(fin[4], 4))
            if best is None or fin[0] < best[0]:
                best = (fin[0], "finished")
                fin[1].save(out / "best.json")
    (out / "log.json").write_text(json.dumps(log, indent=1), encoding="utf-8")
    print("best", best)
    dom.case.prob.cleanup()


if __name__ == "__main__":
    main()

"""段取り4: 完成形(提出の形、finalize 前)を四面体の物差しで測る。

    .venv/Scripts/python.exe r3/measure.py <case> <mesh.npz> <out.json> [--what t,fine,round] [--seeds 0]

loop  : 反復の中と同じ網目(fTetWild 辺 2.0、包絡 0.05、最適化を軽く)の SF_T と点法(C1)
t     : 同、fTetWild の既定の最適化
e02   : 包絡 0.02 mm
fine  : 上位の周り 1.5 mm を辺 0.4 mm にした SF_T と点法(四面体 11 万まで)
round : 凹の稜を半径 0.5 mm で丸めた形(bodyfit rounding、0.1 mm の格子)を fine と同じ網目で
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

import numpy as np
from scipy.spatial import cKDTree

sys.path.insert(0, str(Path(__file__).resolve().parent))
import tetfem  # noqa: E402
import judge  # noqa: E402


def perm(vf, ff, seed):
    """網目の種: 入力の頂点の並びを変える(fTetWild の出力が変わる)。"""
    if not seed:
        return vf, ff
    rng = np.random.default_rng(seed)
    p = rng.permutation(len(vf))
    inv = np.empty_like(p)
    inv[p] = np.arange(len(p))
    return vf[p], inv[ff]


MAX_TETS = 110_000  # 2次で 50 万自由度前後。AMG で 2.5 GB 以内(263 万自由度の AMG はピーク 11.5 GB だった)


def refined(tc, vf, ff, edge, eps, fine, radius, seed=0):
    """反復の中と同じ網目で解き、上位(σ4 の 0.85 倍以上)の三角形から radius 以内を辺 fine にして作り直す。"""
    vf, ff = perm(vf, ff, seed)
    n4, t4 = tetfem.mesh_ftetwild(vf, ff, edge, eps, num_opt_iter=20, stop_energy=30.0)
    r0 = tc.analyze(n4, t4, keep_model=True)
    c, vm, member = r0["centroids"], r0["vm"], r0["member"]
    hot = c[member & (vm >= 0.85 * r0["top"])]
    d, _ = cKDTree(hot).query(n4)
    val = np.clip(fine + (d - radius) * 1.0, fine, edge)
    n4b, t4b = tetfem.mesh_ftetwild(vf, ff, edge, eps, bg=(n4, t4, val), num_opt_iter=20, stop_energy=30.0)
    if len(t4b) > MAX_TETS:
        raise RuntimeError(f"too many tets {len(t4b)}")
    return n4b, t4b


def row(res, t0):
    keep = ("sf", "sf_pm", "top", "dof", "tets", "surface_triangles", "volume", "residual", "pardiso_mb", "top4_at", "solver")
    out = {k: res.get(k) for k in keep}
    out["seconds"] = round(time.perf_counter() - t0, 1)
    out["peak_mb"] = tetfem.peak_mb()[0]
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("items", nargs="+", help="<case>=<mesh.npz>=<out.json> を並べる")
    ap.add_argument("--what", default="t,fine")
    ap.add_argument("--seeds", default="0")
    a = ap.parse_args()
    for item in a.items:
        case, mesh, out = item.split("=")
        one(case, mesh, out, a)


def one(case, mesh, out, a):
    tc = tetfem.TetCase(judge.case_at(case, 1, light=True).prob)
    d = np.load(mesh)
    vf, ff = judge.finalized(case, d["vertices"], d["faces"])
    rec = dict(case=case, mesh=mesh)
    for what in a.what.split(","):
        for seed in [int(s) for s in a.seeds.split(",")]:
            key = what if seed == 0 else f"{what}_s{seed}"
            t0 = time.perf_counter()
            try:
                if what == "loop":  # 反復の中と同じ網目
                    n4, t4 = tetfem.mesh_ftetwild(*perm(vf, ff, seed), 2.0, 0.05, num_opt_iter=20, stop_energy=30.0)
                elif what == "t":  # fTetWild の既定の最適化
                    n4, t4 = tetfem.mesh_ftetwild(*perm(vf, ff, seed), 2.0, 0.05)
                elif what == "e02":  # 包絡 0.02 mm(bodyfit と同じ沿わせ方)
                    n4, t4 = tetfem.mesh_ftetwild(*perm(vf, ff, seed), 2.0, 0.02, num_opt_iter=20, stop_energy=30.0)
                elif what == "fine":
                    n4, t4 = refined(tc, vf, ff, 2.0, 0.05, 0.4, 1.5, seed)
                elif what == "round":
                    sys.path.insert(0, str(Path(__file__).resolve().parent / "bf"))
                    from bf import rounding
                    rv, rf = rounding.close(vf, ff, 0.5, 0.1)
                    n4, t4 = refined(tc, rv, rf, 2.0, 0.05, 0.4, 1.5, seed)
                else:
                    continue
                res = tc.analyze(n4, t4, pm=True, allow_amg=True)
                rec[key] = row(res, t0)
            except Exception as e:  # noqa: BLE001
                rec[key] = dict(error=str(e)[:200])
            print(key, rec[key], flush=True)
            Path(out).write_text(json.dumps(rec, indent=1, default=float), encoding="utf-8")


if __name__ == "__main__":
    main()

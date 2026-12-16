"""段取り1: 完成形を辺 2 mm 前後の2次四面体にしたときの自由度・メモリ・秒・表面の値。

    .venv/Scripts/python.exe r3/probe_mesh.py <case> <mesh.npz> <out.json> [--variants a,b,...]
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import tetfem  # noqa: E402
import judge  # noqa: E402  (r3/ls)


def hot_bg(nodes4, tets4, res, fine, coarse, radius):
    """前の解析の上位(部材域の表面で σ4 の 0.6 倍以上)から radius 以内を fine、外を coarse にした背景の寸法場。"""
    c, vm, member = res["centroids"], res["vm"], res["member"]
    hot = c[member & (vm >= 0.6 * res["top"])]
    from scipy.spatial import cKDTree
    d, _ = cKDTree(hot).query(nodes4)
    val = np.clip(fine + (d - radius) * 0.5, fine, coarse)
    return nodes4, tets4, val


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("case")
    ap.add_argument("mesh")
    ap.add_argument("out")
    ap.add_argument("--variants", default="ft2,ft2e10,ft15,ft2ref,tg2,ft1")
    a = ap.parse_args()
    c1 = judge.case_at(a.case, 1, light=True)
    tc = tetfem.TetCase(c1.prob)
    d = np.load(a.mesh)
    t0 = time.perf_counter()
    v, f = judge.finalized(a.case, d["vertices"], d["faces"])
    rows = dict(case=a.case, mesh=a.mesh, input_triangles=int(len(f)), finalize_s=round(time.perf_counter() - t0, 2))
    print(rows, flush=True)
    base = None
    for name in a.variants.split(","):
        t0 = time.perf_counter()
        try:
            if name == "ft2":
                n4, t4 = tetfem.mesh_ftetwild(v, f, 2.0, 0.05)
            elif name == "ft2e10":
                n4, t4 = tetfem.mesh_ftetwild(v, f, 2.0, 0.10)
            elif name == "ft15":
                n4, t4 = tetfem.mesh_ftetwild(v, f, 1.5, 0.05)
            elif name == "ft1":
                n4, t4 = tetfem.mesh_ftetwild(v, f, 1.0, 0.05)
            elif name == "ft2ref":
                n4, t4 = tetfem.mesh_ftetwild(v, f, 2.0, 0.05, bg=hot_bg(*base, fine=0.6, coarse=2.0, radius=3.0))
            elif name == "ft2ref2":
                n4, t4 = tetfem.mesh_ftetwild(v, f, 2.0, 0.05, bg=hot_bg(*base, fine=0.35, coarse=2.0, radius=2.0))
            elif name.startswith("fs"):  # fs6k_e2 = 6000 三角形に間引いて TetGen 辺 2
                ntri, e = name[2:].split("_e")
                n4, t4 = tetfem.mesh_decimated(v, f, int(ntri.rstrip("k")) * 1000, float(e))
            elif name == "ft2fast":
                n4, t4 = tetfem.mesh_ftetwild(v, f, 2.0, 0.05, num_opt_iter=20, stop_energy=30.0)
            elif name == "ft2coarsen":
                n4, t4 = tetfem.mesh_ftetwild(v, f, 2.0, 0.05, coarsen=True)
            elif name == "tg2":
                n4, t4 = tetfem.mesh_tetgen(v, f, 2.0, 0.05)
            else:
                continue
        except Exception as e:  # noqa: BLE001
            rows[name] = dict(error=str(e)[:200])
            print(name, rows[name], flush=True)
            continue
        t_mesh = time.perf_counter() - t0
        res = tc.analyze(n4, t4, pm=True, keep_model=(name == "ft2"), adjoint=True)
        if name == "ft2":
            base = (n4, t4, res)
        if res.get("sf") is None:
            rows[name] = dict(skipped=res.get("reason"), dof=res.get("dof"), mesh_s=round(t_mesh, 2))
            print(name, rows[name], flush=True)
            continue
        row = {k: res[k] for k in res if k not in ("model", "u", "member", "centroids", "area", "vm", "sens_tet",
                                                   "tet_centroids")}
        row.update(mesh_s=round(t_mesh, 2), peak_mb=tetfem.peak_mb()[0], ws_mb=tetfem.peak_mb()[1])
        rows[name] = row
        print(name, row, flush=True)
    Path(a.out).write_text(json.dumps(rows, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()

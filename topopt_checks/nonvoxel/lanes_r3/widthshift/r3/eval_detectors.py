"""幅の判定の当たり外れを、設計で正解の決まっている形で数える(問い1-5)。

形: synth.NAMES_REQ4(要求 4 mm)。各形を 3 通りの作りで試す:
  exact   CAD の厳密な三角形(ランダムに平行移動)
  rot     ランダムに回転して 2 mm 格子へ占有化し、marching cubes + Taubin(製品と同じ)で面にしたもの(階段と平滑化の癖)
  vox1    同じ回転で 1 mm 格子(細い首を表せる)
判定器:
  V0  final_width.measure(製品の今の規則: 中軸の向かい合う2方向 150°、標本 = 探索格子/4)
  V1  V0 で標本を探索格子/8 にしたもの
  V2  V0 で角度の下限を 165° にしたもの
  P1  表面の標本点から内側へ撃つ射線の厚さ(出口の法線が射線と 30° 以内で向かい合うもののみ)。面積 >= 4 mm² で細い
  V0&P1  V0 が警告し、かつ P1 も警告
使い方: python r3/eval_detectors.py [--seeds N] [--out FILE]
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import shiftlib  # noqa: E402

shiftlib.import_ref()
import synth  # noqa: E402
import widthlib as W  # noqa: E402
from duocad.topopt import final_width, mesh, voxelize  # noqa: E402

REQ = 4.0
SPACING = 2.0
TOL = 0.5          # final_width の許容 = 標本間隔 h(探索格子/4)
P1_AREA = 4.0


def voxel_mesh(man, h, seed):
    """厳密形を格子 h(ランダムな原点)へ占有化し、製品の面の作り方(marching cubes + Taubin)で面にする。"""
    v, f = synth._mesh(man)
    rng = np.random.default_rng(seed + 100)
    lo, hi = v.min(0) - 2 * h, v.max(0) + 2 * h
    shape = tuple(int(np.ceil((b - a) / h)) for a, b in zip(lo, hi))
    grid = voxelize.Grid(tuple(lo - rng.uniform(0, h, 3)), h, shape)
    soup = voxelize.TriangleSoup(positions=v, triangles=f, face_index=np.zeros(len(f), dtype=np.int64))
    mask = voxelize.occupancy(soup, grid, allow_empty=True)[0]
    res = mesh.build_surface_from_mask(mask, spacing=(h, h, h))
    vv = np.asarray(res.verts_smooth, float) + np.asarray(grid.origin) - 0.0
    return vv, np.asarray(res.faces, np.int64)


def product(v, f, subdiv=None, angle=None):
    old_s, old_a = final_width.SUBDIVISIONS, final_width.MEDIAL_MIN_ANGLE_DEG
    try:
        if subdiv:
            final_width.SUBDIVISIONS = subdiv
        if angle:
            final_width.MEDIAL_MIN_ANGLE_DEG = angle
        r = final_width.measure(v, f, spacing=SPACING, required_mm=REQ)
    finally:
        final_width.SUBDIVISIONS, final_width.MEDIAL_MIN_ANGLE_DEG = old_s, old_a
    return r["status"] == "thin", r["min_width_mm"], r["thin_points"]


def p1(v, f):
    win = W.Window(v, f, v.min(0) - 1, v.max(0) + 1, REQ / 20, need_D=False)
    r = W.wall_thickness(win, v, f, 1.6 * REQ)
    thin = (r["L"] < REQ - TOL) & r["aligned"]
    area = float(r["area"][thin].sum())
    ok = r["aligned"] & np.isfinite(r["L"])
    return area >= P1_AREA, float(r["L"][ok].min()) if ok.any() else None, area


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seeds", type=int, default=3)
    ap.add_argument("--out", default=str(HERE / "out" / "eval_detectors.json"))
    a = ap.parse_args()
    rows = []
    t0 = time.time()
    for name in synth.NAMES_REQ4:
        man, truth = synth.build(name, REQ)
        if truth is None:
            continue
        for mode in ("exact", "rot", "vox1"):
            for seed in range(a.seeds):
                try:
                    if mode == "exact":
                        v, f, _ = synth.shape(name, REQ, seed=seed)
                    else:
                        rng = np.random.default_rng(seed)
                        m = man.rotate(tuple(rng.uniform(0, 360, 3)))
                        v, f = voxel_mesh(m, SPACING if mode == "rot" else 1.0, seed)
                    d = {}
                    for key, kw in (("V0", {}), ("V1", dict(subdiv=(8,))), ("V2", dict(angle=165.0))):
                        d[key] = product(v, f, **kw)
                    d["P1"] = p1(v, f)
                except Exception as e:  # 形が作れない・測れない組はそのまま記録する
                    rows.append(dict(name=name, mode=mode, seed=seed, truth=truth, error=f"{type(e).__name__}: {e}"[:200]))
                    continue
                rows.append(dict(name=name, mode=mode, seed=seed, truth=truth,
                                 **{k: dict(flag=bool(x[0]), value=x[1], count=x[2]) for k, x in d.items()},
                                 **{"V0&P1": dict(flag=bool(d["V0"][0] and d["P1"][0]))}))
        print(f"{name} done {time.time() - t0:.0f}s", flush=True)
    Path(a.out).write_text(json.dumps(rows, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
    # 表
    for mode in ("exact", "rot", "vox1", "all"):
        sub = [r for r in rows if "error" not in r and (mode == "all" or r["mode"] == mode)]
        print(f"[{mode}] n={len(sub)}")
        for k in ("V0", "V1", "V2", "P1", "V0&P1"):
            tp = sum(1 for r in sub if r["truth"] and r[k]["flag"])
            fn = sum(1 for r in sub if r["truth"] and not r[k]["flag"])
            fp = sum(1 for r in sub if not r["truth"] and r[k]["flag"])
            tn = sum(1 for r in sub if not r["truth"] and not r[k]["flag"])
            print(f"  {k:6s} 当たり(細いを細い) {tp:3d}  見逃し {fn:3d}  誤検出 {fp:3d}  正しく通した {tn:3d}")
    print("errors", sum(1 for r in rows if "error" in r))


if __name__ == "__main__":
    main()

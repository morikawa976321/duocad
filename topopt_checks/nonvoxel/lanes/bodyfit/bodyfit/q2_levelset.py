"""問い2: levelset 担当の仕上げ(場の一様オフセットを探して SF 2.0 に合わせる)で、安全率の解析だけを
ボクセル(levelset の core.strength = 採点と同じ 0.667 mm の六面体)から四面体(bodyfit.verify)に差し替えて比べる。
形を動かす段階(場の発展)は levelset が保存した 1 mm の場 psi2 のまま使い、差し替えるのは仕上げの判定だけ。

    .venv/Scripts/python.exe -u -m bodyfit.q2_levelset <case> <psi2.npy> [--measure surface|hotspot] [--level 1.0]

結果は results_q2/<case>_<measure>.json。levelset の clone には書かない(write_mesh は保存するので同じ処理をここに写した)。
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np
from scipy import ndimage

from . import verify  # noqa: F401  ref/repo の duocad を先に読み込む(levelset の clone の duocad は同じ版)

LS = Path((__import__("pathlib").Path(__file__).resolve().parents[3].as_posix() + "/lanes/levelset/ls"))
sys.path.insert(0, str(LS))
import core  # noqa: E402
import lsopt  # noqa: E402
import run2  # noqa: E402
import score  # noqa: E402

HERE = Path(__file__).resolve().parent.parent
SCAN = (-0.3, -0.15, -0.05, 0.0, 0.1, 0.25, 0.45)  # levelset の finish と同じ走査
BISECT = 5
SIMPLIFY_MM = 0.05  # 四面体にする前に表面を間引く形の誤差 [mm](marching cubes の面のままでは基礎の網目が上限を超える)


def mesh_of(c3, mat):
    """lsopt.write_mesh と同じ(保存しない)。"""
    sdf = (ndimage.distance_transform_edt(~mat) - 0.5) - (ndimage.distance_transform_edt(mat) - 0.5)
    sdf = np.where(mat, -np.maximum(-sdf, 0.5), np.maximum(sdf, 0.5))
    field = ndimage.gaussian_filter(sdf, 0.8)
    return core.mesh_from_field(c3, field, mat)


def search(fn, shape, log):
    """levelset の finish と同じ探索: 粗く走査し、合格した最軽量とその一段軽い側の間を二分探索。"""
    trials = []

    def trial(off):
        mat, ok = shape(off)
        vol = float(mat.sum() * shape.h ** 3)
        sf, sec = fn(off) if ok else (None, 0.0)
        trials.append(dict(off=off, vol=vol, sf=sf, seconds=round(sec, 1)))
        log(json.dumps(trials[-1]))
        return sf, vol

    res = {off: trial(off) for off in SCAN}
    ok = [o for o, (sf, _v) in res.items() if sf is not None and sf >= 2.0]
    if not ok:
        return None, trials
    o = min(ok, key=lambda k: res[k][1])
    best = (res[o][1], o)
    lower = [k for k in res if k < o]
    lo, hi = (max(lower), o) if lower else (o - 0.1, o)
    for _ in range(BISECT):
        mid = 0.5 * (lo + hi)
        sf, vol = trial(mid)
        if sf is not None and sf >= 2.0:
            hi = mid
            if vol < best[0]:
                best = (vol, mid)
        else:
            lo = mid
    return best[1], trials


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("case")
    ap.add_argument("psi2")
    ap.add_argument("--measure", default="surface", choices=("surface", "hotspot"))
    ap.add_argument("--level", type=float, default=1.0)
    a = ap.parse_args()
    out_dir = HERE / "results_q2"
    out_dir.mkdir(exist_ok=True)
    log = lambda s: print(s, flush=True)  # noqa: E731
    c3 = core.load_case(a.case, factor=3)
    psi3 = lsopt.upsample(np.load(a.psi2), c3.fine.shape)
    cache: dict = {}

    def shape(off):
        if off not in cache:
            cache[off] = run2.project(c3, psi3 - off)
        return cache[off]
    shape.h = float(c3.fine.spacing)

    def sf_vox(off):
        t = time.perf_counter()
        r = core.strength(c3, shape(off)[0], want_field=False)
        return r.get("sf"), time.perf_counter() - t

    def sf_tet(off):
        v, f = mesh_of(c3, shape(off)[0])
        t = time.perf_counter()
        r = verify.run(a.case, v, f, h0=3.0, levels=() if a.level >= 3.0 else (a.level,), log=lambda s: None,
                       simplify_mm=SIMPLIFY_MM)
        lv = [x for x in r["levels"] if x.get("spacing") == a.level and "sf" in x]
        sf = None if not lv else (lv[0]["sf"] if a.measure == "surface" else lv[0]["sf_hotspot"])
        return sf, time.perf_counter() - t

    result = dict(case=a.case, psi2=a.psi2, measure=a.measure, level=a.level)
    for name, fn in (("voxel", sf_vox), ("tet", sf_tet)):
        log(f"== sizing with {name}")
        best, trials = search(fn, shape, log)
        result[name] = dict(best_off=best, trials=trials)
    # 両方の仕上げの形を、公式の採点(0.667 mm)と四面体(表面・外挿、網目 1.0 / 0.5)で測り直す
    for name in ("voxel", "tet"):
        off = result[name]["best_off"]
        if off is None:
            continue
        v, f = mesh_of(c3, shape(off)[0])
        np.savez(out_dir / f"{a.case}_{a.measure}_{name}.npz", vertices=v, faces=f)
        sc = score.score(a.case, v, f)
        tv = verify.run(a.case, v, f, h0=3.0, levels=(1.0, 0.5), log=lambda s: None)
        result[name]["official"] = {k: sc.get(k) for k in ("valid", "reasons", "volume_mm3", "safety_factor")}
        result[name]["tet"] = [{k: x.get(k) for k in ("spacing", "sf", "sf_hotspot", "skipped")} for x in tv["levels"]]
        log(json.dumps({name: result[name]["official"]}, default=float))
    (out_dir / f"{a.case}_{a.measure}.json").write_text(json.dumps(result, indent=1, default=float), encoding="utf-8")


if __name__ == "__main__":
    main()

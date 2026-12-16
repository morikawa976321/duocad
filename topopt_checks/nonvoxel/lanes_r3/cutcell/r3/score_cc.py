"""完成形(finalize 後のメッシュ)を切断セルで解き、安全率を出す。読み方は bodyfit/REPORT2.md 9-2 と同じ規則にそろえる:
部材域 = 材料 − 保持セル − 境界層(探索格子 2 mm)。表面点を内側へ 0.333 mm ずらした点で除外域を引く。

    python score_cc.py <case_npz> --h 1.0 --p 1 --n 16 [--shift 0,0,0] [--json out.json]

読み(いずれも「面積の上位 4 mm² に達する位置の値」で安全率 = 許容 / 値):
  S   表面の点(材料の側へ 1e-5 mm)の値、小三角形(辺 0.3 mm 以下)の重心
  T   表面の点だが、三角形ごとの重心(bodyfit の「表面の採点規則」と同じ単位)
  PM  深さ 0.4 mm の点(点法 C1)
  X   深さ 0.25 と 0.5 mm の値から表面へ直線外挿
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np

import cc
from util import sample_triangles, top_area_value

OWNER_DEPTH_MM = 0.667 / 2
TOP_AREA = 4.0


def load_case(path):
    d = np.load(path, allow_pickle=True)
    out = {k: d[k] for k in d.files}
    out["case"] = str(out["case"])
    return out


def face_samples(d, tag, spacing=0.25):
    pts, w = [], []
    for k in range(int(d[f"n_{tag}"])):
        p, a = sample_triangles(d[f"{tag}{k}_tris"], spacing)
        pts.append(p)
        w.append(a)
    return pts, w


def excluded(d, p):
    """点 p が探索格子(2 mm)の保持セル・境界層セルに入るか(bodyfit.verify.Case.excluded と同じ)。"""
    o, h = np.asarray(d["grid_origin"], float), float(d["grid_spacing"])
    idx = np.floor((p - o) / h).astype(np.int64)
    shape = np.asarray(d["grid_shape"])
    inside = np.all((idx >= 0) & (idx < shape), axis=1)
    out = np.zeros(len(p), bool)
    ii = idx[inside]
    out[inside] = (d["layer"] | d["keep"])[ii[:, 0], ii[:, 1], ii[:, 2]]
    return out


def solve_case(d, h, p, n, shift_cells=(0, 0, 0), alpha=1e-6, kappa=1e3, gamma=0.0, log=lambda s: None, v=None, f=None):
    t0 = time.perf_counter()
    v = d["vertices"] if v is None else v
    f = d["faces"] if f is None else f
    origin_shift = np.asarray(shift_cells, float)
    lo, hi = v.min(0), v.max(0)
    origin = origin_shift * h + h * (np.floor((lo - origin_shift * h) / h) - 1)
    nel = tuple(int(k) for k in np.ceil((hi - origin) / h).astype(int) + 1)
    t1 = time.perf_counter()
    geo = cc.MeshGeometry(v, f, origin, h, nel, n=n)
    t_ray = time.perf_counter() - t1
    E, nu = float(d["young"]), 0.3
    model = cc.Model(geo, origin, h, nel, p=p, E=E, nu=nu, alpha=alpha, gamma=gamma, log=log)
    model._numbering()
    fp, fw = face_samples(d, "fixed")
    pts, w = np.vstack(fp), np.concatenate(fw)
    r, c, val, nfix = model.penalty(pts, w, kappa * E / h)
    model.assemble(extra=(r, c, val))
    F = np.zeros(model.ndof)
    lost = 0.0
    lp, lw = face_samples(d, "load")
    for k in range(len(lp)):
        fi, lo_ = model.load(lp[k], lw[k], np.asarray(d["forces"][k], float))
        F += fi
        lost = max(lost, lo_)
    fixed_in = model.locate_best(pts)[0] >= 0
    tri = v[f]
    vol_mesh = abs(float(np.einsum("ij,ij->i", tri[:, 0], np.cross(tri[:, 1], tri[:, 2])).sum()) / 6.0)
    u = model.solve(F)
    info = dict(h=h, p=p, n=n, shift_cells=list(shift_cells), alpha=alpha, kappa=kappa, gamma=gamma, ndof=int(model.ndof),
                elements=int(len(model.elem_ijk)), cut_elements=int(len(model.cut_idx)),
                fixed_area_in_active=float(w[fixed_in].sum() / w.sum()), load_area_lost=lost,
                residual=model.residual, compliance=float(F @ u), ray_seconds=round(t_ray, 1),
                volume_cut_mm3=float(model.frac.sum() * h ** 3), volume_mesh_mm3=vol_mesh,
                intervals=int(geo.n_intervals), **{k: round(x, 2) for k, x in model.timing.items()})
    info["setup_seconds"] = round(time.perf_counter() - t0, 1)
    return model, info


def reading(model, d, v, f, depths=(0.25, 0.4, 0.5), sub=0.3, eps=1e-5):
    """表面の読み。戻り dict(各読み方の σ4 と安全率、最大点など)。"""
    tri = v[f]
    nrm = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    area_t = 0.5 * np.linalg.norm(nrm, axis=1)
    nrm = nrm / np.maximum(np.linalg.norm(nrm, axis=1, keepdims=True), 1e-30)
    vol = np.einsum("ij,ij->i", tri[:, 0], np.cross(tri[:, 1], tri[:, 2])).sum()
    if vol < 0:
        nrm = -nrm
    inward_t = -nrm
    allow = float(d["allowable"])
    out = {}

    def vm_at(pts, inward, depth):
        s, ok = model.stress_at(pts + depth * inward)
        val = cc.von_mises(s)
        val[~ok] = np.nan
        return val

    # 小三角形の標本(辺 sub 以下)。各三角形の標本数が違うので、三角形ごとに法線を持たせる
    pts, area = sample_triangles(tri, sub)
    counts = np.array([max(1, int(np.ceil(max(np.linalg.norm(a - b), np.linalg.norm(b - c), np.linalg.norm(c - a)) / sub)) ** 2)
                       for a, b, c in tri])
    tid = np.repeat(np.arange(len(tri)), counts)
    assert len(tid) == len(pts), (len(tid), len(pts))
    inward = inward_t[tid]
    cen = tri.mean(axis=1)

    def collect(P, A, N, vals, tag):
        mem = ~excluded(d, P + OWNER_DEPTH_MM * N)
        for key, fn in vals.items():
            val = np.nan_to_num(fn(P[mem], N[mem]), nan=0.0)
            s4 = top_area_value(val, A[mem], TOP_AREA)
            out[key] = dict(sigma4=s4, sf=allow / s4, max=float(val.max()),
                            max_at=P[mem][int(np.argmax(val))].round(2).tolist())
        out[f"member_area_{tag}"] = float(A[mem].sum())
        out[f"member_points_{tag}"] = int(mem.sum())

    vals = {"S": lambda P, N: vm_at(P, N, eps)}
    for dep in depths:
        vals[f"d{dep}"] = (lambda dep: lambda P, N: vm_at(P, N, dep))(dep)
    vals["X"] = lambda P, N: 2 * vm_at(P, N, depths[0]) - vm_at(P, N, depths[2])
    collect(pts, area, inward, vals, "S")
    collect(cen, area_t, inward_t, {"T": lambda P, N: vm_at(P, N, eps), "T_PM": lambda P, N: vm_at(P, N, 0.4)}, "T")
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("case_npz")
    ap.add_argument("--h", type=float, default=1.0)
    ap.add_argument("--p", type=int, default=1)
    ap.add_argument("--n", type=int, default=16)
    ap.add_argument("--shift", default="0,0,0")
    ap.add_argument("--alpha", type=float, default=1e-6)
    ap.add_argument("--kappa", type=float, default=1e3)
    ap.add_argument("--gamma", type=float, default=0.0)
    ap.add_argument("--json")
    a = ap.parse_args()
    d = load_case(a.case_npz)
    shifts = [tuple(float(x) for x in s.split(",")) for s in a.shift.split(";")]
    results = []
    for sh in shifts:
        t0 = time.perf_counter()
        model, info = solve_case(d, a.h, a.p, a.n, sh, a.alpha, a.kappa, a.gamma, log=lambda s: print("  " + s, flush=True))
        t1 = time.perf_counter()
        rd = reading(model, d, d["vertices"], d["faces"])
        info["reading_seconds"] = round(time.perf_counter() - t1, 1)
        info["seconds"] = round(time.perf_counter() - t0, 1)
        info["peak_mb"] = cc.peak_mb()
        info["case"] = d["case"]
        info["reading"] = rd
        results.append(info)
        print(json.dumps(dict(shift=sh, **{k: info[k] for k in ("ndof", "seconds", "peak_mb", "residual")},
                              **{k: round(rd[k]["sf"], 3) for k in ("S", "T", "d0.4", "X", "T_PM") if k in rd}), ensure_ascii=False),
              flush=True)
        del model
    text = json.dumps(results, ensure_ascii=False, indent=1, default=float)
    if a.json:
        Path(a.json).parent.mkdir(parents=True, exist_ok=True)
        Path(a.json).write_text(text, encoding="utf-8")


if __name__ == "__main__":
    main()

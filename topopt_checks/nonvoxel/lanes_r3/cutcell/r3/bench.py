"""答えの分かる問題を切断セルで解く。bodyfit/REPORT2.md 2章と同じ問題(E=2000 MPa、ν=0.3)。

    python bench.py cantilever <h> <p> <n> [angle_deg=0] [alpha=1e-6] [kappa=1e3] [shift=0,0,0]
    python bench.py hole <h> <p> <n> ...
    python bench.py bar <h> <p> <n> ...
"""
from __future__ import annotations

import json
import sys
import time

import numpy as np

import manifold3d as m3

import cc
from util import box_phi, rect_samples, readings, top_area_value

E, NU = 2000.0, 0.3


def mesh_of(man, rot=None):
    m = man.to_mesh()
    v = np.asarray(m.vert_properties[:, :3], float)
    if rot is not None:
        v = v @ np.asarray(rot, float).T
    return v, np.asarray(m.tri_verts, np.int64)


def make_grid(bmin, bmax, h, shift):
    origin = np.asarray(shift, float) * h + h * (np.floor((np.asarray(bmin) - np.asarray(shift) * h) / h) - 1)
    nel = np.ceil((np.asarray(bmax) - origin) / h).astype(int) + 1
    return origin, tuple(int(k) for k in nel)


def run_model(mesh, h, p, n, fixed_samples, loads, shift=(0, 0, 0), alpha=1e-6, kappa=1e3, gamma=0.0, log=lambda s: None):
    t0 = time.perf_counter()
    v, f = mesh
    origin, nel = make_grid(v.min(0), v.max(0), h, shift)
    geo = cc.MeshGeometry(v, f, origin, h, nel, n=n)
    model = cc.Model(geo, origin, h, nel, p=p, E=E, nu=NU, alpha=alpha, gamma=gamma, log=log)
    beta = kappa * E / h
    pts, w = fixed_samples
    model._numbering()
    r, c, v, nfix = model.penalty(pts, w, beta)
    model.assemble(extra=(r, c, v))
    f = np.zeros(model.ndof)
    lost = 0.0
    for lp, lw, force in loads:
        fi, lo_ = model.load(lp, lw, force)
        f += fi
        lost = max(lost, lo_)
    u = model.solve(f)
    model.info = dict(h=h, p=p, n=n, ndof=int(model.ndof), nel_active=int(len(model.elem_ijk)), cut=int(len(model.cut_idx)),
                      seconds=round(time.perf_counter() - t0, 1), peak_mb=cc.peak_mb(), residual=model.residual,
                      load_lost=lost, tip_work=float(f @ u), **{k: round(x, 2) for k, x in model.timing.items()})
    return model


def cantilever(h, p, n, angle=0.0, alpha=1e-6, kappa=1e3, shift=(0, 0, 0), gamma=0.0):
    L, b, t, P = 100.0, 10.0, 10.0, 10.0
    th = np.radians(angle)
    ax = np.array([np.cos(th), 0, np.sin(th)])
    nz = np.array([-np.sin(th), 0, np.cos(th)])
    ey = np.array([0, 1.0, 0])
    R = np.stack([ax, ey, nz], 1)                      # 列 = 箱の軸
    mesh = mesh_of(m3.Manifold.cube((L, b, t)).translate((0, -b / 2, -t / 2)), R)
    fixed = rect_samples(-ey * b / 2 - nz * t / 2, ey * b, nz * t, 0.25)
    loadp = rect_samples(ax * L - ey * b / 2 - nz * t / 2, ey * b, nz * t, 0.25)
    m = run_model(mesh, h, p, n, fixed, [(loadp[0], loadp[1], -P * nz)], shift, alpha, kappa, gamma)
    # 中央 s∈[45,55] の上下面(|t|=±t/2)の表面応力。梁理論 3.0 MPa
    ss = np.arange(45.125, 55.0, 0.25)
    yy = np.arange(-4.875, 5.0, 0.25)
    S, Yv = np.meshgrid(ss, yy, indexing="ij")
    res = {}
    for sgn in (1, -1):
        pts = ax * S.reshape(-1, 1) + ey * Yv.reshape(-1, 1) + nz * sgn * t / 2
        inward = np.tile(-sgn * nz, (len(pts), 1))
        for k, val in readings(m, pts, inward).items():
            res.setdefault(k, []).append(val)
    out = dict(case="cantilever", angle=angle, alpha=alpha, kappa=kappa, gamma=gamma, shift=list(shift), **m.info)
    for k, vs in res.items():
        v = np.concatenate(vs)
        out[f"mid_{k}"] = float(np.nanmean(v))
        out[f"mid_{k}_max"] = float(np.nanmax(v))
        out[f"mid_{k}_min"] = float(np.nanmin(v))
    # 先端のたわみ(荷重方向の平均)
    tipf = m.locate_best(ax * L + ey * 0 + nz * 0 - 1e-6 * ax)
    return out, m


def plate_hole(h, p, n, alpha=1e-6, kappa=1e3, shift=(0, 0, 0), gamma=0.0):
    Lx, W, t, d, Fx = 160.0, 40.0, 4.0, 8.0, 1000.0
    plate = m3.Manifold.cube((Lx, W, t)).translate((-Lx / 2, -W / 2, 0))
    hole = m3.Manifold.cylinder(t + 2, d / 2, d / 2, 512).translate((0, 0, -1))
    mesh = mesh_of(plate - hole)
    ex, ey_, ez = np.eye(3)
    fixed = rect_samples(np.array([-Lx / 2, -W / 2, 0]), ey_ * W, ez * t, 0.25)
    loadp = rect_samples(np.array([Lx / 2, -W / 2, 0]), ey_ * W, ez * t, 0.25)
    m = run_model(mesh, h, p, n, fixed, [(loadp[0], loadp[1], np.array([Fx, 0, 0]))], shift, alpha, kappa, gamma)
    # 穴の壁(半径 d/2)の標本点。材料の内向き = 半径方向の外向き
    th = np.linspace(0, 2 * np.pi, 720, endpoint=False)
    zz = (np.arange(16) + 0.5) / 16 * t
    TH, Z = np.meshgrid(th, zz, indexing="ij")
    pts = np.c_[d / 2 * np.cos(TH).ravel(), d / 2 * np.sin(TH).ravel(), Z.ravel()]
    inward = np.c_[np.cos(TH).ravel(), np.sin(TH).ravel(), np.zeros(TH.size)]
    area = np.full(len(pts), (2 * np.pi * d / 2 / 720) * (t / 16))
    rd = readings(m, pts, inward)
    snet = Fx / ((W - d) * t)
    heywood = (2 + (1 - d / W) ** 3) * snet
    out = dict(case="plate_hole", alpha=alpha, kappa=kappa, gamma=gamma, shift=list(shift), heywood=heywood, **m.info)
    for k, v in rd.items():
        out[f"hole_{k}_max"] = float(np.nanmax(v))
        out[f"hole_{k}_top4"] = top_area_value(np.nan_to_num(v, nan=0.0), area, 4.0)
        out[f"hole_{k}_ratio_max"] = float(np.nanmax(v) / heywood)
    return out, m


def bar(h, p, n, alpha=1e-6, kappa=1e3, shift=(0, 0, 0), angle=0.0, gamma=0.0):
    """片持ちの丸棒(半径 5、長さ 100、先端に 10 N)。中央 s=50 の表面(曲げの上下)の応力は M R / I = 5.093 MPa。"""
    L, R, P = 100.0, 5.0, 10.0
    th = np.radians(angle)
    ax = np.array([np.cos(th), 0, np.sin(th)])
    nz = np.array([-np.sin(th), 0, np.cos(th)])
    ey = np.array([0, 1.0, 0])

    R3 = np.stack([ax, ey, nz], 1)
    cyl = m3.Manifold.cylinder(L, R, R, 512).rotate((0, 90, 0))     # 軸を z から x へ(y 回りに +90°)
    mesh = mesh_of(cyl, R3)

    def disc(s0):
        pts, w = [], []
        for rr_ in np.arange(0.125, R, 0.25):
            na = max(8, int(2 * np.pi * rr_ / 0.25))
            a = (np.arange(na) + 0.5) / na * 2 * np.pi
            pts.append(ax * s0 + rr_ * np.cos(a)[:, None] * ey + rr_ * np.sin(a)[:, None] * nz)
            w.append(np.full(na, 2 * np.pi * rr_ * 0.25 / na))
        return np.vstack(pts), np.concatenate(w)

    m = run_model(mesh, h, p, n, disc(0.0), [(*disc(L), -P * nz)], shift, alpha, kappa, gamma)
    a = np.linspace(0, 2 * np.pi, 360, endpoint=False)
    ss = np.arange(45.125, 55.0, 0.25)
    S, A = np.meshgrid(ss, a, indexing="ij")
    rad = np.cos(A).reshape(-1, 1) * ey + np.sin(A).reshape(-1, 1) * nz
    pts = ax * S.reshape(-1, 1) + R * rad
    inward = -rad
    sel = np.abs(np.sin(A)).ravel() > 0.7                          # 曲げの上下 ±45° の帯
    M = P * (L - 50.0)
    theory = M * R / (np.pi * R ** 4 / 4)
    out = dict(case="bar", angle=angle, alpha=alpha, kappa=kappa, gamma=gamma, shift=list(shift), theory=theory, **m.info)
    for k, v in readings(m, pts, inward).items():
        w = np.abs(np.sin(A)).ravel()
        out[f"mid_{k}_peak"] = float(np.nanmax(v[sel]))
        out[f"mid_{k}_ratio_peak"] = float(np.nanmax(v[sel]) / theory)
        out[f"mid_{k}_mean_top"] = float(np.nanmean(v[w > 0.97]))
    return out, m


if __name__ == "__main__":
    which = sys.argv[1]
    h, p, n = float(sys.argv[2]), int(sys.argv[3]), int(sys.argv[4])
    kw = {}
    for a in sys.argv[5:]:
        k, v = a.split("=")
        kw[k] = tuple(float(x) for x in v.split(",")) if "," in v else float(v)
    fn = dict(cantilever=cantilever, hole=plate_hole, bar=bar)[which]
    out, _ = fn(h, p, n, **kw)
    print(json.dumps({k: (round(v, 4) if isinstance(v, float) else v) for k, v in out.items()}, ensure_ascii=False))

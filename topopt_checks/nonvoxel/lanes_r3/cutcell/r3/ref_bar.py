"""ボクセル(採点と同じ 8 節点六面体)と 2 次四面体で、片持ちの丸棒と穴あき板の「深さの読み」を解く。
bodyfit の venv(TetGen 入り)で走らせる:  <bodyfit>/.venv/Scripts/python.exe ref_bar.py bar|hole ...
"""
import json
import sys
import time

sys.path.insert(0, r"<lab>/lanes/bodyfit")
import numpy as np  # noqa: E402
import manifold3d as m3  # noqa: E402

from bodyfit import bench, bench_voxel, tet10, verify  # noqa: E402

E, NU = 2000.0, 0.3


def vox_bar(h, angle):
    L, R, P = 100.0, 5.0, 10.0
    th = np.radians(angle)
    ax = np.array([np.cos(th), 0, np.sin(th)])
    nz_ = np.array([-np.sin(th), 0, np.cos(th)])
    ey = np.array([0, 1.0, 0])
    corners = np.array([ax * s + ey * y + nz_ * z for s in (0, L) for y in (-R, R) for z in (-R, R)])
    lo = corners.min(0) - 2 * h
    shape = tuple(int(np.ceil(x)) for x in (corners.max(0) - lo + 2 * h) / h)
    cen = lo + (np.stack(np.meshgrid(*[np.arange(n) for n in shape], indexing="ij"), -1) + 0.5) * h
    s = cen @ ax
    q = cen @ nz_
    material = (s >= 0) & (s <= L) & (np.hypot(q, cen[..., 1]) <= R)
    ijk, xyz = bench_voxel.node_grid(shape, h, lo)
    live = bench_voxel.material_nodes(material)
    sn = xyz @ ax
    fixed = ijk[live & (sn <= 0.5 * h)]
    load = ijk[live & (sn >= L - 0.5 * h)]
    t0 = time.perf_counter()
    vm, rel = bench_voxel.solve(material, h, fixed, load, -P * nz_)
    vals, ang = [], []
    for f in range(6):
        axis, step = f // 2, (-1 if f % 2 == 0 else 1)
        pc = cen.copy()
        pc[..., axis] += step * 0.5 * h
        v = vm[..., f]
        m = np.isfinite(v) & (np.abs(pc @ ax - 50) <= 5)
        vals.append(v[m])
        ang.append(np.arctan2(pc[..., 1][m] * 0 + (pc @ nz_)[m], pc[..., 1][m]))
    v = np.concatenate(vals)
    a = np.concatenate(ang)
    band = np.abs(np.sin(a)) > 0.7
    top = np.abs(np.sin(a)) > 0.97
    theory = P * 50 * R / (np.pi * R ** 4 / 4)
    return dict(method="voxel", h=h, angle=angle, cells=int(material.sum()), peak=float(v[band].max()),
                peak_ratio=float(v[band].max() / theory), top_mean=float(v[top].mean()), top_ratio=float(v[top].mean() / theory),
                theory=theory, seconds=round(time.perf_counter() - t0, 1), residual=rel)


def tet_bar(h, segs):
    L, R, P = 100.0, 5.0, 10.0
    cyl = m3.Manifold.cylinder(L, R, R, segs).rotate((0, 90, 0))
    v, f = bench.mesh_of(cyl)
    t0 = time.perf_counter()
    nodes4, tets4 = tet10.tetrahedralize(v, f, h, minratio=2.0)
    nodes, tets = tet10.to_quadratic(nodes4, tets4)
    model = tet10.Model(nodes, tets, E, NU)
    fixed = np.flatnonzero(np.abs(nodes[:, 0]) < 1e-6)
    F, _ = bench.surface_load(model, lambda c: np.abs(c[:, 0] - L) < 1e-6, (0, 0, -P / (np.pi * R ** 2)))
    u = model.solve((3 * fixed[:, None] + np.arange(3)).ravel(), F)
    c, area, vm, elem = tet10.surface_stress(model, u)
    sel = (np.abs(c[:, 0] - 50) <= 5) & (np.hypot(c[:, 1], c[:, 2]) > R - 0.05)
    ang = np.arctan2(c[:, 2], c[:, 1])
    band = sel & (np.abs(np.sin(ang)) > 0.7)
    top = sel & (np.abs(np.sin(ang)) > 0.97)
    theory = P * 50 * R / (np.pi * R ** 4 / 4)
    hs = verify.hotspot(model, u, c, elem, band)
    d4 = verify._depth_one(model, u, c, elem, band, 0.4)
    out = dict(method="tet2", h=h, segs=segs, tets=len(tets), ndof=3 * len(nodes), peak=float(vm[band].max()),
               peak_ratio=float(vm[band].max() / theory), top_mean=float(vm[top].mean()), top_ratio=float(vm[top].mean() / theory),
               theory=theory, seconds=round(time.perf_counter() - t0, 1), residual=model.relative_residual,
               d025_peak=float(np.nanmax(hs["d0"][band])), x_peak=float(np.nanmax(hs["extrapolated"][band])),
               d04_peak=float(np.nanmax(d4[band])))
    return out


def tet_hole(h):
    """穴あき板(bench.plate_hole と同じ)の穴の縁で、表面・深さ 0.25 / 0.4 mm・外挿の最大と上位 4 mm²。"""
    Lx, W, t, d, Fx = 160.0, 40.0, 4.0, 8.0, 1000.0
    plate = m3.Manifold.cube((Lx, W, t)).translate((-Lx / 2, -W / 2, 0))
    hole = m3.Manifold.cylinder(t + 2, d / 2, d / 2, 256).translate((0, 0, -1))
    v, f = bench.mesh_of(plate - hole)
    extra = []
    hh = h / 3
    for r in np.arange(d / 2 + hh, d / 2 + 4.0, hh):
        n = int(2 * np.pi * r / hh)
        for z in np.arange(hh, t - hh / 2, hh):
            a = np.linspace(0, 2 * np.pi, n, endpoint=False)
            extra.append(np.c_[r * np.cos(a), r * np.sin(a), np.full(n, z)])
    extra = np.vstack(extra)
    t0 = time.perf_counter()
    nodes4, tets4 = tet10.tetrahedralize(v, f, h, extra_points=extra)
    nodes, tets = tet10.to_quadratic(nodes4, tets4)
    model = tet10.Model(nodes, tets, E, NU)
    fixed = np.flatnonzero(np.abs(nodes[:, 0] + Lx / 2) < 1e-6)
    F, _ = bench.surface_load(model, lambda c: np.abs(c[:, 0] - Lx / 2) < 1e-6, (Fx / (W * t), 0, 0))
    u = model.solve((3 * fixed[:, None] + np.arange(3)).ravel(), F)
    c, area, vm, elem = tet10.surface_stress(model, u)
    on = np.abs(np.hypot(c[:, 0], c[:, 1]) - d / 2) < 0.05
    hs = verify.hotspot(model, u, c, elem, on)
    d4 = verify._depth_one(model, u, c, elem, on, 0.4)
    heywood = (2 + (1 - d / W) ** 3) * Fx / ((W - d) * t)
    out = dict(method="tet2", h=h, tets=len(tets), ndof=3 * len(nodes), heywood=heywood,
               seconds=round(time.perf_counter() - t0, 1), residual=model.relative_residual)
    for name, val in (("S", vm), ("d025", hs["d0"]), ("d04", d4), ("X", hs["extrapolated"])):
        val = np.nan_to_num(val, nan=0.0)
        out[f"{name}_max"] = float(val[on].max())
        out[f"{name}_top4"] = tet10.top_area(val[on], area[on], 4.0)
    return out


if __name__ == "__main__":
    which = sys.argv[1]
    if which == "bar":
        for h in (1.0, 0.667):
            for ang in (0.0, 30.0):
                print(json.dumps(vox_bar(h, ang)), flush=True)
        for h, segs in ((2.5, 64), (1.25, 64), (1.25, 128)):
            print(json.dumps(tet_bar(h, segs)), flush=True)
    elif which == "hole":
        for h in (4.0, 2.0, 1.0):
            print(json.dumps(tet_hole(h)), flush=True)

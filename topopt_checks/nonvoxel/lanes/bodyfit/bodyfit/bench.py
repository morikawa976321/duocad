"""答えの分かる問題で四面体の検証器を確かめる。  python -m bodyfit.bench
1. 片持ち梁 100×10×10: 中央 x∈[45,55] の上下面の応力(梁理論 3.0 MPa)と先端たわみ(2.016 mm)。
2. 穴あき板 160×40×4、穴 φ8: 穴の縁の最大(Heywood Ktn=2+(1-d/W)^3 → 19.63 MPa)。
"""
import sys, time
import numpy as np
import manifold3d as m3
from . import tet10

E, NU = 2000.0, 0.3


def mesh_of(man):
    m = man.to_mesh()
    return np.asarray(m.vert_properties[:, :3], float), np.asarray(m.tri_verts, np.int64)


def near_plane(x, axis, value, tol=1e-6):
    return np.abs(x[:, axis] - value) < tol


def solve_case(v, f, h, fixed_mask_fn, load_fn):
    t0 = time.perf_counter()
    nodes4, tets4 = tet10.tetrahedralize(v, f, h)
    nodes, tets = tet10.to_quadratic(nodes4, tets4)
    model = tet10.Model(nodes, tets, E, NU)
    fixed = np.flatnonzero(fixed_mask_fn(nodes))
    fixed_dofs = (3 * fixed[:, None] + np.arange(3)).ravel()
    F = load_fn(model)
    u = model.solve(fixed_dofs, F)
    return model, u, len(tets), time.perf_counter() - t0


def surface_load(model, select, traction):
    """select(centroid)->bool の境界三角形に一様な表面力(2次三角形の整合荷重: 頂点 0、中間節点 1/3)。"""
    elem, m, tri = tet10.boundary_faces(model.tets)
    p = model.nodes[tri]
    c = p.mean(axis=1)
    keep = select(c)
    F = np.zeros(model.ndof)
    area = 0.5 * np.linalg.norm(np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0]), axis=1)
    total = area[keep].sum()
    for e, mm, a in zip(elem[keep], m[keep], area[keep]):
        fv = tet10.FACE_VERTS[mm]
        for k, (i, j) in enumerate(tet10.EDGES):
            if i in fv and j in fv:
                n = model.tets[e, 4 + k]
                F[3 * n:3 * n + 3] += np.asarray(traction) * a / 3.0
    return F, total


def cantilever(h):
    L, b, t, P = 100.0, 10.0, 10.0, 10.0
    v, f = mesh_of(m3.Manifold.cube((L, b, t)).translate((0, -b / 2, -t / 2)))
    def load(model):
        F, area = surface_load(model, lambda c: np.abs(c[:, 0] - L) < 1e-6, (0, 0, -P / (b * t)))
        return F
    model, u, ne, sec = solve_case(v, f, h, lambda x: near_plane(x, 0, 0.0), load)
    tip = np.abs(model.nodes[:, 0] - L) < 1e-6
    defl = -u[3 * np.flatnonzero(tip) + 2].mean()
    c, area, vm, _ = tet10.surface_stress(model, u)
    sel = (np.abs(np.abs(c[:, 2]) - t / 2) < 1e-6) & (c[:, 0] > 45) & (c[:, 0] < 55)
    mid = float((vm[sel] * area[sel]).sum() / area[sel].sum())
    I = b * t ** 3 / 12
    G = E / (2 * (1 + NU))
    defl_th = P * L ** 3 / (3 * E * I) + P * L / (5 / 6 * G * b * t)
    clamp_max = float(vm[c[:, 0] < 1.0].max())
    return dict(case="cantilever", h=h, tets=ne, sec=round(sec, 1), mid_surface_mpa=mid, theory_mpa=3.0,
                ratio=mid / 3.0, tip_mm=float(defl), tip_theory_mm=defl_th, clamp_max_mpa=clamp_max,
                residual=model.relative_residual)


def plate_hole(h):
    Lx, W, t, d, Fx = 160.0, 40.0, 4.0, 8.0, 1000.0
    plate = m3.Manifold.cube((Lx, W, t)).translate((-Lx / 2, -W / 2, 0))
    hole = m3.Manifold.cylinder(t + 2, d / 2, d / 2, 256).translate((0, 0, -1))
    v, f = mesh_of(plate - hole)
    # 穴の周りを細かくするため、穴の縁から 3mm の環に内部点を足す
    def load(model):
        F, _ = surface_load(model, lambda c: np.abs(c[:, 0] - Lx / 2) < 1e-6, (Fx / (W * t), 0, 0))
        return F
    extra = []
    hh = h / 3
    for r in np.arange(d / 2 + hh, d / 2 + 4.0, hh):
        n = int(2 * np.pi * r / hh)
        for z in np.arange(hh, t - hh / 2, hh):
            a = np.linspace(0, 2 * np.pi, n, endpoint=False)
            extra.append(np.c_[r * np.cos(a), r * np.sin(a), np.full(n, z)])
    extra = np.vstack(extra) if extra else None
    t0 = time.perf_counter()
    nodes4, tets4 = tet10.tetrahedralize(v, f, h, extra_points=extra)
    nodes, tets = tet10.to_quadratic(nodes4, tets4)
    model = tet10.Model(nodes, tets, E, NU)
    fixed = np.flatnonzero(np.abs(nodes[:, 0] + Lx / 2) < 1e-6)
    u = model.solve((3 * fixed[:, None] + np.arange(3)).ravel(), load(model))
    c, area, vm, _ = tet10.surface_stress(model, u)
    onhole = np.abs(np.hypot(c[:, 0], c[:, 1]) - d / 2) < 0.05
    snet = Fx / ((W - d) * t)
    th = (2 + (1 - d / W) ** 3) * snet
    return dict(case="plate_hole", h=h, tets=len(tets), sec=round(time.perf_counter() - t0, 1),
                hole_max_mpa=float(vm[onhole].max()), heywood_mpa=th, ratio=float(vm[onhole].max()) / th,
                top1mm2=tet10.top_area(vm, area, 1.0), residual=model.relative_residual)


if __name__ == "__main__":
    which = sys.argv[1] if len(sys.argv) > 1 else "all"
    if which in ("all", "cantilever"):
        for h in (5.0, 2.5, 1.25):
            print({k: (round(x, 4) if isinstance(x, float) else x) for k, x in cantilever(h).items()}, flush=True)
    if which in ("all", "hole"):
        for h in (4.0, 2.0, 1.0):
            print({k: (round(x, 4) if isinstance(x, float) else x) for k, x in plate_hole(h).items()}, flush=True)


def cantilever_top4(levels=(1.0, 0.5, 0.25)):
    """平らな面だけの片持ち梁で、局所細分(表面の分割+内部点)を重ねても面積上位 4mm² の値が梁理論に留まるか。
    x≥18 の上下面の上位 4mm²。梁理論: 幅 10 の上下2面なので x=20 から 0.2 mm の帯 → 4.79 MPa。"""
    L, b, t, P = 100.0, 10.0, 10.0, 10.0
    v, f = mesh_of(m3.Manifold.cube((L, b, t)).translate((0, -b / 2, -t / 2)))
    th = P * (L - 20.1) * (t / 2) / (b * t ** 3 / 12)
    surf = (v, f)
    extra = np.zeros((0, 3))
    out = []
    for s in (None,) + tuple(levels):
        if s is not None:
            roi = np.array([[x, y, z] for x in np.arange(18, 26, s) for y in np.arange(-5, 5.01, s) for z in (-5, 5)])
            surf = tet10.refine_surface(*surf, roi, 4 * s, 1.2 * s)
            g = np.array([[x, y, z] for x in np.arange(17, 27, s) for y in np.arange(-4.6, 4.61, s)
                          for z in np.r_[np.arange(-4.6, -4.6 + 4 * s, s), np.arange(4.6 - 4 * s, 4.61, s)]])
            extra = np.vstack([extra, g])
        nodes4, tets4 = tet10.tetrahedralize(*surf, 3.0, extra_points=extra, minratio=2.0)
        nodes, tets = tet10.to_quadratic(nodes4, tets4)
        model = tet10.Model(nodes, tets, E, NU)
        fixed = np.flatnonzero(np.abs(nodes[:, 0]) < 1e-6)
        F, _ = surface_load(model, lambda c: np.abs(c[:, 0] - L) < 1e-6, (0, 0, -P / (b * t)))
        u = model.solve((3 * fixed[:, None] + np.arange(3)).ravel(), F)
        c, area, vm, _ = tet10.surface_stress(model, u)
        sel = c[:, 0] >= 18
        top4 = tet10.top_area(vm[sel], area[sel], 4.0)
        out.append(dict(level=s, tets=len(tets), top4=round(top4, 4), theory=round(th, 4), ratio=round(top4 / th, 4),
                        max=round(float(vm[sel].max()), 3)))
        print(out[-1], flush=True)
    return out


def cantilever_hotspot():
    """補助の指標(内側2点の外挿)が平らな梁の表面応力を再現するか。中央 x∈[45,55] の上下面、梁理論 3.0 MPa。"""
    from . import verify
    L, b, t, P = 100.0, 10.0, 10.0, 10.0
    v, f = mesh_of(m3.Manifold.cube((L, b, t)).translate((0, -b / 2, -t / 2)))
    for h in (2.5, 1.25):
        nodes4, tets4 = tet10.tetrahedralize(v, f, h, minratio=2.0)
        nodes, tets = tet10.to_quadratic(nodes4, tets4)
        model = tet10.Model(nodes, tets, E, NU)
        fixed = np.flatnonzero(np.abs(nodes[:, 0]) < 1e-6)
        F, _ = surface_load(model, lambda c: np.abs(c[:, 0] - L) < 1e-6, (0, 0, -P / (b * t)))
        u = model.solve((3 * fixed[:, None] + np.arange(3)).ravel(), F)
        c, area, vm, elem = tet10.surface_stress(model, u)
        sel = (np.abs(np.abs(c[:, 2]) - t / 2) < 1e-6) & (c[:, 0] > 45) & (c[:, 0] < 55)
        hs = verify.hotspot(model, u, c, elem, sel)
        e = hs["extrapolated"][sel]
        print(dict(h=h, surface=round(float(np.average(vm[sel], weights=area[sel])), 4),
                   hotspot=round(float(np.nanmean(e)), 4), depth025=round(float(np.nanmean(hs["d0"][sel])), 4),
                   unlocated=int(np.isnan(e).sum()), theory=3.0), flush=True)


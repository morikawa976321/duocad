"""同じ答えの分かる問題を、採点と同じボクセル解析(duocad の8節点六面体・露出面の面中心の値)で解く。

    .venv/Scripts/python.exe -m bodyfit.bench_voxel [spacing=0.667]

1. 片持ち梁 100×10×10(軸に沿う / 長手を y 軸回りに 30° 傾けた)の中央の表面応力(梁理論 3.0 MPa)。
2. 穴あき板 160×40×4、穴 φ8: 穴の縁の最大と面積上位 4 mm² の値(Heywood 19.63 MPa)。
"""
import sys

import numpy as np

from . import verify  # noqa: F401  (ref/repo を sys.path に足す)
from duocad.topopt import acceptance, stress  # noqa: E402

E = 2000.0


def solve(material, h, fixed_nodes, load_nodes, force):
    nx, ny, nz = material.shape
    ids = lambda ijk: ijk[:, 0] * (ny + 1) * (nz + 1) + ijk[:, 1] * (nz + 1) + ijk[:, 2]
    fixed = (3 * ids(fixed_nodes)[:, None] + np.arange(3)).ravel()
    load = np.zeros(3 * (nx + 1) * (ny + 1) * (nz + 1))
    ln = ids(load_nodes)
    for c in range(3):
        load[3 * ln + c] += force[c] / len(ln)

    class G:
        spacing = h
    model, _, u, scale, rel = acceptance.solve_material(material, G, fixed, load, youngs_modulus_mpa=E,
                                                        solver="auto")
    return stress.exposed_face_von_mises(model, u, material, scale), rel


def node_grid(shape, h, origin):
    nx, ny, nz = shape
    i, j, k = np.meshgrid(np.arange(nx + 1), np.arange(ny + 1), np.arange(nz + 1), indexing="ij")
    ijk = np.c_[i.ravel(), j.ravel(), k.ravel()]
    return ijk, origin + ijk * h


def material_nodes(material):
    """材料要素の角になっている節点(bool、節点格子の形)。"""
    nx, ny, nz = material.shape
    out = np.zeros((nx + 1, ny + 1, nz + 1), bool)
    for a in (0, 1):
        for b in (0, 1):
            for c in (0, 1):
                out[a:a + nx, b:b + ny, c:c + nz] |= material
    return out.ravel()


def cantilever(h, angle_deg):
    L, b, t, P = 100.0, 10.0, 10.0, 10.0
    th = np.radians(angle_deg)
    ax = np.array([np.cos(th), 0, np.sin(th)])        # 長手
    nz_ = np.array([-np.sin(th), 0, np.cos(th)])      # 高さ方向
    ext = np.abs(ax) * L + np.abs(nz_) * t
    lo = np.array([0, -b / 2, -t / 2 * np.cos(th)]) - 2 * h
    shape = tuple(int(np.ceil(x)) for x in (np.array([ext[0], b, ext[2]]) + 4 * h) / h)
    cen = lo + (np.stack(np.meshgrid(*[np.arange(n) for n in shape], indexing="ij"), -1) + 0.5) * h
    s = cen @ ax
    z = cen @ nz_
    material = (s >= 0) & (s <= L) & (np.abs(cen[..., 1]) <= b / 2) & (np.abs(z) <= t / 2)
    ijk, xyz = node_grid(shape, h, lo)
    live = material_nodes(material)
    sn = xyz @ ax
    fixed = ijk[live & (sn <= 0.5 * h)]
    load = ijk[live & (sn >= L - 0.5 * h)]
    vm, rel = solve(material, h, fixed, load, -P * nz_)
    # 面中心の座標
    sel_vals = []
    for f in range(6):
        axis, step = f // 2, (-1 if f % 2 == 0 else 1)
        pc = cen.copy()
        pc[..., axis] += step * 0.5 * h
        v = vm[..., f]
        m = np.isfinite(v) & (np.abs(pc @ ax - 50) <= 5) & (np.abs(pc @ nz_) > t / 2 - 1.01 * h)
        sel_vals.append(v[m])
    vals = np.concatenate(sel_vals)
    return dict(case="voxel_cantilever", spacing=h, angle=angle_deg, cells=int(material.sum()),
                mid_surface_mean_mpa=float(vals.mean()), mid_surface_max_mpa=float(vals.max()), theory=3.0,
                ratio_mean=float(vals.mean() / 3.0), residual=rel)


def plate_hole(h):
    Lx, W, t, d, Fx = 160.0, 40.0, 4.0, 8.0, 1000.0
    lo = np.array([-Lx / 2, -W / 2, 0.0])
    shape = tuple(int(round(x / h)) for x in (Lx, W, t))
    hh = np.array([Lx, W, t]) / np.array(shape)      # 板の寸法に合わせた格子(ほぼ h)
    hx = float(hh.mean())
    cen = lo + (np.stack(np.meshgrid(*[np.arange(n) for n in shape], indexing="ij"), -1) + 0.5) * hh
    material = np.hypot(cen[..., 0], cen[..., 1]) > d / 2
    ijk, xyz = node_grid(shape, hh, lo)
    live = material_nodes(material)
    fixed = ijk[live & (xyz[:, 0] <= -Lx / 2 + 1e-6)]
    load = ijk[live & (xyz[:, 0] >= Lx / 2 - 1e-6)]
    vm, rel = solve(material, hx, fixed, load, (Fx, 0, 0))
    near = np.hypot(cen[..., 0], cen[..., 1]) < d / 2 + 3 * hx
    v = vm[near]
    v = v[np.isfinite(v)]
    th = (2 + (1 - d / W) ** 3) * Fx / ((W - d) * t)
    top4 = np.sort(v)[::-1][int(np.ceil(4.0 / hx ** 2)) - 1]
    return dict(case="voxel_plate_hole", spacing=hx, hole_face_max_mpa=float(v.max()), top4_mpa=float(top4),
                heywood_mpa=th, ratio_max=float(v.max() / th), ratio_top4=float(top4 / th), residual=rel)


if __name__ == "__main__":
    h = float(sys.argv[1]) if len(sys.argv) > 1 else 0.667
    for ang in (0.0, 30.0):
        print({k: (round(x, 4) if isinstance(x, float) else x) for k, x in cantilever(h, ang).items()}, flush=True)
    print({k: (round(x, 4) if isinstance(x, float) else x) for k, x in plate_hole(h).items()}, flush=True)

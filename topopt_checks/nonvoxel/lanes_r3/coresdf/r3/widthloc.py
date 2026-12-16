"""採点と同じ finalize → final_width の中軸の幅で、幅不足の点の位置を出す。

使い方: <python> r3/widthloc.py <case> <形.npz> [--top 12]
final_width.measure_samples と同じ判定(コピー)で、不足の中軸点の座標とその幅を返す。
"""
from __future__ import annotations

import argparse
import math
import sys
from pathlib import Path

import numpy as np
from scipy import ndimage

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "r3"))
sys.path.insert(0, str(ROOT / "topopt_checks" / "sdf_remodel"))
sys.path.insert(0, str(ROOT))

from duocad.topopt import final_width, finalize, voxelize  # noqa: E402


def medial_widths(vertices, faces, spacing, required_mm):
    """final_width.measure_samples の本体と同じ。(width, center, h) を返す。"""
    vertices = np.asarray(vertices, float)
    faces = np.asarray(faces)
    grid = final_width._sampling_grid(vertices, float(spacing), final_width.MAX_SAMPLES)
    soup = voxelize.TriangleSoup(positions=vertices, triangles=faces, face_index=np.zeros(len(faces), dtype=np.int64))
    inside = voxelize.occupancy(soup, grid, allow_empty=True)[0]
    return measure_points(inside, grid)


def measure_points(inside, grid):
    h = float(grid.spacing)
    feature = ndimage.distance_transform_edt(inside, return_distances=False, return_indices=True)
    cos_limit = math.cos(math.radians(final_width.MEDIAL_MIN_ANGLE_DEG))
    widths, centers = [], []
    for axis in range(3):
        lead = [slice(None)] * 3
        tail = [slice(None)] * 3
        lead[axis], tail[axis] = slice(None, -1), slice(1, None)
        both = inside[tuple(lead)] & inside[tuple(tail)]
        if not both.any():
            continue
        p = np.argwhere(both)
        q = p.copy()
        q[:, axis] += 1
        fp = feature[:, p[:, 0], p[:, 1], p[:, 2]].T.astype(float)
        fq = feature[:, q[:, 0], q[:, 1], q[:, 2]].T.astype(float)
        mid = (p + q) / 2.0
        u, v = fp - mid, fq - mid
        nu, nv = np.linalg.norm(u, axis=1), np.linalg.norm(v, axis=1)
        cos = np.einsum("ij,ij->i", u, v) / np.maximum(nu * nv, 1e-12)
        medial = (cos < cos_limit) & (nu + nv - 1.0 > final_width.NOISE_FLOOR_SAMPLES)
        widths.append((nu[medial] + nv[medial] - 1.0) * h)
        centers.append(np.asarray(grid.origin) + (mid[medial] + 0.5) * h)
    return (np.concatenate(widths) if widths else np.zeros(0),
            np.concatenate(centers) if centers else np.zeros((0, 3)), h)


def clusters(points, width, radius):
    """近い不足点を塊にして (代表位置, 点数, 最小幅) を太さの小さい順に返す。"""
    order = np.argsort(width)
    used = np.zeros(len(points), bool)
    out = []
    for i in order:
        if used[i]:
            continue
        near = (np.linalg.norm(points - points[i], axis=1) < radius) & ~used
        used |= near
        out.append((points[i], int(near.sum()), float(width[i])))
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("case")
    ap.add_argument("mesh")
    ap.add_argument("--top", type=int, default=12)
    ap.add_argument("--no-finalize", action="store_true")
    args = ap.parse_args()
    from run_sdf import CASES
    from bench_common import load_problem
    model, kw = CASES[args.case]
    prob = load_problem(model, target_safety_factor=2.0, **kw)
    try:
        d = np.load(args.mesh)
        v, f = d["vertices"], d["faces"]
        if not args.no_finalize:
            v, f = finalize.finalize(np.asarray(v, float), np.asarray(f, np.int64), prob.keep_shapes, prob.exclude_shapes)
        req = float(prob.resolved.min_width.requested_mm)
        w, c, h = medial_widths(v, f, prob.prepared.space.grid.spacing, req)
        thin = w < req - h
        print(f"required {req} tol {h} medial {len(w)} thin {int(thin.sum())} min {w.min() if len(w) else None}")
        for pos, n, mn in clusters(c[thin], w[thin], 2.0)[: args.top]:
            print(f"  pos=({pos[0]:.1f},{pos[1]:.1f},{pos[2]:.1f}) n={n} min={mn:.2f}")
    finally:
        prob.cleanup()


if __name__ == "__main__":
    main()

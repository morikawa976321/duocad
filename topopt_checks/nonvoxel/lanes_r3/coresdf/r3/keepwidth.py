"""保持ソリッドだけ(除外を引いたもの)の最小幅と、提出形の幅不足点のうち保持の近くにあるものの数を出す。

使い方: <python> r3/keepwidth.py <case> [形.npz ...]
保持だけで幅が足りない題材(hanger90)で、提出形の幅不足が方式でなく保持ボディ側の細さに由来するかを見る。
不足点は、保持だけの形でも不足になる位置(1.5 標本間隔以内)かどうかで分ける。
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "r3"))
sys.path.insert(0, str(ROOT / "topopt_checks" / "sdf_remodel"))
sys.path.insert(0, str(ROOT))

import manifold3d as m3  # noqa: E402
from scipy.spatial import cKDTree  # noqa: E402

import widthloc  # noqa: E402
from run_sdf import CASES  # noqa: E402
from bench_common import load_problem  # noqa: E402
from duocad.topopt import finalize  # noqa: E402


def man(v, f):
    return m3.Manifold(m3.Mesh(vert_properties=np.asarray(v, np.float32), tri_verts=np.asarray(f, np.uint32)))


def main() -> None:
    case = sys.argv[1]
    model, kw = CASES[case]
    prob = load_problem(model, target_safety_factor=2.0, **kw)
    try:
        req = float(prob.resolved.min_width.requested_mm)
        sp = float(prob.prepared.space.grid.spacing)
        keep = None
        for s in prob.keep_shapes:
            v, f = finalize.tessellate_body(s)[:2]
            keep = man(v, f) if keep is None else keep + man(v, f)
        for s in prob.exclude_shapes:
            v, f = finalize.tessellate_body(s)[:2]
            keep = keep - man(v, f)
        g = keep.to_mesh()
        kv, kf = np.asarray(g.vert_properties, float)[:, :3], np.asarray(g.tri_verts, np.int64)
        w, c, hs = widthloc.medial_widths(kv, kf, sp, req)
        thin = w < req - hs
        print(f"keep-only: required {req} sampling {hs:.3f} medial {len(w)} thin {int(thin.sum())} min {w.min():.2f}")
        tree = cKDTree(c[thin]) if thin.any() else None
        for path in sys.argv[2:]:
            d = np.load(path)
            v, f = finalize.finalize(np.asarray(d["vertices"], float), np.asarray(d["faces"], np.int64),
                                     prob.keep_shapes, prob.exclude_shapes)
            w2, c2, hs2 = widthloc.medial_widths(v, f, sp, req)
            thin2 = w2 < req - hs2
            near = (tree.query(c2[thin2])[0] <= 1.5 * hs2) if (thin2.any() and tree is not None) else np.zeros(0, bool)
            print(f"{path}: medial {len(w2)} thin {int(thin2.sum())} min {w2.min():.2f}; "
                  f"thin points at keep-only thin positions: {int(near.sum())}, new: {int(thin2.sum() - near.sum())}")
    finally:
        prob.cleanup()


if __name__ == "__main__":
    main()

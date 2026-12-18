"""題材の条件(拘束面・荷重面の三角形、力、除外域の格子)と、finalize 後の形を1つの npz にまとめる。

duocad の題材読み込み(数秒〜十数秒)を毎回避けるための写し。  python dump_case.py <case> <shape.npz> <out.npz>
shape.npz が '-' なら条件だけ書く。
"""
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, r"<lab>/ref")
import score  # noqa: E402  (ref/repo を sys.path に足す)
from duocad.topopt import anchor, finalize, stress  # noqa: E402


def main(case, shape, out):
    prob = score.load_case(case)
    try:
        cond, space = prob.prepared.conditions, prob.prepared.space
        grid = space.grid
        d = dict(case=case, grid_origin=np.asarray(grid.origin, float), grid_spacing=float(grid.spacing),
                 grid_shape=np.asarray(grid.shape, np.int64), young=float(cond.youngs_modulus_mpa),
                 allowable=float(cond.allowable_mpa))
        soup = space.soup
        nodes = []
        for tag, faces in (("fixed", cond.fixed_faces), ("load", cond.load_faces)):
            for n, k in enumerate(faces):
                d[f"{tag}{n}_tris"] = soup.positions[soup.triangles[soup.face_index == k]]
                nodes.append(anchor.face_node_ids(cond.table, k))
            d[f"n_{tag}"] = len(faces)
        d["forces"] = np.asarray(cond.forces, float)
        d["layer"] = stress.boundary_layer_cells(grid.shape, np.concatenate(nodes))
        d["keep"] = (np.zeros(grid.shape, bool) if cond.keep_cells is None else np.asarray(cond.keep_cells, bool))
        d["design_mask"] = np.asarray(space.mask, bool)
        if shape != "-":
            s = np.load(shape)
            v, f = finalize.finalize(np.asarray(s["vertices"], float), np.asarray(s["faces"], np.int64),
                                     prob.keep_shapes, prob.exclude_shapes)
            d["vertices"], d["faces"] = np.asarray(v, float), np.asarray(f, np.int64)
        np.savez_compressed(out, **d)
        print("ok", out, {k: (v.shape if hasattr(v, "shape") else v) for k, v in d.items() if k != "case"})
    finally:
        prob.cleanup()


if __name__ == "__main__":
    main(*sys.argv[1:4])

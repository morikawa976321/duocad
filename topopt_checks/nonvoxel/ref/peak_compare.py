"""四面体で応力が高かった点の周りを、ボクセル採点がどう見ているかを出す。

使い方: <python> peak_compare.py <case> <mesh.npz> x,y,z [x,y,z ...] [--spacing 0.3334]
各点から半径 1.5 mm のセルについて、露出面の von Mises の最大と、部材域・保持・境界層の内訳を出す。
"""
import argparse

import numpy as np

import score
from duocad.topopt import final_check, stress

SEEN = {}
_strength = final_check._strength
_solve = final_check.acceptance.solve_material


def strength(material, region, keep, layer, fine, fixed, load, conditions, target, solver=None):
    SEEN.update(material=material, region=region, keep=keep, layer=layer, fine=fine)
    return _strength(material, region, keep, layer, fine, fixed, load, conditions, target, solver)


def solve_material(*args, **kwargs):
    out = _solve(*args, **kwargs)
    SEEN.update(model=out[0], u=out[2], scale=out[3])
    return out


final_check._strength = strength
final_check.acceptance.solve_material = solve_material


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("case")
    ap.add_argument("mesh")
    ap.add_argument("points", nargs="+")
    ap.add_argument("--spacing", type=float, default=0.3334)
    args = ap.parse_args()
    d = np.load(args.mesh)
    final_check.MEASURE_SPACING_MM = args.spacing
    r = score.score(args.case, d["vertices"], d["faces"])
    material, region, keep, layer, fine = (SEEN[k] for k in ("material", "region", "keep", "layer", "fine"))
    faces = stress.exposed_face_von_mises(SEEN["model"], SEEN["u"], material, SEEN["scale"])
    faces = np.asarray(faces).reshape(material.shape + (6,))
    top = np.nanmax(np.where(np.isfinite(faces), faces, -np.inf), axis=-1)
    axes = [np.asarray(fine.centers_1d(a)) for a in range(3)]
    X, Y, Z = np.meshgrid(*axes, indexing="ij")
    print(f"sf {r['safety_factor']:.2f} spacing {r['spacing_mm']:.3f}")
    for text in args.points:
        p = np.array([float(x) for x in text.split(",")])
        near = ((X - p[0]) ** 2 + (Y - p[1]) ** 2 + (Z - p[2]) ** 2) <= 1.5 ** 2
        parts = {}
        for name, mask in (("部材域", region), ("保持", keep & material), ("境界層", layer & material & ~keep)):
            sel = near & mask & np.isfinite(top) & (top > 0)
            parts[name] = f"{int(sel.sum())}セル 最大{float(top[sel].max()):.1f}" if sel.any() else "0"
        print(f"  点 {text}: 材料 {int((near & material).sum())} / 全 {int(near.sum())} セル; "
              + ", ".join(f"{k} {v}" for k, v in parts.items()))
    mask = region[..., None] & np.isfinite(faces) & (faces > 0)
    values = faces[mask]
    order = np.argsort(values)[::-1][:int(np.ceil(4.0 / fine.spacing ** 2))]
    cells = np.argwhere(mask)[order][:, :3]
    pos = np.stack([axes[a][cells[:, a]] for a in range(3)], axis=1)
    print(f"  ボクセルの上位 4 mm2: 値 {values[order][-1]:.1f} MPa 以上, 中心 {np.round(pos.mean(0), 1).tolist()}, "
          f"範囲 {np.round(pos.min(0), 1).tolist()} .. {np.round(pos.max(0), 1).tolist()}")


if __name__ == "__main__":
    main()

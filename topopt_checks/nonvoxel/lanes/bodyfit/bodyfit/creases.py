"""点の周りの凹の稜(材料の内角が 180° を超える辺)の鋭さと、その稜が保持ボディの面に接するか(finalize の和でできた稜)を調べる。

    .venv/Scripts/python.exe -m bodyfit.creases <case> <mesh.npz> x,y,z [x,y,z ...] [--radius 1.5]
"""
import argparse

import numpy as np

from . import tet10, verify


def edges_with_angles(v, f):
    e = np.stack([f[:, [0, 1]], f[:, [1, 2]], f[:, [2, 0]]], axis=1).reshape(-1, 2)
    opp = np.stack([f[:, 2], f[:, 0], f[:, 1]], axis=1).reshape(-1)
    tri = np.repeat(np.arange(len(f)), 3)
    key = np.sort(e, axis=1)
    order = np.lexsort((key[:, 1], key[:, 0]))
    k = key[order]
    same = np.all(k[1:] == k[:-1], axis=1)
    i = order[:-1][same]
    j = order[1:][same]                                   # 辺を共有する2面(多様体なら1組)
    n = np.cross(v[f[:, 1]] - v[f[:, 0]], v[f[:, 2]] - v[f[:, 0]])
    n /= np.linalg.norm(n, axis=1, keepdims=True)
    n1, n2 = n[tri[i]], n[tri[j]]
    a, b = v[e[i, 0]], v[e[i, 1]]
    concave = np.einsum("ni,ni->n", n1, v[opp[j]] - a) > 1e-9  # 相手の面の頂点が自分の面の外側 → 凹
    turn = np.degrees(np.arccos(np.clip(np.einsum("ni,ni->n", n1, n2), -1, 1)))
    inner = np.where(concave, 180 + turn, 180 - turn)       # 材料の内角
    return 0.5 * (a + b), inner, tri[i], tri[j]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("case")
    ap.add_argument("mesh")
    ap.add_argument("points", nargs="+")
    ap.add_argument("--radius", type=float, default=1.5)
    a = ap.parse_args()
    d = np.load(a.mesh)
    c = verify.Case(a.case, d["vertices"], d["faces"])
    try:
        mid, inner, t1, t2 = edges_with_angles(c.v, c.f)
        cen = c.v[c.f].mean(axis=1)
        on_keep = tet10.distance_to_triangles(cen, c.soup_tris) < 0.02    # 面が題材(保持ボディ)の面の上にある
        for s in a.points:
            p = np.array([float(x) for x in s.split(",")])
            near = np.linalg.norm(mid - p, axis=1) < a.radius
            if not near.any():
                print(s, "辺なし"); continue
            k = np.flatnonzero(near)[np.argmax(inner[near])]
            kind = ("和の稜(片側が保持ボディの面)" if on_keep[t1[k]] != on_keep[t2[k]] else
                    "保持ボディの稜" if on_keep[t1[k]] else "提出の面どうしの折れ目")
            print(s, f"最も鋭い凹の稜: 内角 {inner[k]:.0f}°、位置 {mid[k].round(2).tolist()}、{kind}、"
                     f"距離 {np.linalg.norm(mid[k] - p):.2f} mm、半径内の凹の稜(内角>200°)の数 {int((near & (inner > 200)).sum())}")
    finally:
        c.close()


if __name__ == "__main__":
    main()

"""凹の稜を半径 r で丸める(半径 r の球によるクロージング = r 膨らませてから r 縮める)。pymeshlab の一様格子の距離場から切る。

    .venv/Scripts/python.exe -m bodyfit.rounding <case> <mesh.npz> <out.npz> [--r 0.5] [--cell 0.1]

finalize 後の形(保持ボディの和を含む)を丸める。出力は finalize の前の提出として採点・verify にそのまま渡せる
(保持の和をもう一度取っても丸めた形は変わらない)。
"""
import argparse

import numpy as np


MAX_TRIANGLES = 200_000


def close(v, f, r=0.5, cell=0.1):
    """戻りの面は閉じた多様体とは限らない(実測: dilution120 の2形で開いた辺 19〜38、非多様体の辺 4〜64。間引きを
    fast_simplification にしても二次誤差の間引きにしても同じ)。採点に渡す前に verify.remesh(fTetWild)を通す。"""
    import pymeshlab as pml
    ms = pml.MeshSet()
    ms.add_mesh(pml.Mesh(vertex_matrix=np.asarray(v, float), face_matrix=np.asarray(f, np.int32)))
    for off in (r, -r):
        ms.generate_resampled_uniform_mesh(cellsize=pml.PureValue(cell), offset=pml.PureValue(off), mergeclosevert=True,
                                           discretize=False, multisample=True, absdist=False)
    if ms.current_mesh().face_number() > MAX_TRIANGLES:
        # 一様格子の面は 100 万三角形を超える。
        ms.meshing_decimation_quadric_edge_collapse(targetfacenum=MAX_TRIANGLES, preservetopology=True,
                                                    preservenormal=True, planarquadric=True)
    m = ms.current_mesh()
    v2, f2 = np.asarray(m.vertex_matrix(), float), np.asarray(m.face_matrix(), np.int64)
    return v2, f2


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("case")
    ap.add_argument("mesh")
    ap.add_argument("out")
    ap.add_argument("--r", type=float, default=0.5)
    ap.add_argument("--cell", type=float, default=0.1)
    a = ap.parse_args()
    from . import verify
    d = np.load(a.mesh)
    c = verify.Case(a.case, d["vertices"], d["faces"])
    try:
        v, f = close(c.v, c.f, a.r, a.cell)
    finally:
        c.close()
    np.savez(a.out, vertices=v, faces=f)
    print(a.out, len(f))


if __name__ == "__main__":
    main()

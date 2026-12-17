"""完成形を印刷する向きごとに、層をはがす引張と層をずらすせん断を出す。

    python layer_tension.py <題材> <形.npz> [--tilt 15]

積層方向 d の引張は d·σ·d、せん断は σd の残り。部材域の露出面を、合否と同じ 4 mm² の順位で読む。
材料は等方のまま解いた応力を読むだけで、層の弱さは剛性に入れていない。
"""
import argparse
import math

import numpy as np

import tiltlib as T
from duocad.topopt import anchor, fem, final_check, finalize, stress


def solve(case, path, factor=3):
    p = T.load_case(case, "A")
    d = np.load(path)
    v, f = finalize.finalize(np.asarray(d["vertices"], float), np.asarray(d["faces"], np.int64), p.keep_shapes, p.exclude_shapes)
    s = T.fine_setup(p, v, f, factor)
    mat, table, cond, h = s["material"], s["table"], s["cond"], float(s["fine"].spacing)
    f0 = sum(table.load_vector([x], cond.forces[i]) for i, x in enumerate(cond.load_faces))
    loads = np.stack([f0, *T.tilted_loads(table, cond.load_faces, cond.forces)])
    model = fem.Model(*mat.shape, fixed_dofs=table.fixed_dofs(cond.fixed_faces), load=f0,
                      extra_fixed_dofs=anchor.floating_dofs(mat), active_mask=mat)
    u, _ = T.solve3(model, mat, loads, "pardiso")
    scale = stress.UnitScale(element_mm=h, load_n=1.0, youngs_modulus_mpa=float(cond.youngs_modulus_mpa),
                             solved_load=1.0, solved_youngs_modulus=float(model.E))
    tensors, _ = T.exposed_face_tensors(model, u, mat, s["region"], scale)
    return tensors, T.top_count(h), final_check.coarse_penalty(h), float(cond.allowable_mpa)


def layer_values(sigma, dirs, count, penalty):
    """sigma (N,6) の順は xx yy zz xy yz zx。戻りは向きごとの (引張, せん断) [MPa]。"""
    i = np.array([[0, 3, 5], [3, 1, 4], [5, 4, 2]])
    t = np.einsum("nij,kj->nki", sigma[:, i], dirs)
    normal = np.einsum("nki,ki->nk", t, dirs)
    shear = np.sqrt(np.maximum((t**2).sum(-1) - normal**2, 0.0))
    return tuple(-np.partition(-a, count - 1, axis=0)[count - 1] * penalty for a in (normal, shear))


def hemisphere(n=200):
    k = np.arange(n) + 0.5
    z, a = k / n, math.pi * (1 + math.sqrt(5)) * k
    r = np.sqrt(1 - z**2)
    return np.vstack([np.eye(3), np.stack([r * np.cos(a), r * np.sin(a), z], 1)])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("case")
    ap.add_argument("npz")
    ap.add_argument("--tilt", type=float, default=15.0)
    a = ap.parse_args()
    tensors, count, penalty, allow = solve(a.case, a.npz)
    dirs, th = hemisphere(), math.radians(a.tilt)
    weights = [(0, [1.0, 0.0, 0.0])] + [(a.tilt, [math.cos(th), math.sin(th) * math.cos(p), math.sin(th) * math.sin(p)])
                                        for p in np.arange(8) * math.pi / 4]
    for tilt in (0, a.tilt):
        rows = [layer_values(np.einsum("b,bnc->nc", w, tensors), dirs, count, penalty) for t, w in weights if t == tilt]
        normal, shear = np.max([r[0] for r in rows], 0), np.max([r[1] for r in rows], 0)
        sf = allow / (T.top_values(tensors, np.array([w for t, w in weights if t == tilt]), count).max() * penalty)
        b, w = int(normal.argmin()), int(normal.argmax())
        print(f"{a.case} 傾き{tilt:g} 安全率{sf:.2f} | 引張 x{normal[0]:.1f} y{normal[1]:.1f} z{normal[2]:.1f} "
              f"最小{normal[b]:.1f}{dirs[b].round(2).tolist()} 最大{normal[w]:.1f} | せん断 x{shear[0]:.1f} y{shear[1]:.1f} z{shear[2]:.1f} 最小の向き{shear[b]:.1f}")


if __name__ == "__main__":
    main()

"""測り方の検算: 片持ち梁(長さ:せい:幅 = 16n:n:2n)で、面中心の応力が TOPOPT_TARGET_FACTOR §4.3 の表と合うこと。"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import numpy as np
import surfmeasure
from duocad.topopt import fem, stress
from duocad.topopt.material import POISSON_RATIO


def run(n, elem):
    nx, ny, nz = 16 * n, 2 * n, n
    ny1, nz1 = ny + 1, nz + 1
    fixed_nodes = np.arange(0, ny1 * nz1)
    fixed = np.concatenate([3 * fixed_nodes + d for d in range(3)])
    tip = np.arange(nx * ny1 * nz1, (nx + 1) * ny1 * nz1)
    f = np.zeros(3 * (nx + 1) * ny1 * nz1)
    f[3 * tip + 2] = -1.0 / len(tip)
    active = np.ones((nx, ny, nz), bool)
    model = fem.Model(nx, ny, nz, fixed_dofs=fixed, load=f, active_mask=active)
    if elem == "i9":
        model.ke = surfmeasure.i9_operators()[0]
    u = model.prepare(np.ones((nx, ny, nz)), 1.0, solver="direct").solve(f[None, :])[0]
    I = ny * nz ** 3 / 12.0
    mid = nx // 2
    sigma = (nx - (mid + 0.5)) * (nz / 2.0) / I
    scale = stress.UnitScale(1.0, 1.0, 1.0, solved_load=1.0)
    faces = surfmeasure.face_von_mises(model, u, active, scale, None, elem)
    ctr = stress.element_stress(model, u).von_mises
    return float(faces[mid, ny // 2, nz - 1, 5] / sigma), float(ctr[mid, ny // 2, nz - 1] / sigma)


if __name__ == "__main__":
    for n in (1, 2, 3):
        for elem in ("h8", "i9"):
            face, ctr = run(n, elem)
            print(f"n={n} {elem}: 上面の面中心/理論 {face:.3f}  要素中心/理論 {ctr:.3f}")

"""円錐の随伴感度(core.adjoint_sensitivity_cone)の検査。K=1(公称だけ)は元の adjoint_sensitivity と一致し、
円錐(複数方向)は有限差分と一致する(小さい片持ち梁、数秒)。落ちたら、レベルセットの円錐の速度場が間違っている。"""
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent / "ls"))
import core  # noqa: E402
import tiltlib as T  # noqa: E402
from duocad.topopt import fem, stress  # noqa: E402

N = (6, 3, 3)


class Fac:
    def __init__(self, model, rho):
        self.p = model.prepare(rho, stress.PENAL, solver="direct")

    def solve(self, rhs):
        return self.p.solve(np.atleast_2d(rhs), cg_rtol=1e-12)


def setup():
    nx, ny, nz = N
    node = lambda i, j, k: (i * (ny + 1) + j) * (nz + 1) + k  # noqa: E731
    fixed = [3 * node(0, j, k) + a for j in range(ny + 1) for k in range(nz + 1) for a in range(3)]
    loads = []
    for a in range(3):
        f = np.zeros(3 * (nx + 1) * (ny + 1) * (nz + 1))
        for j in range(ny + 1):
            for k in range(nz + 1):
                f[3 * node(nx, j, k) + a] = 1.0
        loads.append(f)
    material = np.ones(N, bool)
    material[3, 1, :] = False  # 穴を 1 つ(露出面が増える)
    region = material.copy()
    region[0] = False
    model = fem.Model(*N, fixed_dofs=np.array(fixed), load=loads[0], active_mask=material)
    scale = stress.UnitScale(1.0, 1.0, 70000.0, solved_load=1.0, solved_youngs_modulus=float(model.E))
    return model, np.stack(loads), material, region, scale


def J_of(model, loads, rho, material, region, scale, W):
    prep = model.prepare(rho, stress.PENAL, solver="direct")
    U = prep.solve(loads, cg_rtol=1e-12)
    t, _ = T.exposed_face_tensors(model, U, material, region, scale)
    vm = stress.von_mises(np.einsum("kb,bnc->knc", W, t))
    vmax = vm.max()
    return float(vmax * (np.sum((vm / vmax) ** core.PNORM)) ** (1.0 / core.PNORM))


def test_single_direction_equals_original():
    model, loads, material, region, scale = setup()
    rho = material.astype(float)
    fac = Fac(model, rho)
    U = fac.solve(loads)
    ref = core.adjoint_sensitivity(model, U[0], material, region, scale, fac)
    got = core.adjoint_sensitivity_cone(model, U, material, region, scale, fac, np.array([[1.0, 0.0, 0.0]]))
    assert np.allclose(ref, got, rtol=1e-8, atol=1e-12)


def test_cone_matches_finite_difference():
    model, loads, material, region, scale = setup()
    W, _ = T.cone_weights(15.0, 7.5, 4)
    rho = material.astype(float)
    fac = Fac(model, rho)
    U = fac.solve(loads)
    g = core.adjoint_sensitivity_cone(model, U, material, region, scale, fac, W)
    base = J_of(model, loads, rho, material, region, scale, W)
    for cell in [(1, 1, 1), (2, 0, 2), (4, 2, 1), (5, 1, 0)]:
        d = 1e-5
        r2 = rho.copy()
        r2[cell] -= d
        fd = -(J_of(model, loads, r2, material, region, scale, W) - base) / (-d)  # g = -dJ/drho, drho = -d
        assert np.isclose(g[cell], fd, rtol=2e-3, atol=1e-9 * abs(base)), (cell, g[cell], fd)

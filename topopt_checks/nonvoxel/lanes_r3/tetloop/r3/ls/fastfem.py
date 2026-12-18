"""材料セルだけの H8 を速く解く: K を組み立てて自由度へ縮め、PARDISO で1回分解し、順問題・随伴・傾き荷重を後退代入で解く。

acceptance.solve_material と同じ fem.Model(拘束・荷重・浮いた節点の固定)を使い、線形解法だけを差し替える。
"""
from __future__ import annotations

import time

import numpy as np
import scipy.sparse as sp

from duocad.topopt import anchor, fem, stress

STATS = {"assemble": 0.0, "factor": 0.0, "solve": 0.0, "n": 0}
_SOLVER = None


def _pardiso():
    # PyPardisoSolver() は作るたびに MKL の DLL をファイルシステムで探す(1回 0.3 秒)ので使い回す
    global _SOLVER
    if _SOLVER is None:
        import pypardiso
        _SOLVER = pypardiso.PyPardisoSolver(mtype=2)
    return _SOLVER


class Factored:
    def __init__(self, model, material):
        t0 = time.perf_counter()
        self.model = model
        self.density = material.astype(float)
        kg = model.assemble(self.density, stress.PENAL)
        kf = kg.tocsr()[model.free][:, model.free]
        # PARDISO の対称正定値(mtype=2)は上三角だけを読む
        self.kf = sp.triu(kf, format="csr")
        self.kf.sort_indices()
        t1 = time.perf_counter()
        self.solver = _pardiso()
        self.solver.factorize(self.kf)
        t2 = time.perf_counter()
        STATS["assemble"] += t1 - t0
        STATS["factor"] += t2 - t1
        STATS["n"] += 1

    def solve(self, rhs: np.ndarray) -> np.ndarray:
        t0 = time.perf_counter()
        rhs = np.atleast_2d(rhs)
        out = np.zeros((rhs.shape[0], self.model.ndof))
        ff = np.ascontiguousarray(rhs[:, self.model.free].T)
        x = self.solver.solve(self.kf, ff)
        out[:, self.model.free] = np.asarray(x).reshape(len(self.model.free), -1).T
        STATS["solve"] += time.perf_counter() - t0
        return out

    def free(self):
        self.solver.free_memory(everything=False)


def solve_material(material, grid, fixed, load, *, youngs_modulus_mpa):
    """acceptance.solve_material の線形解法だけを PARDISO にしたもの。戻り値 (model, u, scale, Factored)。"""
    floating = anchor.floating_dofs(material)
    model = fem.Model(*material.shape, fixed_dofs=fixed, load=load, extra_fixed_dofs=floating, active_mask=material)
    fac = Factored(model, material)
    u = fac.solve(model.f[None, :])[0]
    scale = stress.UnitScale(grid.spacing, 1.0, youngs_modulus_mpa, solved_load=1.0)
    return model, u, scale, fac


def assemble_chunked(model, chunk: int = 50_000):
    """材料要素の剛性を要素の塊ごとに CSR へ足す(fem.Model.assemble は全要素の COO を一度に作り、
    37 万要素で 5 GB を超える)。戻り値は自由度へ縮めた K_ff。"""
    act = model.active if model.active is not None else np.arange(model.edof.shape[0])
    ke = (model.ke * model.E).ravel()
    K = None
    for s0 in range(0, len(act), chunk):
        ed = np.asarray(model.edof[act[s0:s0 + chunk]], np.int32)
        rows = np.repeat(ed, 24, axis=1).ravel()
        cols = np.tile(ed, (1, 24)).ravel()
        data = np.tile(ke, len(ed))
        kc = sp.csr_matrix((data, (rows, cols)), shape=(model.ndof, model.ndof))
        del rows, cols, data
        K = kc if K is None else K + kc
    return K[model.free][:, model.free].tocsr()


def solve_amg(model, material, rtol=1e-9):
    """メモリの軽い解法。剛体モードを近零空間にした平滑化集約 AMG + CG。戻り値 (u, 後退代入の代わりに使える _AMGFactor)。"""
    import pyamg
    t0 = time.perf_counter()
    kf = assemble_chunked(model)
    ii, jj, kk = _node_ijk(model, material.shape)
    B = np.zeros((model.ndof, 6))
    B[0::3, 0] = 1; B[1::3, 1] = 1; B[2::3, 2] = 1
    B[0::3, 3] = -jj; B[1::3, 3] = ii
    B[1::3, 4] = -kk; B[2::3, 4] = jj
    B[2::3, 5] = -ii; B[0::3, 5] = kk
    B = B[model.free]
    ml = pyamg.smoothed_aggregation_solver(kf, B=B, max_coarse=2000)
    del B
    t1 = time.perf_counter()
    fac = _AMGFactor(model, kf, ml, rtol)
    u = fac.solve(model.f[None, :])[0]
    STATS["assemble"] += t1 - t0
    STATS["solve"] += time.perf_counter() - t1
    return u, fac


class _AMGFactor:
    """Factored.solve と同じ呼び方で、右辺ごとに AMG 前処理つき CG を回す(随伴・傾き荷重用)。"""

    def __init__(self, model, kf, ml, rtol):
        self.model, self.kf, self.ml, self.rtol = model, kf, ml, rtol

    def solve(self, rhs):
        rhs = np.atleast_2d(rhs)
        out = np.zeros((rhs.shape[0], self.model.ndof))
        for i, r in enumerate(rhs):
            ff = r[self.model.free]
            if not np.any(ff):
                continue
            res = []
            x = self.ml.solve(ff, tol=self.rtol, accel="cg", maxiter=400, residuals=res)
            rel = float(np.linalg.norm(self.kf @ x - ff) / np.linalg.norm(ff))
            if not rel < 1e-6:
                raise RuntimeError(f"AMG が収束しない: 相対残差 {rel:.2e}")
            out[i, self.model.free] = x
            STATS["amg_iters"] = len(res)
        return out

    def free(self):
        self.ml = self.kf = None


def solve_material_amg(material, grid, fixed, load, *, youngs_modulus_mpa):
    floating = anchor.floating_dofs(material)
    model = fem.Model(*material.shape, fixed_dofs=fixed, load=load, extra_fixed_dofs=floating, active_mask=material)
    u, fac = solve_amg(model, material)
    scale = stress.UnitScale(grid.spacing, 1.0, youngs_modulus_mpa, solved_load=1.0)
    return model, u, scale, fac


def _node_ijk(model, shape):
    # fem._build_edof の節点番号は (nelx+1, nely+1, nelz+1) の C 順
    n1 = tuple(int(n) + 1 for n in shape)
    return [a.astype(float) for a in np.unravel_index(np.arange(model.ndof // 3), n1)]

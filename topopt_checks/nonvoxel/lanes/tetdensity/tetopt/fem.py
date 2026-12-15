"""一次四面体(P1)の線形弾性 FEM と、密度フィルタ用のヘルムホルツ方程式。"""
from __future__ import annotations

import numpy as np
import pypardiso
import scipy.sparse as sp
from scipy.sparse.linalg import cg


def gradients(nodes, tets):
    X = nodes[tets]
    M = np.ones((len(tets), 4, 4))
    M[:, :, 1:] = X
    Minv = np.linalg.inv(M)
    G = Minv[:, 1:, :].transpose(0, 2, 1)   # (e, 節点, xyz)
    vol = np.abs(np.linalg.det(M)) / 6.0
    return G, vol


def elasticity_D(E, nu):
    lam = E * nu / ((1 + nu) * (1 - 2 * nu))
    mu = E / (2 * (1 + nu))
    D = np.zeros((6, 6))
    D[:3, :3] = lam
    D[np.arange(3), np.arange(3)] += 2 * mu
    D[np.arange(3, 6), np.arange(3, 6)] = mu
    return D


def strain_B(G):
    e = len(G)
    B = np.zeros((e, 6, 12))
    for i in range(4):
        gx, gy, gz = G[:, i, 0], G[:, i, 1], G[:, i, 2]
        B[:, 0, 3 * i], B[:, 1, 3 * i + 1], B[:, 2, 3 * i + 2] = gx, gy, gz
        B[:, 3, 3 * i], B[:, 3, 3 * i + 1] = gy, gx
        B[:, 4, 3 * i + 1], B[:, 4, 3 * i + 2] = gz, gy
        B[:, 5, 3 * i], B[:, 5, 3 * i + 2] = gz, gx
    return B


class Elastic:
    """K(ρ) = Σ E(ρ_e) K_e の組み立てと解。固定自由度を除いた上三角 CSR を pardiso(対称正定値)で解く。"""

    def __init__(self, nodes, tets, E, nu, fixed_nodes, share=None):
        """share: 同じメッシュの別の Elastic(要素剛性を共有し、固定だけ変える)。"""
        self.nodes, self.tets = nodes, tets
        if share is None:
            G, self.vol = gradients(nodes, tets)
            self.B = strain_B(G)
            self.D = elasticity_D(E, nu)
            self.Ke = np.einsum('e,eki,kl,elj->eij', self.vol, self.B, self.D, self.B, optimize=True)
            self.edof = (3 * tets[:, :, None] + np.arange(3)).reshape(-1, 12)
        else:
            self.vol, self.B, self.D, self.Ke, self.edof = share.vol, share.B, share.D, share.Ke, share.edof
        ndof = 3 * len(nodes)
        fixed = np.zeros(ndof, bool)
        fixed[(3 * np.flatnonzero(fixed_nodes)[:, None] + np.arange(3)).ravel()] = True
        self.free = np.flatnonzero(~fixed)
        rid = -np.ones(ndof, np.int64)
        rid[self.free] = np.arange(len(self.free))
        r = rid[self.edof][:, :, None].repeat(12, 2)
        c = rid[self.edof][:, None, :].repeat(12, 1)
        ok = (r >= 0) & (c >= 0) & (r <= c)
        self.sel_elem = np.nonzero(ok)[0].astype(np.int32)
        self.sel_ke = self.Ke[ok]
        nf = len(self.free)
        key = r[ok].astype(np.int64) * nf + c[ok]
        uk, inv = np.unique(key, return_inverse=True)
        self.map = inv.astype(np.int32)
        rows, cols = uk // nf, uk % nf
        self.indptr = np.concatenate([[0], np.cumsum(np.bincount(rows, minlength=nf))])
        self.indices = cols.astype(np.int32)
        self.nf = nf
        del r, c, ok, key

    def matrix(self, Ee):
        data = np.bincount(self.map, weights=self.sel_ke * Ee[self.sel_elem], minlength=len(self.indices))
        return sp.csr_matrix((data, self.indices, self.indptr), shape=(self.nf, self.nf))

    def solve(self, Ee, F):
        """F: (ndof,) か (ndof,k)。戻り値は同じ形の変位。"""
        A = self.matrix(Ee)
        ps = pypardiso.PyPardisoSolver(mtype=2)
        Ff = F[self.free]
        uf = ps.solve(A, np.ascontiguousarray(Ff))
        ps.free_memory(everything=True)
        U = np.zeros_like(F, dtype=float)
        U[self.free] = uf.reshape(Ff.shape)
        return U

    def energy(self, U):
        """要素ごとの u_e^T K_e u_e (単位剛性)。U が (ndof,k) なら (e,k)。"""
        ue = U[self.edof]
        return np.einsum('ei...,eij,ej...->e...', ue, self.Ke, ue, optimize=True)

    def von_mises(self, U):
        ue = U[self.edof]
        s = np.einsum('kl,elj,ej->ek', self.D, self.B, ue, optimize=True)
        return np.sqrt(0.5 * ((s[:, 0] - s[:, 1]) ** 2 + (s[:, 1] - s[:, 2]) ** 2 + (s[:, 2] - s[:, 0]) ** 2)
                       + 3 * (s[:, 3] ** 2 + s[:, 4] ** 2 + s[:, 5] ** 2))


class Helmholtz:
    """PDE フィルタ (r² ∇² ρ̃ + ρ̃ = ρ)。要素値 → 節点の解 → 要素平均。"""

    def __init__(self, nodes, tets, radius):
        G, vol = gradients(nodes, tets)
        r2 = (radius / (2 * np.sqrt(3))) ** 2
        Kl = np.einsum('e,eid,ejd->eij', vol, G, G)
        Ml = np.einsum('e,ij->eij', vol, (np.ones((4, 4)) + np.eye(4)) / 20.0)
        n = len(nodes)
        rows = np.repeat(tets, 4, axis=1).ravel()
        cols = np.tile(tets, (1, 4)).ravel()
        self.A = sp.csr_matrix(((r2 * Kl + Ml).ravel(), (rows, cols)), shape=(n, n))
        self.T = sp.csr_matrix((np.repeat(vol / 4, 4), (tets.ravel(), np.repeat(np.arange(len(tets)), 4))),
                               shape=(n, len(tets)))
        self.P = sp.csr_matrix((np.full(4 * len(tets), 0.25), (np.repeat(np.arange(len(tets)), 4), tets.ravel())),
                               shape=(len(tets), n))
        self.Minv = 1.0 / self.A.diagonal()
        self._x0 = None

    def _solve(self, b):
        x, info = cg(self.A, b, rtol=1e-8, maxiter=500, M=sp.diags(self.Minv))
        return x

    def nodal(self, x):
        return self._solve(self.T @ x)

    def forward(self, x):
        return self.P @ self.nodal(x)

    def backward(self, g):
        return self.T.T @ self._solve(self.P.T @ g)

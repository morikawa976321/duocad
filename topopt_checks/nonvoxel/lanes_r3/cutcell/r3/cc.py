"""切断セル(finite cell)の線形弾性解析。背景は等間隔の六面体格子(Q1 = H8、Q2 = H27)。

要素の剛性は K_e = α K_full + (1-α) ∫χ B^T D B dV。B^T D B は各軸で高々 2p 次の多項式なので、
∫χ ξ^a η^b ζ^c dV の(2p+1)^3 個のモーメントを求めれば、定数の係数行列 Q_abc との和で K_e が出る。
モーメントは要素を n^3 に割った小さな箱の被覆率(0〜1)から取る(`Geometry.coverage`)。
拘束は面上の標本点のペナルティ、荷重は面上の標本点の整合荷重。応力は任意の点で、その点を含む要素の補間から出す。
"""
from __future__ import annotations

import ctypes
import itertools
import time

import numpy as np
import scipy.sparse as sp

_SOLVER = None


def peak_mb() -> int:
    class PMC(ctypes.Structure):
        _fields_ = [("cb", ctypes.c_ulong), ("PageFaultCount", ctypes.c_ulong), ("PeakWorkingSetSize", ctypes.c_size_t),
                    ("WorkingSetSize", ctypes.c_size_t), ("a", ctypes.c_size_t), ("b", ctypes.c_size_t),
                    ("c", ctypes.c_size_t), ("d", ctypes.c_size_t), ("PagefileUsage", ctypes.c_size_t),
                    ("PeakPagefileUsage", ctypes.c_size_t)]
    pmc = PMC()
    pmc.cb = ctypes.sizeof(PMC)
    k32, psapi = ctypes.windll.kernel32, ctypes.windll.psapi
    k32.GetCurrentProcess.restype = ctypes.c_void_p
    psapi.GetProcessMemoryInfo.argtypes = [ctypes.c_void_p, ctypes.POINTER(PMC), ctypes.c_ulong]
    psapi.GetProcessMemoryInfo(k32.GetCurrentProcess(), ctypes.byref(pmc), pmc.cb)
    return int(pmc.PeakWorkingSetSize / 2 ** 20)


# ---------------------------------------------------------------- 形状関数

def shape1d(xi, p):
    """1次元の形状関数とその参照座標の微分。戻り (N, dN)、形 (..., p+1)。節点は -1(, 0), 1。"""
    xi = np.asarray(xi, float)
    if p == 1:
        N = np.stack([(1 - xi) / 2, (1 + xi) / 2], -1)
        dN = np.stack([np.full_like(xi, -0.5), np.full_like(xi, 0.5)], -1)
    elif p == 2:
        N = np.stack([xi * (xi - 1) / 2, 1 - xi ** 2, xi * (xi + 1) / 2], -1)
        dN = np.stack([xi - 0.5, -2 * xi, xi + 0.5], -1)
    else:
        raise ValueError(p)
    return N, dN


def shape3d(xi, p):
    """xi (m,3) → N (m, nloc)、dN (m, nloc, 3)(参照座標の微分)。局所節点の順は (a,b,c) の C 順。"""
    xi = np.asarray(xi, float)
    (Nx, dNx), (Ny, dNy), (Nz, dNz) = (shape1d(xi[:, k], p) for k in range(3))
    m = len(xi)
    N = np.einsum("ma,mb,mc->mabc", Nx, Ny, Nz).reshape(m, -1)
    dN = np.stack([np.einsum("ma,mb,mc->mabc", dNx, Ny, Nz), np.einsum("ma,mb,mc->mabc", Nx, dNy, Nz),
                   np.einsum("ma,mb,mc->mabc", Nx, Ny, dNz)], -1).reshape(m, -1, 3)
    return N, dN


def elasticity(E, nu):
    lam = E * nu / ((1 + nu) * (1 - 2 * nu))
    mu = E / (2 * (1 + nu))
    D = np.zeros((6, 6))
    D[:3, :3] = lam
    D[range(3), range(3)] += 2 * mu
    D[3, 3] = D[4, 4] = D[5, 5] = mu
    return D


def strain_matrix(dNdx):
    """dNdx (..., nloc, 3) → B (..., 6, 3 nloc)(工学せん断ひずみ、順は xx yy zz xy yz zx)。"""
    sh = dNdx.shape[:-2]
    nloc = dNdx.shape[-2]
    B = np.zeros(sh + (6, nloc, 3))
    gx, gy, gz = dNdx[..., 0], dNdx[..., 1], dNdx[..., 2]
    B[..., 0, :, 0] = gx
    B[..., 1, :, 1] = gy
    B[..., 2, :, 2] = gz
    B[..., 3, :, 0] = gy
    B[..., 3, :, 1] = gx
    B[..., 4, :, 1] = gz
    B[..., 4, :, 2] = gy
    B[..., 5, :, 0] = gz
    B[..., 5, :, 2] = gx
    return B.reshape(sh + (6, 3 * nloc))


def von_mises(s):
    sxx, syy, szz, sxy, syz, szx = (s[..., i] for i in range(6))
    return np.sqrt(np.maximum(0.5 * ((sxx - syy) ** 2 + (syy - szz) ** 2 + (szz - sxx) ** 2)
                              + 3 * (sxy ** 2 + syz ** 2 + szx ** 2), 0.0))


class ElementTables:
    """p 次の要素の定数表: 剛性の多項式係数 Q (m^3, ndof^2) と、満杯要素のモーメント。E=1、h=2 の要素に対する値。"""

    def __init__(self, p, nu):
        self.p, self.nu = p, nu
        self.m = 2 * p + 1
        self.nloc = (p + 1) ** 3
        self.ndof = 3 * self.nloc
        D = elasticity(1.0, nu)
        xs = np.linspace(-1.0, 1.0, self.m)
        pts = np.array(list(itertools.product(xs, xs, xs)))
        _, dN = shape3d(pts, p)
        B = strain_matrix(dN)                                   # h=2 なので参照座標の微分がそのまま物理の微分
        P = np.einsum("pri,rs,psj->pij", B, D, B)               # (m^3, ndof, ndof)
        V = np.vander(xs, self.m, increasing=True)              # V[i,a] = xs[i]^a
        Vi = np.linalg.inv(V)
        P = P.reshape(self.m, self.m, self.m, self.ndof, self.ndof)
        Q = np.einsum("ai,bj,ck,ijkxy->abcxy", Vi, Vi, Vi, P)
        self.Q = Q.reshape(self.m ** 3, self.ndof * self.ndof)
        w1 = np.array([2.0 / (a + 1) if a % 2 == 0 else 0.0 for a in range(self.m)])
        self.m_full = np.einsum("a,b,c->abc", w1, w1, w1).reshape(-1)
        self.k_full = (self.m_full @ self.Q).reshape(self.ndof, self.ndof)   # E=1、h=2 の満杯要素


def moments_from_coverage(cov, n, m):
    """cov (nx*n, ny*n, nz*n) の被覆率から、要素ごとの ∫χ ξ^a η^b ζ^c dξdηdζ(参照要素 [-1,1]^3)を (nx,ny,nz, m,m,m) で返す。"""
    nxn, nyn, nzn = cov.shape
    nx, ny, nz = nxn // n, nyn // n, nzn // n
    xi = -1.0 + (2 * np.arange(n) + 1.0) / n
    V = np.vander(xi, m, increasing=True)                       # (n, m)
    c = cov.reshape(nx, n, ny, n, nz, n)
    t = np.einsum("ipjqkr,pa->iajqkr", c, V, optimize=True)
    t = np.einsum("iajqkr,qb->iabjkr", t, V, optimize=True)
    t = np.einsum("iabjkr,rc->ijkabc", t, V, optimize=True)
    return t * (2.0 / n) ** 3


# ---------------------------------------------------------------- 形状(被覆率の提供)

class Geometry:
    """要素格子(origin、h、nel)の被覆率を層ごとに返す。coverage(kz) は (nx*n, ny*n, n) の float32 (0..1)。"""

    n = 8

    def coverage(self, kz):  # pragma: no cover
        raise NotImplementedError


class SDFGeometry(Geometry):
    """符号付き距離 phi(x,y,z)(内側が正)から被覆率を作る。境界の小さな箱の被覆率は距離の線形近似で
    clip(0.5 + phi / (δ·|n|₁))(n は距離の勾配の向き)。2次精度で階段の誤差を避ける。"""

    def __init__(self, phi, origin, h, nel, n=16):
        self.phi, self.origin, self.h, self.nel, self.n = phi, np.asarray(origin, float), float(h), tuple(nel), n

    def coverage(self, kz):
        n, h = self.n, self.h
        d = h / n
        nx, ny, _ = self.nel
        out = np.empty((nx * n, ny * n, n), np.float32)
        y = (self.origin[1] + (np.arange(-1, ny * n + 1) + 0.5) * d).astype(np.float32)[None, :, None]
        z = (self.origin[2] + kz * h + (np.arange(-1, n + 1) + 0.5) * d).astype(np.float32)[None, None, :]
        BX = 16
        for a in range(0, nx, BX):
            b = min(nx, a + BX)
            x = (self.origin[0] + (np.arange(a * n - 1, b * n + 1) + 0.5) * d).astype(np.float32)[:, None, None]
            phi = np.asarray(self.phi(x, y, z), np.float32)
            phi = np.broadcast_to(phi, (len(x), y.shape[1], z.shape[2]))
            gx = (phi[2:, 1:-1, 1:-1] - phi[:-2, 1:-1, 1:-1]) / (2 * d)
            gy = (phi[1:-1, 2:, 1:-1] - phi[1:-1, :-2, 1:-1]) / (2 * d)
            gz = (phi[1:-1, 1:-1, 2:] - phi[1:-1, 1:-1, :-2]) / (2 * d)
            norm = np.sqrt(gx ** 2 + gy ** 2 + gz ** 2)
            l1 = (np.abs(gx) + np.abs(gy) + np.abs(gz)) / np.where(norm > 1e-9, norm, 1.0)
            c = phi[1:-1, 1:-1, 1:-1]
            out[a * n:b * n] = np.clip(0.5 + c / (d * np.maximum(l1, 1e-6)), 0.0, 1.0)
        return out


def _interp_matrix(coords, f_origin, fs, N):
    t = (np.asarray(coords, float) - f_origin) / fs - 0.5
    i0 = np.clip(np.floor(t).astype(np.int64), 0, N - 2)
    w = np.clip(t - i0, 0.0, 1.0)
    rows = np.repeat(np.arange(len(t)), 2)
    cols = np.stack([i0, i0 + 1], 1).ravel()
    vals = np.stack([1 - w, w], 1).ravel()
    return sp.csr_matrix((vals, (rows, cols)), shape=(len(t), N))


class GridFieldGeometry(SDFGeometry):
    """格子上の場 F(セル中心の値。内側が負、単位 mm)を三重線形補間して被覆率にする(レベルセットの反復で使う)。
    格子の外は端の値のまま。"""

    def __init__(self, field, f_origin, f_spacing, origin, h, nel, n=8):
        self.F = np.asarray(field, np.float32)
        self.f_origin, self.fs = np.asarray(f_origin, float), float(f_spacing)
        super().__init__(self._phi, origin, h, nel, n)

    def _phi(self, x, y, z):
        xs, ys, zs = (np.asarray(a, float).ravel() for a in (x, y, z))
        Nx, Ny, Nz = self.F.shape
        Wz = _interp_matrix(zs, self.f_origin[2], self.fs, Nz)
        zc = np.unique(Wz.indices)
        F = self.F[:, :, zc.min():zc.max() + 1]
        Wz = Wz[:, zc.min():zc.max() + 1]
        A = np.tensordot(F, Wz.toarray().astype(np.float32), axes=([2], [1]))              # (Nx, Ny, nz)
        Wy = _interp_matrix(ys, self.f_origin[1], self.fs, Ny)
        A = np.einsum("yj,xjz->xyz", Wy.toarray().astype(np.float32), A, optimize=True) if Ny * len(ys) < 4e6 else \
            np.stack([Wy @ A[i] for i in range(Nx)])
        Wx = _interp_matrix(xs, self.f_origin[0], self.fs, Nx)
        out = np.tensordot(Wx.toarray().astype(np.float32), A, axes=([1], [0]))            # (nx, ny, nz)
        return -out


class MeshGeometry(Geometry):
    """閉じた三角形メッシュ(外向き)。z 方向の光線で各列の材料の区間を厳密に求め、小さな箱の被覆率は z を厳密に、
    xy は列の中心(間隔 δ = h/n)で標本する。"""

    def __init__(self, v, f, origin, h, nel, n=16):
        self.origin, self.h, self.nel, self.n = np.asarray(origin, float), float(h), tuple(nel), n
        v = np.asarray(v, float)
        f = np.asarray(f, np.int64)
        tri = v[f]
        vol = np.einsum("ij,ij->i", tri[:, 0], np.cross(tri[:, 1], tri[:, 2])).sum()
        if vol < 0:
            tri = tri[:, ::-1]
        d = self.h / n
        nxn, nyn = self.nel[0] * n, self.nel[1] * n
        self.nyn = nyn
        jx, jy = 0.0123, 0.0271                                       # 列を頂点の座標からずらして、辺上の命中を避ける
        o = self.origin
        a, b, c = tri[:, 0], tri[:, 1], tri[:, 2]
        nrm = np.cross(b - a, c - a)
        ok = np.abs(nrm[:, 2]) > 1e-12 * np.maximum(np.linalg.norm(nrm, axis=1), 1e-30)
        tri, nrm = tri[ok], nrm[ok]
        lo = np.floor((tri.min(axis=1)[:, :2] - o[:2]) / d - 0.5 - np.array([jx, jy])).astype(np.int64) + 1
        hi = np.floor((tri.max(axis=1)[:, :2] - o[:2]) / d - 0.5 - np.array([jx, jy])).astype(np.int64)
        lo = np.maximum(lo, 0)
        hi = np.minimum(hi, [nxn - 1, nyn - 1])
        cnt = np.maximum(hi - lo + 1, 0)
        total = cnt[:, 0] * cnt[:, 1]
        cols, zs, sg = [], [], []
        order = np.flatnonzero(total > 0)
        csum = np.cumsum(total[order])
        start = 0
        LIMIT = 2_000_000
        while start < len(order):
            stop = int(np.searchsorted(csum, (csum[start - 1] if start else 0) + LIMIT, side="right"))
            stop = max(stop, start + 1)
            idx = order[start:stop]
            start = stop
            t = total[idx]
            rep = np.repeat(idx, t)
            off = np.arange(t.sum()) - np.repeat(np.cumsum(t) - t, t)
            ny_t = cnt[rep, 1]
            i = lo[rep, 0] + off // ny_t
            j = lo[rep, 1] + off % ny_t
            px = o[0] + (i + 0.5 + jx) * d
            py = o[1] + (j + 0.5 + jy) * d
            T = tri[rep]
            e0 = (T[:, 1, 0] - T[:, 0, 0]) * (py - T[:, 0, 1]) - (T[:, 1, 1] - T[:, 0, 1]) * (px - T[:, 0, 0])
            e1 = (T[:, 2, 0] - T[:, 1, 0]) * (py - T[:, 1, 1]) - (T[:, 2, 1] - T[:, 1, 1]) * (px - T[:, 1, 0])
            e2 = (T[:, 0, 0] - T[:, 2, 0]) * (py - T[:, 2, 1]) - (T[:, 0, 1] - T[:, 2, 1]) * (px - T[:, 2, 0])
            hit = ((e0 >= 0) & (e1 >= 0) & (e2 >= 0)) | ((e0 <= 0) & (e1 <= 0) & (e2 <= 0))
            r, N = rep[hit], nrm[rep[hit]]
            T = T[hit]
            z = T[:, 0, 2] - (N[:, 0] * (px[hit] - T[:, 0, 0]) + N[:, 1] * (py[hit] - T[:, 0, 1])) / N[:, 2]
            cols.append((i[hit] * nyn + j[hit]).astype(np.int64))
            zs.append(z)
            sg.append(np.where(N[:, 2] < 0, 1, -1).astype(np.int8))        # 外向き法線が下向き = 材料に入る
            del rep, off, ny_t, i, j, px, py, T, e0, e1, e2, hit
        col = np.concatenate(cols)
        z = np.concatenate(zs)
        sgn = np.concatenate(sg).astype(np.int64)
        order = np.lexsort((z, col))
        col, z, sgn = col[order], z[order], sgn[order]
        cum = np.cumsum(sgn)
        first = np.r_[True, col[1:] != col[:-1]]
        start_idx = np.maximum.accumulate(np.where(first, np.arange(len(col)), 0))
        depth = cum - (cum - sgn)[start_idx]
        before = depth - sgn
        starts = (before <= 0) & (depth > 0)
        ends = (before > 0) & (depth <= 0)
        sc, sz = col[starts], z[starts]
        ec, ez = col[ends], z[ends]
        if len(sc) != len(ec):
            raise RuntimeError(f"列の区間が閉じない: 始点 {len(sc)} 終点 {len(ec)}")
        self.ic, self.iza, self.izb = sc, sz, ez
        self.n_intervals = len(sc)

    def coverage(self, kz):
        n, h = self.n, self.h
        d = h / n
        z0 = self.origin[2] + kz * h
        z1 = z0 + h
        sel = (self.izb > z0) & (self.iza < z1)
        nxn, nyn = self.nel[0] * n, self.nyn
        ncol = nxn * nyn
        out = np.zeros((ncol, n), np.float32)
        if not sel.any():
            return out.reshape(nxn, nyn, n)
        uc, c = np.unique(self.ic[sel], return_inverse=True)           # この層に区間を持つ列だけで数える
        m = len(uc)
        ta = (np.maximum(self.iza[sel], z0) - z0) / d
        tb = (np.minimum(self.izb[sel], z1) - z0) / d
        ka = np.minimum(np.floor(ta).astype(np.int64), n - 1)
        kb = np.minimum(np.floor(tb).astype(np.int64), n - 1)
        same = ka == kb
        cov = np.bincount(c[same] * n + ka[same], weights=(tb - ta)[same], minlength=m * n).astype(np.float64)
        dd = ~same
        cov += np.bincount(c[dd] * n + ka[dd], weights=(ka[dd] + 1 - ta[dd]), minlength=m * n)
        cov += np.bincount(c[dd] * n + kb[dd], weights=(tb[dd] - kb[dd]), minlength=m * n)
        dif = np.bincount(c[dd] * (n + 1) + ka[dd] + 1, minlength=m * (n + 1)).astype(np.float64)
        dif -= np.bincount(c[dd] * (n + 1) + kb[dd], minlength=m * (n + 1))
        full = np.cumsum(dif.reshape(m, n + 1), axis=1)[:, :n]
        out[uc] = np.clip(cov.reshape(m, n) + full, 0.0, 1.0)
        return out.reshape(nxn, nyn, n)


# ---------------------------------------------------------------- 解析本体

class Model:
    def __init__(self, geometry, origin, h, nel, p=1, E=2000.0, nu=0.3, alpha=1e-6, gamma=0.0, log=None):
        self.gamma = float(gamma)
        self.geo, self.origin, self.h, self.nel = geometry, np.asarray(origin, float), float(h), tuple(int(k) for k in nel)
        self.p, self.E, self.nu, self.alpha = p, float(E), float(nu), float(alpha)
        self.tab = ElementTables(p, nu)
        self.log = log or (lambda s: None)
        self.timing = {}
        self._moments()

    # --- 被覆率 → モーメント
    def _moments(self):
        t0 = time.perf_counter()
        nx, ny, nz = self.nel
        m, n = self.tab.m, self.geo.n
        frac = np.zeros(self.nel)
        xi = -1.0 + (2 * np.arange(n) + 1.0) / n
        V = np.vander(xi, m, increasing=True)                      # (n, m)
        idx_all, mom_all = [], []
        self.timing["coverage"] = 0.0
        for kz in range(nz):
            t1 = time.perf_counter()
            cov = self.geo.coverage(kz)                             # (nx*n, ny*n, n)
            self.timing["coverage"] += time.perf_counter() - t1
            c = cov.reshape(nx, n, ny, n, n)
            cmax = c.max(axis=(1, 3, 4))
            cmin = c.min(axis=(1, 3, 4))
            full = cmin >= 1.0 - 1e-6
            cut = (cmax > 0) & ~full
            frac[:, :, kz] = np.where(full, 1.0, 0.0)
            ii, jj = np.nonzero(cut)
            if len(ii):
                blocks = c.transpose(0, 2, 1, 3, 4)[ii, jj].astype(np.float64)       # (k, n, n, n)
                t = np.einsum("kpqr,pa->kaqr", blocks, V, optimize=True)
                t = np.einsum("kaqr,qb->kabr", t, V, optimize=True)
                t = np.einsum("kabr,rc->kabc", t, V, optimize=True) * (2.0 / n) ** 3
                mm = t.reshape(len(ii), -1)
                f = mm[:, 0] / 8.0
                frac[ii, jj, kz] = f
                keep = f > 1e-7
                idx_all.append(np.c_[ii[keep], jj[keep], np.full(keep.sum(), kz)])
                mom_all.append(mm[keep])
        self.frac = frac
        self.full = frac >= 1.0 - 1e-6
        self.cut_idx = np.vstack(idx_all).astype(np.int64) if idx_all else np.zeros((0, 3), np.int64)
        self.cut_mom = np.vstack(mom_all) if mom_all else np.zeros((0, m ** 3))
        self.timing["moments"] = time.perf_counter() - t0
        self.log(f"moments {self.timing['moments']:.1f}s (coverage {self.timing['coverage']:.1f}s) "
                 f"full={int(self.full.sum())} cut={len(self.cut_idx)}")

    # --- 自由度
    def _numbering(self):
        p = self.p
        nx, ny, nz = self.nel
        act = np.zeros(self.nel, bool)
        act |= self.full
        if len(self.cut_idx):
            act[tuple(self.cut_idx.T)] = True
        self.active = act
        self.elem_ijk = np.argwhere(act)                                    # 順序: 満杯と切断を区別せず C 順
        nnx, nny, nnz = p * nx + 1, p * ny + 1, p * nz + 1
        self.nn = (nnx, nny, nnz)
        loc = np.array(list(itertools.product(range(p + 1), repeat=3)))      # (nloc, 3)
        g = p * self.elem_ijk[:, None, :] + loc[None, :, :]                  # (nel, nloc, 3)
        gid = (g[..., 0] * nny + g[..., 1]) * nnz + g[..., 2]
        used = np.unique(gid)
        remap = -np.ones(nnx * nny * nnz, np.int64)
        remap[used] = np.arange(len(used))
        self.enode = remap[gid]                                              # (nel, nloc)
        self.node_gid = used
        self.nnode = len(used)
        self.ndof = 3 * self.nnode
        self.eid = -np.ones(self.nel, np.int64)
        self.eid[tuple(self.elem_ijk.T)] = np.arange(len(self.elem_ijk))
        self._remap = remap

    def assemble(self, extra=None):
        """剛性行列(全自由度、CSR)。extra は (行, 列, 値) の追加の三つ組(ペナルティ用)。"""
        t0 = time.perf_counter()
        self._numbering()
        tab = self.tab
        nloc, nd = tab.nloc, tab.ndof
        scale = self.E * (self.h / 2.0)
        kfull = tab.k_full * scale
        isfull = self.full[tuple(self.elem_ijk.T)]
        cut_eid = self.eid[tuple(self.cut_idx.T)] if len(self.cut_idx) else np.zeros(0, np.int64)
        ke_cut = None
        K = None
        rows_pat = np.repeat(np.arange(nd), nd)
        cols_pat = np.tile(np.arange(nd), nd)
        dofs = (3 * self.enode[:, :, None] + np.arange(3)).reshape(len(self.enode), -1)    # (nel, ndof)

        def add(eids, ke):
            nonlocal K
            ed = dofs[eids]
            r = ed[:, rows_pat].ravel()
            c = ed[:, cols_pat].ravel()
            kc = sp.csr_matrix((ke.ravel(), (r, c)), shape=(self.ndof, self.ndof))
            K = kc if K is None else K + kc

        full_ids = np.flatnonzero(isfull)
        CH = 4000 if self.p == 1 else 300
        for s0 in range(0, len(full_ids), CH):
            ids = full_ids[s0:s0 + CH]
            add(ids, np.broadcast_to(kfull.ravel(), (len(ids), nd * nd)))
        a = self.alpha
        for s0 in range(0, len(cut_eid), CH):
            ids = cut_eid[s0:s0 + CH]
            mm = a * tab.m_full[None, :] + (1.0 - a) * self.cut_mom[s0:s0 + CH]
            add(ids, (mm @ tab.Q) * scale)
        if self.gamma > 0:
            K = K + self._ghost_penalty()
        if extra is not None:
            r, c, v = extra
            K = K + sp.csr_matrix((v, (r, c)), shape=(self.ndof, self.ndof))
        K.sum_duplicates()
        self.K = K.tocsr()
        self.timing["assemble"] = time.perf_counter() - t0
        self.log(f"assemble {self.timing['assemble']:.1f}s ndof={self.ndof} nnz={self.K.nnz}")
        return self.K

    def _ghost_penalty(self):
        """切断要素の面(隣も有効な要素)での、k 階の法線微分の跳びのペナルティ γ E h^(2k-1) ∫[∂ⁿᵏu]² dΓ(k = 1..p)。
        体積率の小さい欠片の自由度を、隣の要素の多項式につなぎ止める(Burman の ghost penalty)。"""
        p, h = self.p, self.h
        nloc = self.tab.nloc
        g, wg = np.polynomial.legendre.leggauss(3)
        loc = np.array(list(itertools.product(range(p + 1), repeat=3)))
        eid = self.eid
        cutmask = self.active & (self.frac < 1.0 - 1e-6)
        K = None
        for axis in range(3):
            lo_ijk = []
            e1 = np.argwhere(self.active)
            e2 = e1.copy()
            e2[:, axis] += 1
            ok = e2[:, axis] < self.nel[axis]
            e1, e2 = e1[ok], e2[ok]
            ok = self.active[tuple(e2.T)] & (cutmask[tuple(e1.T)] | cutmask[tuple(e2.T)])
            e1, e2 = e1[ok], e2[ok]
            if not len(e1):
                continue
            uv = np.array(list(itertools.product(g, g)))
            w2 = np.outer(wg, wg).ravel()
            other = [a for a in range(3) if a != axis]
            A = np.zeros((2 * nloc, 2 * nloc))
            for j in range(1, p + 1):
                P1 = np.zeros((len(uv), 3)); P1[:, axis] = 1.0; P1[:, other] = uv
                P2 = P1.copy(); P2[:, axis] = -1.0
                D1 = self._dn(P1, axis, j)
                D2 = self._dn(P2, axis, j)
                D = np.concatenate([D1, -D2], axis=1)                      # (nq, 2 nloc)
                Aj = np.einsum("q,qa,qb->ab", w2, D, D)
                A += self.gamma * (2.0 ** (2 * j - 2)) * h * self.E * Aj
            n1, n2 = self.enode[eid[tuple(e1.T)]], self.enode[eid[tuple(e2.T)]]
            nodes = np.concatenate([n1, n2], axis=1)                          # (m, 2 nloc)
            dofs = (3 * nodes[:, :, None] + np.arange(3)).reshape(len(nodes), -1)
            # 成分ごとの対角ブロック: A ⊗ I3 の並びは (node, comp)
            Ab = np.kron(A, np.eye(3))
            nd = Ab.shape[0]
            rp = np.repeat(np.arange(nd), nd)
            cp = np.tile(np.arange(nd), nd)
            CH = 300 if p == 2 else 3000
            for s0 in range(0, len(dofs), CH):
                d = dofs[s0:s0 + CH]
                r = d[:, rp].ravel()
                c = d[:, cp].ravel()
                v = np.broadcast_to(Ab.ravel(), (len(d), nd * nd)).ravel()
                kc = sp.csr_matrix((v, (r, c)), shape=(self.ndof, self.ndof))
                K = kc if K is None else K + kc
        return K if K is not None else sp.csr_matrix((self.ndof, self.ndof))

    def _dn(self, xi, axis, order):
        """参照座標 xi (m,3) での j 階の axis 方向の微分(参照座標)、形 (m, nloc)。"""
        p = self.p
        out = []
        for a in range(3):
            x = xi[:, a]
            if p == 1:
                N = np.stack([(1 - x) / 2, (1 + x) / 2], -1)
                d1 = np.stack([np.full_like(x, -0.5), np.full_like(x, 0.5)], -1)
                d2 = np.zeros_like(N)
            else:
                N = np.stack([x * (x - 1) / 2, 1 - x ** 2, x * (x + 1) / 2], -1)
                d1 = np.stack([x - 0.5, -2 * x, x + 0.5], -1)
                d2 = np.stack([np.ones_like(x), np.full_like(x, -2.0), np.ones_like(x)], -1)
            out.append((N, d1, d2)[0 if a != axis else order])
        return np.einsum("ma,mb,mc->mabc", *out).reshape(len(xi), -1)

    # --- 位置 → 要素・局所座標
    def locate(self, pts):
        pts = np.asarray(pts, float)
        r = (pts - self.origin) / self.h
        ijk = np.floor(r).astype(np.int64)
        ijk = np.clip(ijk, 0, np.array(self.nel) - 1)
        xi = 2.0 * (r - ijk) - 1.0
        return ijk, xi

    def locate_best(self, pts):
        """要素の境界の上にある点は、材料の多い側の有効な要素に入れる。戻り (eid, xi)。"""
        pts = np.asarray(pts, float)
        r = (pts - self.origin) / self.h
        lo = np.floor(r - 1e-7).astype(np.int64)
        hi = np.floor(r + 1e-7).astype(np.int64)
        best_eid = -np.ones(len(pts), np.int64)
        best_f = -np.ones(len(pts))
        best_ijk = np.zeros((len(pts), 3), np.int64)
        shape = np.array(self.nel)
        for pick in itertools.product((0, 1), repeat=3):
            ijk = np.where(np.array(pick, bool), hi, lo)
            ijk = np.clip(ijk, 0, shape - 1)
            eid = self.eid[tuple(ijk.T)]
            f = np.where(eid >= 0, self.frac[tuple(ijk.T)], -1.0)
            better = f > best_f
            best_f = np.where(better, f, best_f)
            best_eid = np.where(better, eid, best_eid)
            best_ijk = np.where(better[:, None], ijk, best_ijk)
        xi = np.clip(2.0 * (r - best_ijk) - 1.0, -1.0, 1.0)
        return best_eid, xi

    def surface_terms(self, pts, w):
        """標本点の (eid, N, 有効か)。境界上の点は材料の多い側の要素に入れる。"""
        eid, xi = self.locate_best(pts)
        ok = eid >= 0
        N, _ = shape3d(xi, self.p)
        return eid, N, ok

    def penalty(self, pts, w, beta):
        """拘束面の標本点(面積の重み w)へのペナルティ β∫N^T N dΓ の三つ組。"""
        eid, N, ok = self.surface_terms(pts, w)
        eid, N, w = eid[ok], N[ok], np.asarray(w)[ok]
        ue, inv = np.unique(eid, return_inverse=True)
        nloc = self.tab.nloc
        A = np.zeros((len(ue), nloc, nloc))
        np.add.at(A, inv, w[:, None, None] * N[:, :, None] * N[:, None, :])
        rows, cols, vals = [], [], []
        for c in range(3):
            d = 3 * self.enode[ue] + c                                       # (u, nloc)
            rows.append(np.broadcast_to(d[:, :, None], A.shape).ravel())
            cols.append(np.broadcast_to(d[:, None, :], A.shape).ravel())
            vals.append((beta * A).ravel())
        return np.concatenate(rows), np.concatenate(cols), np.concatenate(vals), int(len(eid))

    def load(self, pts, w, traction_total):
        """荷重面の標本点(面積の重み w)へ、合力 traction_total (3,) を面積比で配る整合荷重。"""
        eid, N, ok = self.surface_terms(pts, w)
        w = np.asarray(w)
        wsum = w[ok].sum()
        f = np.zeros(self.ndof)
        for c in range(3):
            np.add.at(f, 3 * self.enode[eid[ok]] + c, N[ok] * (w[ok, None] / wsum) * traction_total[c])
        return f, float(w[~ok].sum() / w.sum())

    # --- 求解
    def solve(self, f, refine=2):
        t0 = time.perf_counter()
        global _SOLVER
        import pypardiso
        if _SOLVER is None:
            _SOLVER = pypardiso.PyPardisoSolver(mtype=2)
        K = self.K
        dg = K.diagonal()
        s = 1.0 / np.sqrt(np.maximum(dg, 1e-300))
        Ks = sp.diags(s) @ K @ sp.diags(s)
        Ku = sp.triu(Ks, format="csr")
        Ku.sort_indices()
        _SOLVER.factorize(Ku)
        t1 = time.perf_counter()
        fs = s * f
        x = np.asarray(_SOLVER.solve(Ku, fs)).ravel()
        for _ in range(refine):
            r = fs - Ks @ x
            x = x + np.asarray(_SOLVER.solve(Ku, r)).ravel()
        res = np.linalg.norm(fs - Ks @ x) / max(np.linalg.norm(fs), 1e-300)
        _SOLVER.free_memory(everything=False)
        self.u = s * x
        self.residual = float(res)
        self.timing["factor"] = t1 - t0
        self.timing["solve"] = time.perf_counter() - t1
        self.log(f"solve factor {self.timing['factor']:.1f}s residual {res:.2e}")
        return self.u

    # --- 応力
    def stress_at(self, pts, u=None):
        """点 pts での応力(6 成分、材料の E・ν)と、点を含む要素が有効かの bool。"""
        u = self.u if u is None else u
        pts = np.asarray(pts, float)
        eid, xi = self.locate_best(pts)
        ok = eid >= 0
        out = np.full((len(pts), 6), np.nan)
        D = elasticity(self.E, self.nu)
        idx = np.flatnonzero(ok)
        CH = 20000
        for s0 in range(0, len(idx), CH):
            sl = idx[s0:s0 + CH]
            _, dN = shape3d(xi[sl], self.p)
            dN = dN * (2.0 / self.h)
            ue = u[(3 * self.enode[eid[sl]][:, :, None] + np.arange(3))]       # (m, nloc, 3)
            grad = np.einsum("mnj,mni->mij", dN, ue)                              # ∂u_i/∂x_j
            eps = np.stack([grad[:, 0, 0], grad[:, 1, 1], grad[:, 2, 2], grad[:, 0, 1] + grad[:, 1, 0],
                            grad[:, 1, 2] + grad[:, 2, 1], grad[:, 2, 0] + grad[:, 0, 2]], 1)
            out[sl] = eps @ D.T
        return out, ok

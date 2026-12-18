"""密度法 + 射影 + 局所応力の拡張ラグランジュ法(alstress)の土台: 設計領域・境界条件・速い FEM・応力と随伴。

設計格子 = 探索格子(2 mm)の 1/factor。levelset の core.load_case(細格子)と同じ設計空間・保持・置けない所・境界条件を使う。
応力の評価域(region)は採点(core.strength)と同じ: 材料 & 条件面の境界層でない & 保持でない。
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

import numpy as np
import scipy.sparse as sp

sys.path.insert(0, str(Path(__file__).resolve().parent))
import core  # noqa: E402
import fastfem  # noqa: E402
from duocad.topopt import acceptance, anchor, fem, final_check, stress, voxelize  # noqa: E402

E_MIN = 1e-6
PENAL = 3.0


class Design:
    def __init__(self, name: str, factor: int, filter_r_mm: float = 2.0, restrict=None, case=None,
                 dual=None):
        """restrict: 題材全体の細格子(case.fine.shape)の bool。真の所だけを設計領域にする(保持は常に入る)。"""
        c = core.load_case(name, factor) if case is None else case
        self.name, self.factor, self.case = name, factor, c
        F = factor
        grid = c.grid
        dom_full = c.domain if restrict is None else ((c.domain & restrict) | c.keep)
        idx = np.argwhere(dom_full)
        clo = np.clip(idx.min(0) // F - 1, 0, grid.shape)
        chi = np.clip(idx.max(0) // F + 2, 0, grid.shape)
        self.clo, self.chi = clo, chi
        lo, hi = clo * F, chi * F
        self.sl = tuple(slice(int(a), int(b)) for a, b in zip(lo, hi))
        self.dom = dom_full[self.sl]
        self.keep = c.keep[self.sl] & self.dom
        self.shape = self.dom.shape
        h = float(grid.spacing)
        self.h = h / F
        fine = voxelize.Grid(origin=tuple(float(o) + h * int(i) for o, i in zip(grid.origin, clo)),
                             spacing=h / F, shape=self.shape)
        cond = c.prob.prepared.conditions
        table = anchor.build_anchors(c.prob.prepared.space.soup, fine, allowed_nodes=acceptance.active_nodes(self.dom))
        report, fixed, load = acceptance.condition_check(self.dom, table, cond.fixed_faces, cond.load_faces, cond.forces)
        if report["status"] != "pass":
            raise RuntimeError(f"条件面が設計領域で成り立たない: {report}")
        floating = anchor.floating_dofs(self.dom)
        self.model = fem.Model(*self.shape, fixed_dofs=fixed, load=load, extra_fixed_dofs=floating, active_mask=self.dom)
        nodes = [anchor.face_node_ids(cond.table, f) for f in tuple(cond.fixed_faces) + tuple(cond.load_faces)]
        layer_c = stress.boundary_layer_cells(grid.shape, np.concatenate(nodes))
        layer = final_check._refine_cells(layer_c, clo, chi, F)
        keep_ref = final_check._refine_cells(c.keep_c, clo, chi, F)
        self.region = self.dom & ~layer & ~keep_ref
        self.allowable = float(cond.allowable_mpa)
        self.sf_stress = 1.0 / self.h ** 2     # 無次元応力(E=1・要素 1・荷重 N)→ MPa
        self.min_width = float(c.min_width)
        # 設計領域の要素の並び(model.active = 全格子の flat 添字、昇順)
        self.act = self.model.active
        self.n = len(self.act)
        flat_dom = np.full(self.dom.size, -1, np.int64)
        flat_dom[self.act] = np.arange(self.n)
        self.dom_id = flat_dom.reshape(self.shape)
        self.keep_e = self.keep.ravel()[self.act]
        self.region_e = self.region.ravel()[self.act]
        self.var = ~self.keep_e                      # 設計変数の要素
        self.var_idx = np.flatnonzero(self.var)
        self.nv = len(self.var_idx)
        self.cons_idx = np.flatnonzero(self.region_e)
        self.nc = len(self.cons_idx)
        self.R = filter_r_mm / self.h                # フィルタ半径(セル)
        if dual is None:
            self._build_filter()
            self.dens = ConeDensity(self)
        else:
            self.dens = DualDensity(self, **dual)
        self.fem = FastFEM(self)

    # ---- フィルタ(円錐。設計領域の外は 0 として効く。正規化は無限に広い格子での重みの和) ----
    def _build_filter(self):
        R = self.R
        rr = int(np.ceil(R)) - 1 if R > 1 else 0   # 重みが正の最大の整数オフセット
        rr = max(rr, 0)
        offs = []
        S = 0.0
        for di in range(-rr - 1, rr + 2):
            for dj in range(-rr - 1, rr + 2):
                for dk in range(-rr - 1, rr + 2):
                    d = np.sqrt(di * di + dj * dj + dk * dk)
                    w = R - d
                    if w > 1e-12:
                        offs.append((di, dj, dk, w)); S += w
        shp = self.shape
        rows, cols, vals = [], [], []
        ids = self.dom_id
        for di, dj, dk, w in offs:
            src = [slice(max(0, -d), s - max(0, d)) for d, s in zip((di, dj, dk), shp)]
            dst = [slice(max(0, d), s - max(0, -d)) for d, s in zip((di, dj, dk), shp)]
            a, b = ids[tuple(src)], ids[tuple(dst)]          # 行 = a の要素、列 = b の要素
            ok = (a >= 0) & (b >= 0)
            rows.append(a[ok]); cols.append(b[ok]); vals.append(np.full(int(ok.sum()), w / S))
        self.W = sp.csr_matrix((np.concatenate(vals), (np.concatenate(rows), np.concatenate(cols))), shape=(self.n, self.n))
        self.Wv = self.W[:, self.var_idx].tocsr()           # 設計変数への写像
        self.wk = np.asarray(self.W[:, np.flatnonzero(self.keep_e)].sum(axis=1)).ravel()  # 保持(=1)の寄与

    def filtered(self, xv):
        return self.Wv @ xv + self.wk

    def to_box(self, e_values, fill=0.0):
        """要素ごとの値(n,) を切り出した箱 (shape) へ。"""
        out = np.full(self.dom.size, fill, float)
        out[self.act] = e_values
        return out.reshape(self.shape)

    def from_full(self, full):
        """題材全体の細格子の値から、設計領域の要素ごとの値(n,)を取り出す。"""
        return np.asarray(full)[self.sl].ravel()[self.act]

    def to_full(self, e_values, fill=0.0):
        """要素ごとの値を、題材の全体の細格子(case.fine.shape)へ。"""
        full = np.full(self.case.fine.shape, fill, float)
        full[self.sl] = self.to_box(e_values, fill)
        return full


class ConeDensity:
    """円錐フィルタ 1 回 + Heaviside 射影(η=0.5)。"""

    eta_out = 0.5

    def __init__(self, D):
        self.D = D

    def forward(self, xv, beta):
        D = self.D
        xt = D.filtered(xv)
        xb, dxb = project_h(xt, beta)
        xb[D.keep_e] = 1.0
        dxb[D.keep_e] = 0.0
        self.cache = dxb
        return xb, xt

    def backward(self, dL_dxb):
        return self.D.Wv.T @ (dL_dxb * self.cache)


class DualDensity:
    """二重フィルタ(開き = 侵食 → 膨張): x → G → H(η1) → G → H(η2=1−η1)。薄い部材は 1 回目の射影で消える。

    G はガウスフィルタ(設計領域の外は 0、箱の外も 0)。G は対称なので随伴は G そのもの。保持は常に 1。
    最小幅の目安(σ=1 mm・1 mm 格子): η1=0.95 で板 3.9 mm・丸棒 4.9 mm 以上が残る。
    """

    def __init__(self, D, sigma_mm=1.0, eta1=0.95):
        self.D = D
        self.sig = sigma_mm / D.h
        self.eta1, self.eta2 = eta1, 1.0 - eta1
        self.eta_out = self.eta2
        self.shape = D.shape
        self.dom_box = D.to_box(1.0, 0.0)
        self.keep_box = D.to_box(D.keep_e.astype(float), 0.0) > 0.5
        self.var_flat = D.act[D.var_idx]

    def G(self, a):
        from scipy.ndimage import gaussian_filter
        return gaussian_filter(a, self.sig, mode="constant", cval=0.0, truncate=3.0)

    def forward(self, xv, beta):
        D = self.D
        x0 = np.zeros(D.dom.size)
        x0[self.var_flat] = xv
        x0 = x0.reshape(self.shape)
        x0[self.keep_box] = 1.0
        xt1 = self.G(x0)
        xb1, d1 = project_h(xt1, beta, self.eta1)
        xb1 = xb1 * self.dom_box
        d1 = d1 * self.dom_box
        xb1[self.keep_box] = 1.0
        d1[self.keep_box] = 0.0
        xt2 = self.G(xb1)
        xb2, d2 = project_h(xt2, beta, self.eta2)
        rho = xb2.ravel()[D.act].copy()
        d2e = d2.ravel()[D.act].copy()
        rho[D.keep_e] = 1.0
        d2e[D.keep_e] = 0.0
        self.cache = (d1, d2e)
        return rho, xt2.ravel()[D.act].copy()

    def backward(self, dL_dxb):
        D = self.D
        d1, d2e = self.cache
        g2 = np.zeros(D.dom.size)
        g2[D.act] = dL_dxb * d2e
        gb1 = self.G(g2.reshape(self.shape))
        gx = self.G(gb1 * d1)
        return gx.ravel()[self.var_flat]


class FastFEM:
    """上三角 CSR の構造を最初に 1 回作り、毎回 bincount で値だけ組んで PARDISO で分解する。"""

    def __init__(self, D: Design):
        t0 = time.perf_counter()
        m = D.model
        self.m = m
        self.ed = np.asarray(m.edof[m.active], np.int64)
        nfree = len(m.free)
        fm = np.full(m.ndof, -1, np.int64)
        fm[m.free] = np.arange(nfree)
        self.fm = fm
        a_idx, b_idx = np.divmod(np.arange(576), 24)
        keys, ei, li = [], [], []
        step = 20000
        for s in range(0, len(self.ed), step):
            e = fm[self.ed[s:s + step]]
            r, c = e[:, a_idx], e[:, b_idx]
            ok = (r >= 0) & (c >= 0) & (r <= c)
            i, l = np.nonzero(ok)
            keys.append(r[i, l] * nfree + c[i, l]); ei.append((i + s).astype(np.int32)); li.append(l.astype(np.int16))
        keys = np.concatenate(keys)
        self.ei, self.li = np.concatenate(ei), np.concatenate(li)
        uk, inv = np.unique(keys, return_inverse=True)
        del keys
        self.pos = inv.astype(np.int32)
        rr, cc = np.divmod(uk, nfree)
        self.nnz = len(uk)
        self.indices = cc.astype(np.int32)
        self.indptr = np.concatenate([[0], np.cumsum(np.bincount(rr, minlength=nfree))]).astype(np.int32)
        self.nfree = nfree
        self.ke = m.ke.ravel().astype(float)
        self.solver = fastfem._pardiso()
        self.K = None
        self.d_mat = fem.elasticity_matrix(m.E, m.nu)
        self.free = m.free
        self.f = m.f
        self.seconds = dict(build=time.perf_counter() - t0, assemble=0.0, factor=0.0, solve=0.0)

    def factor(self, E_e):
        t0 = time.perf_counter()
        w = E_e[self.ei] * self.ke[self.li]
        data = np.bincount(self.pos, weights=w, minlength=self.nnz)
        K = sp.csr_matrix((data, self.indices, self.indptr), shape=(self.nfree, self.nfree))
        K.has_sorted_indices = True
        t1 = time.perf_counter()
        self.K = K
        self.solver.factorize(K)
        self.seconds["assemble"] += t1 - t0
        self.seconds["factor"] += time.perf_counter() - t1

    def solve(self, rhs_full):
        t0 = time.perf_counter()
        x = self.solver.solve(self.K, np.ascontiguousarray(rhs_full[self.free]))
        out = np.zeros(self.m.ndof)
        out[self.free] = x
        self.seconds["solve"] += time.perf_counter() - t0
        return out

    def free_memory(self):
        self.solver.free_memory(everything=False)


# ---- 応力の評価点 ----
def eval_points(kind: str):
    """要素の応力を測る点。'center' = 要素中心 / 'faces' = 6 面の中心(採点と同じ)/ 'both' = 両方。"""
    pts = []
    if kind in ("center", "both"):
        pts.append((0.0, 0.0, 0.0))
    if kind in ("faces", "both"):
        pts += list(stress._FACE_POINTS)
    return pts


def project_h(xt, beta, eta=0.5):
    t0 = np.tanh(beta * eta)
    den = t0 + np.tanh(beta * (1.0 - eta))
    th = np.tanh(beta * (xt - eta))
    return (t0 + th) / den, beta * (1.0 - th ** 2) / den


class Evaluator:
    """x(設計変数)→ AL 関数値と勾配。state にいちばん新しい解(u, 応力, g)を残す。"""

    def __init__(self, D: Design, pts="faces", q=0.5, pnorm=8.0, sigma_lim=None, safety=2.0, c_lim=1.0):
        self.D = D
        self.q = q
        self.P = pnorm
        self.pts = eval_points(pts)
        d = D.fem.d_mat
        self.T = np.stack([d @ stress._strain_displacement_at(*p) for p in self.pts])   # (np,6,24)
        self.sigma_lim = (D.allowable / safety) * c_lim if sigma_lim is None else sigma_lim
        self.coef = D.sf_stress / self.sigma_lim
        self.ke = D.model.ke
        self.state = {}

    def stress_measure(self, u):
        """制約要素ごとの代表応力 s(無次元、p ノルム)と、勾配のための部品。"""
        D = self.D
        ue = u[D.fem.ed[D.cons_idx]]                       # (nc,24)
        sig = np.einsum("nj,pkj->npk", ue, self.T)          # (nc,np,6)
        vm = stress.von_mises(sig)                          # (nc,np)
        vmx = np.maximum(vm.max(axis=1), 1e-30)
        r = (vm / vmx[:, None]) ** self.P
        s = vmx * r.sum(axis=1) ** (1.0 / self.P)
        return ue, sig, vm, s

    def run(self, xv, beta, lam, mu, want_grad=True, need_g=False):
        D = self.D
        xb, xt = D.dens.forward(xv, beta)
        Ee = E_MIN + (1.0 - E_MIN) * xb ** PENAL
        D.fem.factor(Ee)
        u = D.fem.solve(D.fem.f)
        ue, sig, vm, s = self.stress_measure(u)
        xs = np.maximum(xb[D.cons_idx], 1e-3)
        rel = xs ** self.q
        g = rel * s * self.coef - 1.0
        tshift = lam + mu * g
        act = tshift > 0
        pen = float(np.sum(np.where(act, tshift ** 2, 0.0) - lam ** 2) / (2.0 * mu))
        vol = float(xb[D.var_idx].sum())
        L = vol + pen
        self.state = dict(xb=xb, xt=xt, u=u, g=g, s=s, vol=vol, pen=pen, vm=vm)
        if not want_grad:
            return L, None
        w = np.maximum(tshift, 0.0)                          # dPen/dg
        # 陽な項
        dL_dxb = np.zeros(D.n)
        dL_dxb[D.var_idx] += 1.0
        dL_dxb[D.cons_idx] += w * self.q * xs ** (self.q - 1.0) * s * self.coef * (xb[D.cons_idx] >= 1e-3)
        # 随伴: dPen/du
        vmc = np.maximum(vm, 1e-30)
        # s = (Σ vm^P)^(1/P)  →  ∂s/∂vm_p = s^(1-P) vm_p^(P-1)
        ds_dvm = (np.maximum(s, 1e-30)[:, None] ** (1.0 - self.P)) * vmc ** (self.P - 1.0)
        sxx, syy, szz, sxy, syz, szx = (sig[..., i] for i in range(6))
        dvm = np.stack([2 * sxx - syy - szz, 2 * syy - szz - sxx, 2 * szz - sxx - syy, 6 * sxy, 6 * syz, 6 * szx], -1) \
            / (2.0 * vmc[..., None])                         # (nc,np,6)
        coef_e = w * rel * self.coef                          # (nc,)
        tmp = (coef_e[:, None] * ds_dvm)[..., None] * dvm        # (nc,np,6)
        gue = np.einsum("npk,pkj->nj", tmp, self.T)           # (nc,24)
        rhs = np.bincount(D.fem.ed[D.cons_idx].ravel(), weights=gue.ravel(), minlength=D.model.ndof)
        lam_u = D.fem.solve(rhs)
        # 陰な項: −λᵀ (∂K/∂xb) u
        ua = u[D.fem.ed]
        la = lam_u[D.fem.ed]
        quad = np.einsum("nj,nj->n", la @ self.ke, ua)
        dL_dxb -= (1.0 - E_MIN) * PENAL * xb ** (PENAL - 1.0) * quad
        grad = D.dens.backward(dL_dxb)
        return L, grad

    def constraint(self, xv, beta):
        """g と体積(再評価)。"""
        self.run(xv, beta, np.zeros(self.D.nc), 1.0, want_grad=False)
        return self.state["g"], self.state["vol"]

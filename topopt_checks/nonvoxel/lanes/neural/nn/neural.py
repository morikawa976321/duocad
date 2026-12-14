"""ニューラル陰関数で形を表す形状最適化(TOuNN 系: 座標 MLP の出力を密度にし、FEM の随伴感度を網の重みへ逆伝播する)。

形 = { x : s_θ(x) > τ }。s_θ はフーリエ特徴つき MLP。粗格子(探索格子 2 mm)の各要素の密度は要素内 8 点の
sigmoid(β s) の平均(網は格子より細かい境界を持てるので、要素の占有率に近い値を粗い FEM に渡す)。
目的は 露出面ではなく要素中心の von Mises の p ノルム(qp 緩和)+ 体積を目標へ寄せる罰則。体積目標を下げながら
細格子(0.667 mm、採点と同じ)で s>τ の形の安全率を測り、通る中で最小のものを残す。
"""
from __future__ import annotations

import os

# torch と pypardiso(MKL)がそれぞれ libiomp5md を載せ、既定では二重初期化で落ちる。
os.environ.setdefault("KMP_DUPLICATE_LIB_OK", "TRUE")

import argparse
import json
import math
import time
from pathlib import Path

import numpy as np
import pypardiso
import torch

import common as C
from duocad.topopt import acceptance, anchor, fem, stress

torch.set_num_threads(3)
OUT = Path(__file__).resolve().parents[1] / "nn_out"


class Net(torch.nn.Module):
    def __init__(self, lo, hi, nfreq: int, lam_mm: float, width: int = 64, depth: int = 3, seed: int = 0):
        super().__init__()
        g = torch.Generator().manual_seed(seed)
        self.register_buffer("B", torch.randn(3, nfreq, generator=g, dtype=torch.float64).float() / lam_mm)
        self.register_buffer("c", torch.tensor((lo + hi) / 2, dtype=torch.float32))
        self.register_buffer("h", torch.tensor((hi - lo) / 2, dtype=torch.float32))
        layers, d = [], 2 * nfreq + 3
        for _ in range(depth):
            layers += [torch.nn.Linear(d, width), torch.nn.SiLU()]
            d = width
        layers.append(torch.nn.Linear(d, 1))
        self.mlp = torch.nn.Sequential(*layers)

    def forward(self, x):
        z = 2 * math.pi * (x @ self.B)
        return self.mlp(torch.cat([torch.sin(z), torch.cos(z), (x - self.c) / self.h], 1))[:, 0]

    @torch.no_grad()
    def eval_np(self, pts: np.ndarray, chunk: int = 200_000) -> np.ndarray:
        out = [self(torch.from_numpy(pts[i:i + chunk]).float()).numpy() for i in range(0, len(pts), chunk)]
        return np.concatenate(out) if out else np.zeros(0)


class Coarse:
    """探索格子の密度場の FEM と、p ノルム応力・コンプライアンスの随伴感度。"""

    def __init__(self, case: C.Case, tilt_deg: float = 0.0, q: float = 0.5, pnorm: float = 8.0, penal: float = 3.0,
                 fixed_only: int | None = None):
        grid, cond = case.grid, case.prob.prepared.conditions
        # 自主規制で空ける要素も FEM には載せて密度を emin に固定する(固定面の節点が空ける側にしか接していないと
        # 条件の節点が落ちるため。dilution の穴の壁)。
        D = case.prob.prepared.space.mask | case.keep_c
        fixed_faces = tuple(cond.fixed_faces) if fixed_only is None else (tuple(cond.fixed_faces)[fixed_only],)
        rep, fixed, load = acceptance.condition_check(D, cond.table, fixed_faces, cond.load_faces, cond.forces)
        assert rep["status"] == "pass", rep
        floating = anchor.floating_dofs(D)
        self.model = fem.Model(*D.shape, fixed_dofs=fixed, load=load, extra_fixed_dofs=floating, active_mask=D, emin=1e-6)
        loads = [self.model.f.copy()]
        self.weights = [1.0]
        if tilt_deg:
            F = np.asarray(cond.forces, float)
            tot = F.sum(0); uh = tot / np.linalg.norm(tot)
            ref = np.array([1.0, 0, 0]) if abs(uh[0]) < 0.8 else np.array([0, 1.0, 0])
            e1 = np.cross(uh, ref); e1 /= np.linalg.norm(e1); e2 = np.cross(uh, e1)
            c, s = math.cos(math.radians(tilt_deg)), math.sin(math.radians(tilt_deg))
            for e in (e1, e2):
                forces = tuple(tuple(np.linalg.norm(f) * e) for f in F)
                _r, _fx, ld = acceptance.condition_check(D, cond.table, cond.fixed_faces, cond.load_faces, forces)
                fe = fem.Model(*D.shape, fixed_dofs=fixed, load=ld, extra_fixed_dofs=floating, active_mask=D).f
                for sg in (1, -1):
                    loads.append(c * loads[0] + sg * s * fe)
                    self.weights.append(1.0)
        self.F = np.stack(loads, 1)                     # (ndof, ncase)
        self.free = np.asarray(self.model.free)
        nodes = [anchor.face_node_ids(cond.table, f) for f in tuple(cond.fixed_faces) + tuple(cond.load_faces)]
        layer = stress.boundary_layer_cells(grid.shape, np.concatenate(nodes))
        self.region = np.flatnonzero((case.domain_c & ~case.keep_c & ~layer).ravel())
        self.design = np.flatnonzero((case.domain_c & ~case.keep_c).ravel())
        self.keep = np.flatnonzero(case.keep_c.ravel())
        self.shape = D.shape
        self.DB = fem.elasticity_matrix(self.model.E, self.model.nu) @ stress._strain_displacement_at(0.0, 0.0, 0.0)
        self.sf = stress.UnitScale(grid.spacing, 1.0, cond.youngs_modulus_mpa, solved_load=1.0).stress_factor
        self.q, self.p, self.penal = q, pnorm, penal
        self.solver = pypardiso.PyPardisoSolver(mtype=2)
        self._pattern()

    def _pattern(self):
        """自由度に縮めた K の上三角 CSR の並びを一度だけ作る(毎反復は値を bincount で詰めるだけ)。"""
        m = self.model
        rows, cols = m._coo_indices()
        fmap = np.full(m.ndof, -1, np.int64)
        fmap[self.free] = np.arange(len(self.free))
        r, c = fmap[rows], fmap[cols]
        keep = (r >= 0) & (c >= 0) & (c >= r)
        nf = len(self.free)
        key = r[keep] * nf + c[keep]
        uk, inv = np.unique(key, return_inverse=True)
        self._keep, self._inv, self._nnz = np.flatnonzero(keep), inv, len(uk)
        ur, uc = uk // nf, uk % nf
        indptr = np.zeros(nf + 1, np.int64)
        np.add.at(indptr, ur + 1, 1)
        self._indptr, self._indices, self._nf = np.cumsum(indptr), uc, nf

    def stiffness(self, rho: np.ndarray):
        import scipy.sparse as sp
        m = self.model
        flat = rho.ravel()
        if m.active is not None:
            flat = flat[m.active]
        ee = m.emin + flat ** self.penal * (m.E - m.emin)
        vals = (m.ke.ravel()[None, :] * ee[:, None]).ravel()[self._keep]
        data = np.bincount(self._inv, weights=vals, minlength=self._nnz)
        return sp.csr_matrix((data, self._indices, self._indptr), shape=(self._nf, self._nf))

    def full(self, rho_design: np.ndarray) -> np.ndarray:
        r = np.zeros(int(np.prod(self.shape)))
        r[self.keep] = 1.0
        r[self.design] = rho_design
        return r

    def analyse(self, rho_design: np.ndarray) -> dict:
        m = self.model
        rho = self.full(rho_design)
        Kf = self.stiffness(rho)
        self.solver.factorize(Kf)
        U = np.zeros_like(self.F)
        U[self.free] = self.solver.solve(Kf, self.F[self.free]).reshape(len(self.free), -1)
        edof = m.edof
        # コンプライアンスの感度
        dE = self.penal * rho ** (self.penal - 1) * (m.E - m.emin)
        comp = float((self.F * U).sum())
        # 要素中心の von Mises(qp 緩和 ρ^q σ)の p ノルム、全荷重ケースをまとめて
        R = self.region
        rR = rho[R]
        ue = [U[:, k][edof[R]] for k in range(U.shape[1])]
        sig = [(u @ self.DB.T) * self.sf for u in ue]
        vm = [stress.von_mises(s) for s in sig]
        vt = [rR ** self.q * v for v in vm]
        vmax = max(float(v.max()) for v in vt)
        PN = vmax * sum(float(np.sum((v / vmax) ** self.p)) for v in vt) ** (1.0 / self.p)
        g_explicit = np.zeros(len(rho))
        rhs = np.zeros_like(self.F)
        for k in range(len(vt)):
            w = (vt[k] / PN) ** (self.p - 1)
            g_explicit[R] += w * self.q * np.maximum(rR, 1e-9) ** (self.q - 1) * vm[k]
            s = sig[k]
            sxx, syy, szz, sxy, syz, szx = (s[:, i] for i in range(6))
            dvm = np.stack([2 * sxx - syy - szz, 2 * syy - szz - sxx, 2 * szz - sxx - syy,
                            6 * sxy, 6 * syz, 6 * szx], 1) / (2 * np.maximum(vm[k], 1e-12)[:, None])
            ge = ((w * rR ** self.q)[:, None] * dvm) @ self.DB * self.sf
            np.add.at(rhs[:, k], edof[R], ge)
        lam = np.zeros_like(self.F)
        lam[self.free] = self.solver.solve(Kf, rhs[self.free]).reshape(len(self.free), -1)
        g_implicit = np.zeros(len(rho))
        g_comp = np.zeros(len(rho))
        act = self.design
        ke = m.ke
        for k in range(U.shape[1]):
            uk = U[:, k][edof[act]]
            lk = lam[:, k][edof[act]]
            g_implicit[act] -= dE[act] * np.einsum("ij,jk,ik->i", lk, ke, uk)
            g_comp[act] -= dE[act] * np.einsum("ij,jk,ik->i", uk, ke, uk)
        dPN = g_explicit + g_implicit
        return dict(PN=PN, vmax=vmax, comp=comp, dPN=dPN[act], dC=g_comp[act])


def fine_points(case: C.Case):
    idx = np.flatnonzero(case.allowed_f.ravel() & ~case.keep_f.ravel())
    X = [case.fine.centers_1d(a) for a in range(3)]
    ijk = np.unravel_index(idx, case.fine.shape)
    pts = np.stack([X[a][ijk[a]] for a in range(3)], 1)
    return idx, pts


def fine_shape(case, s_vals, idx, tau):
    m = np.zeros(case.fine.shape, bool).ravel()
    m[idx[s_vals > tau]] = True
    m = m.reshape(case.fine.shape) | case.keep_f
    return C.clean(m, case.keep_f)


def check(case, net, idx, pts, vol_design=None):
    """細格子で s>τ の形を作り安全率を測る。τ=0 と、粗格子の密度の総量と同じ体積になる τ の 2 通り。"""
    s = net.eval_np(pts)
    taus = [0.0]
    if vol_design is not None:
        n = int(round(vol_design / case.fine.spacing ** 3))
        if 0 < n < len(s):
            taus.append(float(np.partition(s, len(s) - n)[len(s) - n]))
    outs = []
    for tau in taus:
        mat = fine_shape(case, s, idx, tau)
        out = dict(tau=round(tau, 4), vol=round(float(mat.sum()) * case.fine.spacing ** 3, 1), ncomp=C.n_components(mat))
        if out["ncomp"] == 1:
            r = C.strength(case, mat)
            out.update(sf=r.get("sf"), peak_pos=r.get("peak_pos"))
        else:
            out["sf"] = None
        outs.append(out)
    return outs


def run(name: str, args) -> dict:
    t0 = time.time()
    case = C.load_case(name)
    co = Coarse(case, tilt_deg=args.tilt, pnorm=args.p)
    # 補助ケース: 固定面を 1 つだけ残して同じ荷重を受ける(支持が 1 つ要らなくなって切り離されるのを防ぐ。path の A)
    nfix = len(tuple(case.prob.prepared.conditions.fixed_faces))
    aux = [Coarse(case, fixed_only=i) for i in range(nfix)] if args.aux > 0 and nfix > 1 else []
    grid = case.grid
    X = C.centers(grid)
    cpts = np.stack([X[a].ravel()[co.design] for a in range(3)], 1)
    h = grid.spacing
    offs = np.array([[i, j, k] for i in (-1, 1) for j in (-1, 1) for k in (-1, 1)], float) * h / 4
    sub = torch.from_numpy((cpts[:, None, :] + offs[None]).reshape(-1, 3)).float()
    lo, hi = cpts.min(0) - h, cpts.max(0) + h
    torch.manual_seed(args.seed)
    net = Net(lo, hi, args.nfreq, args.lam_factor * case.min_width, width=args.width, seed=args.seed)
    Vd = len(co.design) * h ** 3
    v0 = args.v_start
    with torch.no_grad():
        net.mlp[-1].bias.fill_(math.log(v0 / (1 - v0)) / args.beta0)
    opt = torch.optim.Adam(net.parameters(), lr=args.lr)
    idx, fpts = fine_points(case)
    log = []
    checks = []
    OUT.mkdir(exist_ok=True)
    PN0 = None
    n = args.iters
    for it in range(n):
        frac = it / max(1, n - 1)
        vstar = args.v_start * (args.v_end / args.v_start) ** min(1.0, frac / 0.85)
        beta = args.beta0 * (args.beta1 / args.beta0) ** min(1.0, frac / 0.5)
        opt.zero_grad()
        sv = net(sub)
        rho_t = torch.sigmoid(beta * sv).view(-1, 8).mean(1)
        rho = rho_t.detach().numpy().astype(float)
        a = co.analyse(rho)
        if PN0 is None:
            PN0 = a["PN"]
        V = rho.sum() * h ** 3 / Vd
        if args.obj == "comp":
            g = a["dC"] / a["comp"]
            for cx in aux:
                ax = cx.analyse(rho)
                g = g + args.aux * ax["dC"] / ax["comp"]
            g = g + args.cv * 2 * (V / vstar - 1) / vstar * h ** 3 / Vd
        else:
            g = a["dPN"] / PN0 + args.cv * 2 * (V / vstar - 1) / vstar * h ** 3 / Vd
        (rho_t * torch.from_numpy(g).float()).sum().backward()
        opt.step()
        rec = dict(it=it, V=round(V, 5), vstar=round(vstar, 5), PN=round(a["PN"], 3), vmax=round(a["vmax"], 2),
                   comp=round(a["comp"], 3), beta=round(beta, 2), t=round(time.time() - t0, 1))
        log.append(rec)
        if it % 10 == 0:
            print(json.dumps(rec), flush=True)
        if it >= args.check_from and (it % args.check_every == 0 or it == n - 1):
            outs = check(case, net, idx, fpts, V * Vd)
            best = max((o.get("sf") or 0) for o in outs)
            checks.append(dict(it=it, sf=best, outs=outs))
            torch.save(net.state_dict(), OUT / f"{name}_it{it}.pt")
            print("CHECK", it, json.dumps(outs), flush=True)
            fails = [c for c in checks[-3:] if (c.get("sf") or 0) < args.stop_sf]
            if len(checks) >= 3 and len(fails) == 3:
                break
    res = dict(case=name, args=vars(args), checks=checks, seconds=round(time.time() - t0, 1))
    (OUT / f"{name}_run.json").write_text(json.dumps(dict(res, log=log), default=float, indent=1))
    case.prob.cleanup()
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("case")
    ap.add_argument("--iters", type=int, default=200)
    ap.add_argument("--v_start", type=float, default=0.15)
    ap.add_argument("--v_end", type=float, default=0.02)
    ap.add_argument("--beta0", type=float, default=3.0)
    ap.add_argument("--beta1", type=float, default=24.0)
    ap.add_argument("--cv", type=float, default=50.0)
    ap.add_argument("--lr", type=float, default=2e-3)
    ap.add_argument("--p", type=float, default=8.0)
    ap.add_argument("--obj", choices=["comp", "pnorm"], default="comp")
    ap.add_argument("--aux", type=float, default=0.0, help="固定面 1 つずつの補助ケースの重み")
    ap.add_argument("--tilt", type=float, default=0.0)
    ap.add_argument("--nfreq", type=int, default=64)
    ap.add_argument("--lam_factor", type=float, default=3.0)
    ap.add_argument("--width", type=int, default=64)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--check_from", type=int, default=60)
    ap.add_argument("--check_every", type=int, default=10)
    ap.add_argument("--stop_sf", type=float, default=1.6)
    args = ap.parse_args()
    run(args.case, args)


if __name__ == "__main__":
    main()

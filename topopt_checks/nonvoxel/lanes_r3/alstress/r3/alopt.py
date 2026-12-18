"""拡張ラグランジュ法の外側ループ(体積最小、要素ごとの応力制約)。

    python alopt.py <case> --factor 1 --iters 40 --out out/<tag>

AL: L = V + Σ_e [max(0, λ_e + μ g_e)² − λ_e²] / (2μ)、g_e = ρ̄_e^q s_e / σ_lim − 1。内側は L-BFGS-B(境界 [0,1])。
外側ごとに λ ← max(0, λ + μ g)、μ ← min(γ μ, μ_max)、β ← 継続。
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np
from scipy.optimize import minimize

sys.path.insert(0, str(Path(__file__).resolve().parent))
import alfem  # noqa: E402


def beta_at(k, args):
    return min(args.beta_max, args.beta0 * args.beta_gain ** (k // args.beta_every))


def run_al(D, ev, x0, args, log, lam=None):
    t0 = time.time()
    xv = x0.copy()
    lam = np.zeros(D.nc) if lam is None else lam.copy()
    mu = args.mu0
    hist = []
    nev = 0
    for k in range(args.iters):
        beta = beta_at(k, args)
        cnt = [0]

        def fun(x):
            cnt[0] += 1
            L, g = ev.run(x, beta, lam, mu)
            return L, g

        res = minimize(fun, xv, jac=True, method="L-BFGS-B", bounds=[(0.0, 1.0)] * len(xv),
                       options=dict(maxiter=args.inner, maxfun=args.inner * 2, maxcor=args.maxcor, ftol=1e-10, gtol=1e-8))
        xv = res.x
        nev += cnt[0]
        g, vol = ev.constraint(xv, beta)
        st = ev.state
        viol = np.maximum(g, 0.0)
        # 緩和なしの違反: s/σ_lim − 1(ρ̄ ≥ 0.5 の要素だけ)
        raw = st["s"] * ev.coef - 1.0
        dense = st["xb"][D.cons_idx] >= 0.5
        raw_max = float(raw[dense].max()) if dense.any() else float("nan")
        lam = np.maximum(0.0, lam + mu * g)
        row = dict(k=k, beta=beta, mu=mu, nev=nev, vol_mm3=vol * D.h ** 3, vol_cells=vol,
                   gmax=float(g.max()), raw_max=raw_max, n_viol5=int((g > 0.05).sum()), n_act=int((lam > 0).sum()),
                   gray=float(((st["xb"][D.var_idx] > 0.05) & (st["xb"][D.var_idx] < 0.95)).mean()),
                   t=time.time() - t0, fac=D.fem.seconds["factor"])
        hist.append(row)
        log(f"[{k:3d}] β={beta:5.2f} μ={mu:6.1f} nev={nev:4d} V={row['vol_mm3']:8.0f} gmax={row['gmax']:+.3f} "
            f"raw={raw_max:+.3f} n>5%={row['n_viol5']:4d} λ>0:{row['n_act']:4d} gray={row['gray']:.3f} t={row['t']:.0f}s")
        if k % args.mu_every == args.mu_every - 1:
            mu = min(mu * args.mu_gain, args.mu_max)
    return xv, lam, hist


def init_x(D, mode):
    if mode == "full":
        return np.ones(D.nv)
    if mode.endswith(".npz"):
        z = np.load(mode)
        if "vertices" in z.files:               # 完成形のメッシュ(今の方式など)から出発する
            import judge
            occ = judge.occupy(D.name, D.factor, np.asarray(z["vertices"], float), np.asarray(z["faces"], np.int64))
            e = D.to_box(0.0)  # 形だけ使う
            box = occ[D.sl].astype(float)
            return np.clip(box.ravel()[D.act][D.var_idx], 0.0, 1.0)
        return z["xv"]
    return np.full(D.nv, float(mode))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("case")
    ap.add_argument("--factor", type=int, default=1)
    ap.add_argument("--filter-mm", type=float, default=2.0)
    ap.add_argument("--iters", type=int, default=40)
    ap.add_argument("--inner", type=int, default=12)
    ap.add_argument("--maxcor", type=int, default=10)
    ap.add_argument("--mu0", type=float, default=10.0)
    ap.add_argument("--mu-gain", type=float, default=1.5)
    ap.add_argument("--mu-every", type=int, default=2)
    ap.add_argument("--mu-max", type=float, default=2000.0)
    ap.add_argument("--beta0", type=float, default=1.0)
    ap.add_argument("--beta-gain", type=float, default=2.0)
    ap.add_argument("--beta-every", type=int, default=8)
    ap.add_argument("--beta-max", type=float, default=16.0)
    ap.add_argument("--pts", default="faces")
    ap.add_argument("--q", type=float, default=0.5)
    ap.add_argument("--pnorm", type=float, default=8.0)
    ap.add_argument("--c-lim", type=float, default=1.0, help="制約の応力上限 = 許容/2 × c_lim")
    ap.add_argument("--init", default="full", help="full か 0〜1 の一様値か npz")
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    logf = open(str(out) + ".log", "w", encoding="utf-8")
    t_start = time.time()

    def log(s):
        line = f"[{time.time() - t_start:6.1f}s] {s}"
        print(line, flush=True)
        logf.write(line + "\n"); logf.flush()

    log(f"== {args.case} {vars(args)}")
    D = alfem.Design(args.case, args.factor, args.filter_mm)
    log(f"設計格子 {D.h:.3f} mm、箱 {D.shape}、要素 {D.n}、設計変数 {D.nv}、制約 {D.nc}、フィルタ半径 {D.R:.2f} セル、"
        f"許容 {D.allowable:.1f} MPa、構築 {time.time() - t_start:.1f}s、K nnz {D.fem.nnz}")
    ev = alfem.Evaluator(D, pts=args.pts, q=args.q, pnorm=args.pnorm, c_lim=args.c_lim)
    x0 = init_x(D, args.init)
    xv, lam, hist = run_al(D, ev, x0, args, log)
    g, vol = ev.constraint(xv, beta_at(args.iters - 1, args))
    np.savez(str(out) + ".npz", xv=xv, lam=lam, xt=ev.state["xt"], xb=ev.state["xb"],
             xt_full=D.to_full(ev.state["xt"]).astype(np.float32), xb_full=D.to_full(ev.state["xb"]).astype(np.float32),
             beta=beta_at(args.iters - 1, args), h=D.h, factor=D.factor, filter_mm=args.filter_mm)
    Path(str(out) + ".json").write_text(json.dumps(dict(args=vars(args), hist=hist, seconds=time.time() - t_start,
                                                         fem=D.fem.seconds), indent=1), encoding="utf-8")
    log(f"完了 {time.time() - t_start:.0f}s  FEM 秒 {json.dumps({k: round(v, 1) for k, v in D.fem.seconds.items()})}")


if __name__ == "__main__":
    main()

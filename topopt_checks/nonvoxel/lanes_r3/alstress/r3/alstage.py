"""多段の AL(2 mm 格子 → 1 mm 格子)。段の途中で、密度がほぼ 0 になった所を FEM から外して速くする。

    python alstage.py <case> <tag> [--s1-iters 40 --s2-iters 16 --s1-filter 3.0 --s2-filter 2.0 ...]
出力: out/<tag>_s1_al.npz、out/<tag>_s2_al.npz(alfinish.py がそのまま読める。キーは xt_full, xb_full, factor)、<tag>.log、<tag>.json
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np
from scipy import ndimage
from scipy.optimize import minimize

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import alfem  # noqa: E402
import core  # noqa: E402
import ls_run2  # noqa: E402


def plate_eta1(width_mm, sigma_mm, margin=0.01):
    """幅 width の板の中心の、σ のガウスぼかし後の値 erf(w/(2√2σ))。これを η1 にすると幅 w 未満の板が侵食で消える。"""
    import math
    return min(0.995, math.erf(width_mm / (2.0 * math.sqrt(2.0) * sigma_mm)) - margin)


def dual_args(a, factor, min_width):
    if a.filter != "dual":
        return None
    sig = a.s1_sigma if factor == 1 else (a.s2_sigma if a.s2_sigma else 0.25 * min_width)
    eta = a.s1_eta1 if factor == 1 else a.s2_eta1
    if eta is None:
        eta = plate_eta1(min_width, sig)
    return dict(sigma_mm=sig, eta1=eta)


def run_stage(name, case, factor, filter_mm, x_full, restrict, a, log, tag, label, D0=None):
    t0 = time.time()
    dual = dual_args(a, factor, case.min_width)
    D = D0 if D0 is not None else alfem.Design(name, factor, filter_mm, restrict=restrict, case=case, dual=dual)
    ev = alfem.Evaluator(D, pts=a.pts, q=a.q, pnorm=a.pnorm, c_lim=a.c_lim)
    log(f"-- {label}: 二重フィルタ {dual}")
    log(f"-- {label}: 設計格子 {D.h:.3f} mm 箱 {D.shape} 要素 {D.n} 変数 {D.nv} 制約 {D.nc} R={D.R:.2f}セル K nnz {D.fem.nnz} 構築 {time.time() - t0:.1f}s")
    xv = D.from_full(x_full)[D.var_idx]
    lam = np.zeros(D.nc)
    mu = a.mu0 if factor == 1 else a.s2_mu0
    iters = a.s1_iters if factor == 1 else a.s2_iters
    beta0 = a.beta0 if factor == 1 else a.s2_beta0
    every = a.beta_every
    nev = 0
    hist = []
    for k in range(iters):
        beta = min(a.beta_max, beta0 * a.beta_gain ** (k // every))
        cnt = [0]

        def fun(x):
            cnt[0] += 1
            return ev.run(x, beta, lam, mu)

        res = minimize(fun, xv, jac=True, method="L-BFGS-B", bounds=[(0.0, 1.0)] * len(xv),
                       options=dict(maxiter=a.inner, maxfun=a.inner * 2, maxcor=a.maxcor, ftol=1e-10, gtol=1e-8))
        xv = res.x
        nev += cnt[0]
        g, vol = ev.constraint(xv, beta)
        st = ev.state
        raw = st["s"] * ev.coef - 1.0
        dense = st["xb"][D.cons_idx] >= 0.5
        raw_max = float(raw[dense].max()) if dense.any() else float("nan")
        lam = np.maximum(0.0, lam + mu * g)
        gray = float(((st["xb"][D.var_idx] > 0.05) & (st["xb"][D.var_idx] < 0.95)).mean())
        row = dict(stage=label, k=k, beta=beta, mu=mu, nev=nev, n_elem=D.n, vol_mm3=vol * D.h ** 3, gmax=float(g.max()), raw_max=raw_max,
                   n_viol5=int((g > 0.05).sum()), n_act=int((lam > 0).sum()), gray=gray, t=time.time() - t0, fac=D.fem.seconds["factor"])
        hist.append(row)
        log(f"[{label} {k:2d}] β={beta:5.2f} μ={mu:6.1f} nev={nev:4d} n={D.n:6d} V={row['vol_mm3']:8.0f} gmax={row['gmax']:+.3f} "
            f"raw={raw_max:+.3f} n>5%={row['n_viol5']:4d} λ>0:{row['n_act']:4d} gray={gray:.3f} t={row['t']:.0f}s")
        if k % a.mu_every == a.mu_every - 1:
            mu = min(mu * a.mu_gain, a.mu_max)
        if (k + 1) % a.shrink_every == 0 and k + 1 < iters:
            xt_e = st["xt"]
            xt_full = D.to_full(xt_e)
            new = ndimage.binary_dilation(xt_full > a.shrink_thr, iterations=a.shrink_dil) & case.domain
            cur = D.to_full(np.ones(D.n)) > 0.5
            new &= cur
            if new.sum() < 0.85 * cur.sum():
                x_e = np.zeros(D.n); x_e[D.var_idx] = xv
                x_cur = D.to_full(x_e)
                lam_e = np.zeros(D.n); lam_e[D.cons_idx] = lam
                lam_full = D.to_full(lam_e)
                D = alfem.Design(name, factor, filter_mm, restrict=new, case=case, dual=dual)
                ev = alfem.Evaluator(D, pts=a.pts, q=a.q, pnorm=a.pnorm, c_lim=a.c_lim)
                xv = D.from_full(x_cur)[D.var_idx]
                lam = D.from_full(lam_full)[D.cons_idx]
                log(f"   縮小: 要素 {D.n}、変数 {D.nv}、制約 {D.nc}(構築込み {time.time() - t0:.0f}s)")
    g, vol = ev.constraint(xv, min(a.beta_max, beta0 * a.beta_gain ** ((iters - 1) // every)))
    st = ev.state
    x_e = np.zeros(D.n); x_e[D.var_idx] = xv; x_e[D.keep_e] = 1.0
    out = dict(xt_full=D.to_full(st["xt"]).astype(np.float32), xb_full=D.to_full(st["xb"]).astype(np.float32),
               x_full=D.to_full(x_e), factor=factor, filter_mm=filter_mm, eta=D.dens.eta_out)
    log(f"-- {label} 完了 {time.time() - t0:.0f}s FEM 秒 {json.dumps({k2: round(v, 1) for k2, v in D.fem.seconds.items()})}")
    return out, hist


SCORES = []


def finish(case, tag, stage):
    """仕上げは同期で行い、score2 は裏で走らせる(次の段の AL を待たせない)。最後に main が待つ。"""
    import subprocess
    name = f"{tag}_{stage}"
    r = subprocess.run([sys.executable, str(HERE / "alfinish.py"), case, str(HERE / "out" / f"{tag}_{stage}_al.npz"), name, "--no-score"])
    npz = HERE / "out" / f"{name}.npz"
    if r.returncode == 0 and npz.exists():
        lab = HERE.parents[2]
        logf = open(HERE / "out" / f"{name}_score.log", "w", encoding="utf-8")
        p = subprocess.Popen([sys.executable, str(lab / "ref" / "score2.py"), case, str(npz), "--json", str(HERE / "out" / f"{name}_score.json")],
                             cwd=str(lab / "ref"), stdout=logf, stderr=subprocess.STDOUT)
        SCORES.append((name, p))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("case"); ap.add_argument("tag")
    ap.add_argument("--s1-iters", type=int, default=40)
    ap.add_argument("--s2-iters", type=int, default=24)
    ap.add_argument("--s1-filter", type=float, default=3.0)
    ap.add_argument("--s2-filter", type=float, default=2.0)
    ap.add_argument("--inner", type=int, default=12)
    ap.add_argument("--maxcor", type=int, default=10)
    ap.add_argument("--mu0", type=float, default=10.0)
    ap.add_argument("--mu-gain", type=float, default=1.5)
    ap.add_argument("--mu-every", type=int, default=2)
    ap.add_argument("--mu-max", type=float, default=2000.0)
    ap.add_argument("--beta0", type=float, default=1.0)
    ap.add_argument("--s2-beta0", type=float, default=8.0)
    ap.add_argument("--beta-gain", type=float, default=2.0)
    ap.add_argument("--beta-every", type=int, default=8)
    ap.add_argument("--beta-max", type=float, default=32.0)
    ap.add_argument("--pts", default="faces")
    ap.add_argument("--q", type=float, default=0.5)
    ap.add_argument("--pnorm", type=float, default=8.0)
    ap.add_argument("--c-lim", type=float, default=1.0)
    ap.add_argument("--init", default="full", help="full | baseline メッシュの npz")
    ap.add_argument("--shrink-every", type=int, default=8)
    ap.add_argument("--shrink-thr", type=float, default=0.02)
    ap.add_argument("--shrink-dil", type=int, default=1)
    ap.add_argument("--s2-dil", type=int, default=2, help="2 段目の設計領域 = 1 段目の x̃>0.05 を 1 mm 格子のこのセル数だけ膨らませた所")
    ap.add_argument("--filter", default="cone", choices=["cone", "dual"])
    ap.add_argument("--s1-sigma", type=float, default=2.0)
    ap.add_argument("--s1-eta1", type=float, default=None, help="省略なら最小幅の板が残る値")
    ap.add_argument("--s2-sigma", type=float, default=None, help="省略なら最小幅/4")
    ap.add_argument("--s2-eta1", type=float, default=None)
    ap.add_argument("--no-s2", action="store_true")
    ap.add_argument("--from-s1", default=None, help="保存した S1 の npz から S2 だけ走らせる")
    ap.add_argument("--s2-mu0", type=float, default=100.0)
    ap.add_argument("--finish-each", action="store_true", help="各段の後に alfinish.py(仕上げ+score2)を走らせる")
    a = ap.parse_args()
    out = HERE / "out"
    out.mkdir(exist_ok=True)
    logf = open(out / f"{a.tag}.log", "w", encoding="utf-8")
    t_start = time.time()

    def log(s):
        line = f"[{time.time() - t_start:6.1f}s] {s}"
        print(line, flush=True); logf.write(line + "\n"); logf.flush()

    log(f"== {a.case} {a.tag} {vars(a)}")
    c1 = core.load_case(a.case, 1)
    if a.init == "full":
        x1 = np.where(c1.domain, 1.0, 0.0)
    else:
        import judge
        z = np.load(a.init)
        x1 = judge.occupy(a.case, 1, np.asarray(z["vertices"], float), np.asarray(z["faces"], np.int64)).astype(float)
    if a.from_s1:
        s1 = dict(np.load(a.from_s1)); h1 = []
        log(f"S1 は {a.from_s1} を使う")
    else:
        s1, h1 = run_stage(a.case, c1, 1, a.s1_filter, x1, None, a, log, a.tag, "S1")
        np.savez(out / f"{a.tag}_s1_al.npz", **{k: v for k, v in s1.items()})
        if a.finish_each:
            finish(a.case, a.tag, "s1")
    hist = h1
    if not a.no_s2:
        c2 = core.load_case(a.case, 2)
        xt1 = s1["xt_full"].astype(float)
        eta1_out = float(s1["eta"])
        x2f = ls_run2.resample(xt1, 1, 2, c2.fine.shape)
        geom = (x2f > eta1_out) & c2.domain
        restrict = ndimage.binary_dilation(x2f > 0.05, iterations=a.s2_dil) & c2.domain
        log(f"S2 の設計領域: {int(restrict.sum())} セル(1 mm)、S1 の形(x̃>{eta1_out:.2f}): {int(geom.sum())} セル")
        D2 = alfem.Design(a.case, 2, a.s2_filter, restrict=restrict, case=c2, dual=dual_args(a, 2, c2.min_width))
        target = float((geom & ~c2.keep).sum())
        x2 = None
        for dil in (0, 1, 2):
            xi = ndimage.binary_dilation(geom, iterations=dil).astype(float) if dil else geom.astype(float)
            xi = np.where(c2.domain, xi, 0.0)
            rho, _xt = D2.dens.forward(D2.from_full(xi)[D2.var_idx], a.s2_beta0)
            v = float(rho[D2.var_idx].sum())
            log(f"   S2 の初期形: 膨らませ {dil} セル → 二重フィルタ後の体積 {v:.0f} セル(S1 の形 {target:.0f} セル)")
            x2 = xi
            if v >= 0.97 * target:
                break
        s2, h2 = run_stage(a.case, c2, 2, a.s2_filter, x2, restrict, a, log, a.tag, "S2", D0=D2)
        np.savez(out / f"{a.tag}_s2_al.npz", **{k: v for k, v in s2.items()})
        hist += h2
        if a.finish_each:
            finish(a.case, a.tag, "s2")
    for name, p in SCORES:
        p.wait()
        sj = out / f"{name}_score.json"
        if sj.exists():
            d = json.loads(sj.read_text(encoding="utf-8"))
            log("score2 {}: valid={} vol={} sf={} sf_fine={} width={}({}) reasons={}".format(
                name, d.get("valid"), d.get("volume_mm3") and round(d["volume_mm3"]), d.get("safety_factor") and round(d["safety_factor"], 3),
                d.get("safety_factor_fine") and round(d["safety_factor_fine"], 3), d.get("min_width_mm") and round(d["min_width_mm"], 2),
                d.get("width_status"), d.get("reasons")))
    (out / f"{a.tag}.json").write_text(json.dumps(dict(args=vars(a), hist=hist, seconds=time.time() - t_start), indent=1), encoding="utf-8")
    log(f"全体 {time.time() - t_start:.0f}s")


if __name__ == "__main__":
    main()

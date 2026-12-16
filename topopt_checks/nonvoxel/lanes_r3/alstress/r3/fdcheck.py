"""AL 関数の勾配を中心差分と比べる(制約が有効になるよう応力の上限を調整)。"""
import sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import numpy as np
import alfem

name = sys.argv[1]; factor = int(sys.argv[2]); pts = sys.argv[3] if len(sys.argv) > 3 else "faces"
nsamp = int(sys.argv[4]) if len(sys.argv) > 4 else 8
dual = dict(sigma_mm=2.0 if factor == 1 else 1.0, eta1=0.66 if factor == 1 else 0.95) if (len(sys.argv) > 5 and sys.argv[5] == "dual") else None
D = alfem.Design(name, factor, 3.0, dual=dual)
print("n", D.n, "nv", D.nv, "nc", D.nc, "h", D.h, "R", D.R, "nnz", D.fem.nnz, flush=True)
ev = alfem.Evaluator(D, pts=pts, q=0.5, pnorm=8.0)
rng = np.random.default_rng(1)
x = np.clip(0.55 + 0.25 * rng.standard_normal(D.nv), 0, 1)
ev.run(x, 1.0, np.zeros(D.nc), 1.0, want_grad=False)
rel = np.maximum(ev.state["xb"][D.cons_idx], 1e-3) ** ev.q
ev.coef = 1.0 / np.percentile(ev.state["s"] * rel, 60)    # 約 4 割の制約が有効になる
lam = np.abs(rng.standard_normal(D.nc)) * 0.3
mu = 5.0
for beta in (1.0, 6.0):
    t = time.time()
    L, g = ev.run(x, beta, lam, mu)
    print("beta", beta, "L", L, "vol", ev.state["vol"], "pen", ev.state["pen"], "active", int((lam + mu * ev.state["g"] > 0).sum()),
          f"{time.time()-t:.1f}s", flush=True)
    idx = np.concatenate([rng.choice(D.nv, nsamp, replace=False), np.argsort(-np.abs(g))[:3]])
    for i in idx:
        d = 1e-5
        xp = x.copy(); xp[i] += d
        xm = x.copy(); xm[i] -= d
        Lp, _ = ev.run(xp, beta, lam, mu, want_grad=False)
        Lm, _ = ev.run(xm, beta, lam, mu, want_grad=False)
        fd = (Lp - Lm) / (2 * d)
        print(f"  i={i:6d} adj={g[i]:+.6e} fd={fd:+.6e} rel={(g[i]-fd)/(abs(fd)+1e-9):+.2e}", flush=True)
print(D.fem.seconds)

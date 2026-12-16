"""条件数と、小さな材料の欠片(体積率の小さい切断要素)・α の効き方。傾き 30° の片持ち梁(Q1)。

    python cond_study.py <h> <p>
行ごと: α、(対角で釣り合わせた)K の条件数の推定 λmax/λmin、解の残差、中央の表面応力(梁理論 3.0)、最小の体積率。
"""
import json
import sys

import numpy as np
import scipy.sparse as sp
import scipy.sparse.linalg as spla

import bench
import cc


def cond_est(K):
    dg = K.diagonal()
    s = 1.0 / np.sqrt(dg)
    Ks = (sp.diags(s) @ K @ sp.diags(s)).tocsc()
    lmax = spla.eigsh(Ks, k=1, which="LA", return_eigenvectors=False, tol=1e-4)[0]
    lmin = spla.eigsh(Ks, k=1, sigma=-1e-10, which="LM", return_eigenvectors=False, tol=1e-4)[0]
    return float(lmax), float(lmin)


h, p = float(sys.argv[1]), int(sys.argv[2])
for alpha in (1e-2, 1e-4, 1e-6, 1e-8, 1e-10):
    out, m = bench.cantilever(h, p, 16, angle=30.0, alpha=alpha)
    lmax, lmin = cond_est(m.K)
    fr = m.frac[m.active]
    row = dict(alpha=alpha, h=h, p=p, ndof=int(m.ndof), lmax=lmax, lmin=lmin, cond=lmax / lmin, residual=out["residual"],
               mid_S=out["mid_0.0"], mid_X=out["mid_x"], min_frac=float(fr.min()), n_frac_lt_1e3=int((fr < 1e-3).sum()),
               n_cut=int(len(m.cut_idx)))
    print(json.dumps(row), flush=True)

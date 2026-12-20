"""slab_t.py の丸棒版。棒の向き d ごとに、太さ k 以上と必ず測られる一番細い直径と、そのとき中軸の点が出るかを数える。"""
import numpy as np
import slab_t as A
from slab_t import edt, LIM
def measured(d, D, o, N=26):
    g = np.stack(np.meshgrid(*[np.arange(N) - (N - 1) / 2.0] * 3, indexing="ij"), -1) - o; r = np.linalg.norm(g - (g @ d)[..., None] * d, axis=-1); ins = r < D / 2; ft = edt(ins, return_distances=False, return_indices=True); out = np.inf; c = (N - 1) / 2.0
    for ax in range(3):
        a, b = [slice(None)] * 3, [slice(None)] * 3; a[ax], b[ax] = slice(None, -1), slice(1, None); p = np.argwhere(ins[tuple(a)] & ins[tuple(b)]); p = p[(np.abs(p - c) < 5.0).all(1)]; q = p.copy(); q[:, ax] += 1
        fp, fq = (ft[:, i[:, 0], i[:, 1], i[:, 2]].T.astype(float) for i in (p, q)); m = (p + q) / 2.0; u, v = fp - m, fq - m; nu, nv = np.linalg.norm(u, axis=1), np.linalg.norm(v, axis=1); k = (np.einsum("ij,ij->i", u, v) / np.maximum(nu * nv, 1e-12) < LIM) & (nu + nv - 1.0 > 2.0)
        if k.any(): out = min(out, float((nu + nv - 1.0)[k].min()))
    return out
def need(d, k, n=10, step=0.1):
    d = np.asarray(d, float); d /= np.linalg.norm(d); R = np.random.default_rng(0).random((n, 3)) - 0.5; ok = k + 1.6
    for D in np.arange(k + 1.6, k - 0.31, -step):
        if min(measured(d, D, o) for o in R) < k - 1e-9: break
        ok = D
    return float(ok)
if __name__ == "__main__":
    for d in ((1, 0, 0), (1, .07, .03), (1, .3, 0), (1, 1, 0), (1, .3, .3), (1, .6, .3), (1, 1, .5), (1, 1, 1)): print(d, "必要な直径(mm)", round(0.625 * need(d, 7.0), 3), flush=True)

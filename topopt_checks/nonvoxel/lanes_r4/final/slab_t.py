"""平らな板が採点の最小幅に必ず通る太さを、板の向きごとに数える。採点と同じ数え方(標本の中心が内側か、外側の標本への最短距離、向かい合う角度 150° 以上)を、格子に対する位置を変えた板で行う。単位は標本の刻み。
need(n, k): 法線 n の板で、太さ(標本単位)k 以上と必ず測られる一番薄い厚さ。"""
import math, numpy as np
from scipy.ndimage import distance_transform_edt as edt
LIM = math.cos(math.radians(150.0))
def measured(n, w, phi, N=26):
    """法線 n、厚さ w、ずれ phi の板を測った太さの最小。端の影響を除くため、中央の点だけ見る。"""
    g = np.stack(np.meshgrid(*[np.arange(N) - (N - 1) / 2.0] * 3, indexing="ij"), -1); s = g @ n - phi; ins = np.abs(s) < w / 2; ft = edt(ins, return_distances=False, return_indices=True); out = math.inf; c = (N - 1) / 2.0
    for ax in range(3):
        a, b = [slice(None)] * 3, [slice(None)] * 3; a[ax], b[ax] = slice(None, -1), slice(1, None); p = np.argwhere(ins[tuple(a)] & ins[tuple(b)]); p = p[(np.abs(p - c) < 4.0).all(1)]
        if not len(p): continue
        q = p.copy(); q[:, ax] += 1; fp, fq = (ft[:, i[:, 0], i[:, 1], i[:, 2]].T.astype(float) for i in (p, q)); m = (p + q) / 2.0; u, v = fp - m, fq - m; nu, nv = np.linalg.norm(u, axis=1), np.linalg.norm(v, axis=1); k = np.einsum("ij,ij->i", u, v) / np.maximum(nu * nv, 1e-12) < LIM
        if k.any(): out = min(out, float((nu + nv - 1.0)[k].min()))
    return out
def need(n, k, phases=8, step=0.05):
    n = np.asarray(n, float); n = n / np.linalg.norm(n); ok = k + 1.2
    for w in np.arange(k + 1.2, k - 0.31, -step):
        if min(measured(n, w, f) for f in (np.arange(phases) + 0.37) / phases) < k - 1e-9: break
        ok = w
    return float(ok)
B = (0.0, .03, .07, .15, .3, .5, .75, 1.0)
def table(k):
    """(向き(1, b, c) の一覧, 必要な厚さ)。0 ≤ c ≤ b ≤ 1 だけで足りる(格子は軸の入れ替えと反転で変わらない)。k ごとに控えを残す。"""
    from pathlib import Path
    f = Path(__file__).resolve().parent / "slab_t" / f"k{k:.3f}.npy"
    if f.exists(): T = np.load(f); return T[:, :3], T[:, 3]
    N = [(1.0, b, c) for b in B for c in B if c <= b]; T = np.array([[*(np.array(n) / np.linalg.norm(n)), need(n, k)] for n in N]); f.parent.mkdir(exist_ok=True); g = f.with_suffix(f".{np.random.randint(1 << 30)}.npy"); np.save(g, T); g.replace(f); return T[:, :3], T[:, 3]
def look(n, k):
    """法線の配列 n(行ごと)に対する必要な厚さ(標本単位)。近い向き 3 つの最大。"""
    from scipy.spatial import cKDTree
    D, w = table(k); a = np.sort(np.abs(n), axis=1)[:, ::-1]; a = a / np.maximum(np.linalg.norm(a, axis=1, keepdims=True), 1e-9); return w[cKDTree(D).query(a, k=3)[1]].max(axis=1)
if __name__ == "__main__":
    for n in ((1, 0, 0), (1, .03, 0), (1, .07, .03), (1, .15, 0), (1, .3, 0), (1, .5, 0), (1, 1, 0), (1, .3, .3), (1, .6, .3), (1, 1, .5), (1, 1, 1)): print(n, "必要な厚さ(mm、刻み 0.625)", round(0.625 * need(n, 7.0), 3), flush=True)

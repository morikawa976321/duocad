"""完成形の重さが、部材の長さで決まっているのか、強度(太さ)で決まっているのかを測る。強度の計算はしない。 python len_stat.py <題材...>
保持(必ず残す所)の外だけを見る。中心線(skimage の細線化)の長さ L と、材料のマスを一番近い中心線の点の太さ(距離変換の 2 倍)で分けた体積。"""
import sys; import numpy as np, scipy.ndimage as ndi; from pathlib import Path; from scipy.sparse import coo_matrix; from scipy.sparse.csgraph import minimum_spanning_tree; from skimage.morphology import skeletonize
import gen_realb as GB; from duocad.topopt import voxelize
import os; OUT = Path(os.environ.get("LEN_OUT", "out")); H = 0.6
def load(tag):
    q = OUT / f"{tag}.npz"; D = Path(os.environ.get("LEN_PSI", "../tilt/r3/out_ls/ls_out2"))
    for e in ("_peel_psi2.npy", "_psi2.npy"):
        if not tag[:3] in ("sE-", "qE-") and (D / (tag + e)).exists(): return np.load(D / (tag + e)), None
    if not q.exists(): return None
    z = np.load(q, allow_pickle=True); return np.asarray(z["vertices"], float), np.asarray(z["faces"])
def stat(v, f, g, keep):
    if f is None: return stat_psi(v, g, keep)
    lo = v.min(0) - 2 * H; fg = voxelize.Grid(origin=tuple(lo), spacing=H, shape=tuple(int(n) for n in np.ceil((v.max(0) + 2 * H - lo) / H)))
    m = voxelize.occupancy(voxelize.TriangleSoup(positions=v, triangles=f, face_index=np.zeros(len(f), np.int64)), fg, allow_empty=True)[0]
    return measure(m, H, lo, g, keep)
def stat_psi(psi, g, keep):
    """探索の場(1/2 格子、負が内側)。仕上げ(shaveE.field_of_psi)と同じ読み方で、さらに 2 倍に補間する。"""
    e = ndi.distance_transform_edt; m = psi < 0; h = g.spacing / 2; sd = ndi.gaussian_filter(np.where(m, e(m) - .5, .5 - e(~m)) * h, .7); sd = np.pad(sd, 2, constant_values=-h); s = 2; n = [k * s for k in sd.shape]
    q = np.meshgrid(*[(np.arange(k) + .5) / s - .5 for k in n], indexing="ij", sparse=False); u = ndi.map_coordinates(sd, q, order=1, mode="nearest"); return measure(u > 0, h / s, np.asarray(g.origin) - 2 * h, g, keep)
def measure(m, H, lo, g, keep):
    X = [((np.arange(n) + .5) * H + lo[a] - g.origin[a]) / g.spacing for a, n in enumerate(m.shape)]; I = [np.floor(x).astype(int) for x in X]; ok = [(i >= 0) & (i < g.shape[a]) for a, i in enumerate(I)]
    k = np.zeros(m.shape, bool); k[np.ix_(*ok)] = keep[np.ix_(*[i[o] for i, o in zip(I, ok)])]
    d = ndi.distance_transform_edt(m) * H; sk = skeletonize(m) & ~k; P = np.argwhere(sk); idx = -np.ones(m.shape, int); idx[sk] = np.arange(len(P)); r, c, w = [], [], []
    for o in [(a, b, e) for a in (0, 1) for b in (-1, 0, 1) for e in (-1, 0, 1) if (a, b, e) > (0, 0, 0)]:
        q = P + o; s = ((q >= 0) & (q < m.shape)).all(1); j = idx[tuple(q[s].T)]; h = j >= 0; r.append(np.flatnonzero(s)[h]); c.append(j[h]); w.append(np.full(h.sum(), H * np.sqrt(np.dot(o, o))))
    L = minimum_spanning_tree(coo_matrix((np.concatenate(w), (np.concatenate(r), np.concatenate(c))), shape=(len(P),) * 2)).sum(); t = 2 * d[sk] - H
    near = ndi.distance_transform_edt(~sk, return_distances=False, return_indices=True); body = m & ~k; T = (2 * d - H)[tuple(a[body] for a in near)]; V = body.sum() * H ** 3
    return dict(V=m.sum() * H ** 3, Vout=V, L=L, thin=float((T < 5.8).mean()), mid=float(((T >= 5.8) & (T < 7.5)).mean()), t50=float(np.median(t)), A=V / L)
for c in sys.argv[1:] if __name__ == "__main__" else []:
    p = GB.load(c); g = p.prepared.space.grid; K = np.asarray(p.prepared.conditions.keep_cells, bool)
    for tag in os.environ.get("LEN_TAGS", "corec10,sE-corec10,corec11,sE-corec11,pI-hull,qE-pI-hull,lsc9,qE-lsc9").split(","):
        x = load(f"{tag}_{c}_s0")
        if x is None: continue
        s = stat(*x, g, K); print(f"{c} {tag:11s} 体積 {s['V']:6.0f} 保持の外 {s['Vout']:6.0f} 長さ {s['L']:5.0f} 体積/長さ {s['A']:5.1f} 太さの中央 {s['t50']:.1f} 体積の割合 <5.8mm {s['thin']:.2f} 5.8〜7.5 {s['mid']:.2f}", flush=True)
    p.cleanup()

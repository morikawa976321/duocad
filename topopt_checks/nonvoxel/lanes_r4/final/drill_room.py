"""完成形の太い所に、貫通穴を開ける余地がどれだけあるか(形だけ。強度は見ない)。 python drill_room.py <題材...>
9 方向(3 軸と、軸に 45° の 6 方向)ごとに、形を回してから見る。材料の列(両端が空気で、保持を通らない)のうち、どの断面でも穴の中心から縁まで RH+WALL mm 以上ある列を集め、
そこに半径 RH の穴を開けたときに抜ける体積を数える。値は外形を変えないときの上限。"""
import os, sys; import numpy as np, scipy.ndimage as ndi
import len_stat as LS, gen_realb as GB; from duocad.topopt import voxelize
RH, WALL, H = 1.5, 4.5, 0.6
DIRS = [None, (0, 2, 45), (1, 2, 45)]
def masks(v, f, g, keep):
    lo = v.min(0) - 2 * H; fg = voxelize.Grid(origin=tuple(lo), spacing=H, shape=tuple(int(n) for n in np.ceil((v.max(0) + 2 * H - lo) / H)))
    m = voxelize.occupancy(voxelize.TriangleSoup(positions=v, triangles=f, face_index=np.zeros(len(f), np.int64)), fg, allow_empty=True)[0]
    I = [np.floor(((np.arange(n) + .5) * H + lo[a] - g.origin[a]) / g.spacing).astype(int) for a, n in enumerate(m.shape)]; ok = [(i >= 0) & (i < g.shape[a]) for a, i in enumerate(I)]
    k = np.zeros(m.shape, bool); k[np.ix_(*ok)] = keep[np.ix_(*[i[o] for i, o in zip(I, ok)])]; return m, k
def along_z(m, k):
    """z 方向の穴で抜ける体積(mm3)と、穴の場所のかたまりの数。"""
    d = np.stack([ndi.distance_transform_edt(m[:, :, z]) for z in range(m.shape[2])], 2) * H - 0.5 * H; good = m & ~k & (d >= RH + WALL)
    st = np.zeros((3, 3, 3), bool); st[1, 1, :] = True; lab, n = ndi.label(m, st)
    if not n: return 0.0, 0
    ok = np.ones(n + 1, bool); ok[0] = False; ok[np.unique(lab[m & ~good])] = False; col = ok[lab]
    if not col.any(): return 0.0, 0
    r = int(np.ceil(RH / H)); y, x = np.mgrid[-r:r + 1, -r:r + 1]; disc = (x * x + y * y) * H * H <= RH * RH; hole = ndi.binary_dilation(col, disc[:, :, None]) & m; return float(hole.sum() * H ** 3), int(ndi.label(hole)[1])
def best(m, k):
    out = []
    for a in range(3):
        M, K = np.moveaxis(m, a, 2), np.moveaxis(k, a, 2); out.append((*along_z(M, K), "xyz"[a]))
        if a < 2: continue
    for ax in ((0, 1), (0, 2), (1, 2)):
        for s in (45, -45):
            R = ndi.rotate(m.astype(np.float32), s, axes=ax, order=1, reshape=True) > .5; Q = ndi.rotate(k.astype(np.float32), s, axes=ax, order=1, reshape=True) > .3; a = ax[1]; out.append((*along_z(np.moveaxis(R, a, 2), np.moveaxis(Q, a, 2)), f"{'xyz'[ax[0]]}{'xyz'[ax[1]]}{s:+d}"))
    return max(out)
for c in sys.argv[1:]:
    p = GB.load(c); g = p.prepared.space.grid; K = np.asarray(p.prepared.conditions.keep_cells, bool); s = []
    for tag, nm in (("sE-corec10", "芯"), ("qE-pI-hull", "剥"), ("qE-lsc9", "レ")):
        x = LS.load(f"{tag}_{c}_s0")
        if x is None: continue
        m, k = masks(*x, g, K); V, n, a = best(m, k); s.append(f"{nm} {m.sum() * H ** 3:6.0f} 抜ける {V:5.0f} ({100 * V / (m.sum() * H ** 3):4.1f}%) {n}か所 {a}")
    print(c, " / ".join(s), flush=True); p.cleanup()

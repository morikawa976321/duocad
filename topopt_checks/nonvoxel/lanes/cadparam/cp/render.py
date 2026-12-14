"""メッシュ(npz)を細格子に占有化して3方向の投影(厚み)を1枚の PNG に描く。確認用。"""
import sys, numpy as np
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import matplotlib; matplotlib.use("Agg")
import matplotlib.pyplot as plt
from duocad.topopt import voxelize

def occ(v, f, h=0.5, pad=2.0):
    lo = v.min(0) - pad; hi = v.max(0) + pad
    shape = tuple(int(np.ceil(x)) for x in (hi - lo) / h)
    g = voxelize.Grid(origin=tuple(lo), spacing=h, shape=shape)
    soup = voxelize.TriangleSoup(positions=v, triangles=f, face_index=np.zeros(len(f), dtype=np.int64))
    return voxelize.occupancy(soup, g, allow_empty=True)[0], lo, h

def main(out, *paths):
    n = len(paths)
    fig, ax = plt.subplots(n, 3, figsize=(13, 3.2 * n), squeeze=False)
    for r, p in enumerate(paths):
        d = np.load(p); m, lo, h = occ(np.asarray(d["vertices"], float), np.asarray(d["faces"]))
        ext = lambda a, b: [lo[a], lo[a] + m.shape[a] * h, lo[b], lo[b] + m.shape[b] * h]
        for c, (axis, (a, b), lab) in enumerate([(2, (0, 1), "top (x-y)"), (1, (0, 2), "front (x-z)"), (0, (1, 2), "side (y-z)")]):
            ax[r, c].imshow(m.sum(axis).T * h if axis != 0 else m.sum(0).T * h, origin="lower", extent=ext(a, b), cmap="viridis")
            ax[r, c].set_title(f"{Path(p).stem} {lab}", fontsize=8); ax[r, c].grid(alpha=.3)
    fig.tight_layout(); fig.savefig(out, dpi=70)

if __name__ == "__main__":
    main(sys.argv[1], *sys.argv[2:])

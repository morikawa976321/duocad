"""採点の最小幅(final_width)と同じ計り方で、幅不足の中軸点の位置を出す(どこが細いかを見る道具)。"""
import sys, math, numpy as np
from scipy import ndimage
sys.path.insert(0, "mmc")
import common  # noqa
from duocad.topopt import final_width as fw, voxelize


def thin_points(v, f, spacing, required):
    grid = fw._sampling_grid(np.asarray(v, float), float(spacing), fw.MAX_SAMPLES)
    soup = voxelize.TriangleSoup(positions=np.asarray(v, float), triangles=np.asarray(f), face_index=np.zeros(len(f), np.int64))
    inside = voxelize.occupancy(soup, grid, allow_empty=True)[0]
    h = float(grid.spacing)
    feature = ndimage.distance_transform_edt(inside, return_distances=False, return_indices=True)
    cl = math.cos(math.radians(fw.MEDIAL_MIN_ANGLE_DEG))
    W, C = [], []
    for axis in range(3):
        lead = [slice(None)] * 3; tail = [slice(None)] * 3
        lead[axis], tail[axis] = slice(None, -1), slice(1, None)
        both = inside[tuple(lead)] & inside[tuple(tail)]
        p = np.argwhere(both); q = p.copy(); q[:, axis] += 1
        fp = feature[:, p[:, 0], p[:, 1], p[:, 2]].T.astype(float); fq = feature[:, q[:, 0], q[:, 1], q[:, 2]].T.astype(float)
        mid = (p + q) / 2.0; u, w = fp - mid, fq - mid
        nu, nv = np.linalg.norm(u, axis=1), np.linalg.norm(w, axis=1)
        cos = np.einsum('ij,ij->i', u, w) / np.maximum(nu * nv, 1e-12)
        med = (cos < cl) & (nu + nv - 1.0 > fw.NOISE_FLOOR_SAMPLES)
        W.append((nu[med] + nv[med] - 1.0) * h); C.append(np.asarray(grid.origin) + (mid[med] + 0.5) * h)
    W = np.concatenate(W); C = np.concatenate(C)
    t = W < required - h
    return W[t], C[t], h


if __name__ == "__main__":
    d = np.load(sys.argv[1]); req = float(sys.argv[2])
    W, C, h = thin_points(d["vertices"], d["faces"], 2.0, req)
    print("sampling", h, "thin", len(W))
    if len(W):
        cells = np.round(C / 2.0) * 2.0
        u, cnt = np.unique(cells, axis=0, return_counts=True)
        o = np.argsort(-cnt)[:15]
        for k in o:
            m = np.all(cells == u[k], axis=1)
            print(u[k], cnt[k], "minw", round(float(W[m].min()), 2))

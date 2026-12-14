"""完成メッシュに、ボクセルの格子より細いすき間(材料に挟まれた空き)があるかを射線で調べる。

使い方: <python> slit_check.py <case> <名前=mesh.npz> ...
軸に沿う射線を 0.25 mm 間隔で 3 方向に飛ばし、出てから次に入るまでの長さを数える。面積 = 本数 × 0.0625 mm²。
"""
import sys

import numpy as np

import score
from duocad.topopt import finalize

STEP = 0.25
BINS = (0.0, 0.01, 0.1, 0.2, 0.333, 0.667, 1.0)


def crossings(v, f, axis):
    u, w = [a for a in range(3) if a != axis]
    tri = v[f]
    lo = v.min(0)
    # 稜と頂点を踏まないように、射線の位置を半端な量ずらす
    u0, w0 = lo[u] - 0.1234567, lo[w] - 0.0987654
    hits_key, hits_t = [], []
    for p in tri:
        pu, pw, pt = p[:, u], p[:, w], p[:, axis]
        det = (pu[1] - pu[0]) * (pw[2] - pw[0]) - (pu[2] - pu[0]) * (pw[1] - pw[0])
        if det == 0.0:
            continue
        iu = np.arange(np.ceil((pu.min() - u0) / STEP), np.floor((pu.max() - u0) / STEP) + 1)
        iw = np.arange(np.ceil((pw.min() - w0) / STEP), np.floor((pw.max() - w0) / STEP) + 1)
        if not len(iu) or not len(iw):
            continue
        I, J = np.meshgrid(iu, iw, indexing="ij")
        x, y = u0 + I * STEP - pu[0], w0 + J * STEP - pw[0]
        a = (x * (pw[2] - pw[0]) - y * (pu[2] - pu[0])) / det
        b = (y * (pu[1] - pu[0]) - x * (pw[1] - pw[0])) / det
        inside = (a >= 0) & (b >= 0) & (a + b <= 1)
        if not inside.any():
            continue
        t = pt[0] + a[inside] * (pt[1] - pt[0]) + b[inside] * (pt[2] - pt[0])
        hits_key.append(np.stack([I[inside], J[inside]], 1).astype(np.int64))
        hits_t.append(t)
    key, t = np.concatenate(hits_key), np.concatenate(hits_t)
    order = np.lexsort((t, key[:, 1], key[:, 0]))
    key, t = key[order], t[order]
    start = np.flatnonzero(np.r_[True, np.any(key[1:] != key[:-1], axis=1)])
    gaps, where, odd = [], [], 0
    for s, e in zip(start, np.r_[start[1:], len(t)]):
        n = e - s
        if n % 2:
            odd += 1
            continue
        for k in range(s + 1, e - 1, 2):
            gaps.append(t[k + 1] - t[k])
            point = np.empty(3)
            point[u], point[w] = u0 + key[s, 0] * STEP, w0 + key[s, 1] * STEP
            point[axis] = 0.5 * (t[k] + t[k + 1])
            where.append(point)
    return np.array(gaps), np.array(where).reshape(-1, 3), odd, len(start)


def main() -> None:
    case = sys.argv[1]
    prob = score.load_case(case)
    for spec in sys.argv[2:]:
        name, path = spec.split("=", 1)
        d = np.load(path)
        v, f = finalize.finalize(np.asarray(d["vertices"], float), np.asarray(d["faces"], np.int64),
                                 prob.keep_shapes, prob.exclude_shapes)
        v, f = np.asarray(v, float), np.asarray(f, np.int64)
        line = [name]
        for axis in range(3):
            gaps, where, odd, rays = crossings(v, f, axis)
            area = np.histogram(gaps, BINS)[0] * STEP * STEP
            line.append(f"{'xyz'[axis]}: " + " ".join(f"<{BINS[i + 1]}:{area[i]:.1f}" for i in range(len(area)))
                        + f" (odd {odd}/{rays})")
            narrow = where[gaps < 0.333] if len(gaps) else where
            if len(narrow):
                line.append(f"    narrow<0.333 bbox {np.round(narrow.min(0), 1).tolist()} .. {np.round(narrow.max(0), 1).tolist()}")
        print("\n  ".join(line), flush=True)
    prob.cleanup()


if __name__ == "__main__":
    main()

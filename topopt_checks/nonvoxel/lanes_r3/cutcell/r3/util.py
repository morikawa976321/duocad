"""切断セルの試験で共通の部品: 面の標本点、箱・円柱の符号付き距離、読み取り(表面・深さ・外挿)。"""
from __future__ import annotations

import numpy as np

from cc import von_mises


def rect_samples(corner, e1, e2, spacing):
    """平行四辺形(corner, corner+e1, corner+e1+e2, corner+e2)の標本点(各小片の中心)と面積の重み。"""
    corner, e1, e2 = (np.asarray(a, float) for a in (corner, e1, e2))
    n1 = max(1, int(np.ceil(np.linalg.norm(e1) / spacing)))
    n2 = max(1, int(np.ceil(np.linalg.norm(e2) / spacing)))
    a = (np.arange(n1) + 0.5) / n1
    b = (np.arange(n2) + 0.5) / n2
    A, Bm = np.meshgrid(a, b, indexing="ij")
    pts = corner + A.reshape(-1, 1) * e1 + Bm.reshape(-1, 1) * e2
    area = np.linalg.norm(np.cross(e1, e2)) / (n1 * n2)
    return pts, np.full(len(pts), area)


def sample_triangles(tris, spacing):
    """三角形 (m,3,3) を細分した小三角形の重心と面積(bodyfit.verify.sample_triangles と同じ)。"""
    pts, areas = [], []
    for a, b, c in tris:
        n = max(1, int(np.ceil(max(np.linalg.norm(b - a), np.linalg.norm(c - b), np.linalg.norm(a - c)) / spacing)))
        i, j = np.meshgrid(np.arange(n), np.arange(n), indexing="ij")
        m = i + j < n
        i, j = i[m], j[m]
        up = np.c_[i + 1 / 3, j + 1 / 3]
        dn_m = i + j < n - 1
        dn = np.c_[i[dn_m] + 2 / 3, j[dn_m] + 2 / 3]
        uv = np.vstack([up, dn]) / n
        pts.append(a + uv[:, :1] * (b - a) + uv[:, 1:] * (c - a))
        areas.append(np.full(len(uv), 0.5 * np.linalg.norm(np.cross(b - a, c - a)) / n ** 2))
    return np.vstack(pts), np.concatenate(areas)


def box_phi(x, y, z, center, half, rot=None):
    """向きのある箱の符号付き距離(内側が正)。rot は 3x3(列が箱の軸)。"""
    c = np.asarray(center, float)
    p = np.stack(np.broadcast_arrays(x - c[0], y - c[1], z - c[2]), -1)
    if rot is not None:
        p = p @ np.asarray(rot, float)
    q = np.abs(p) - np.asarray(half, float)
    out = np.linalg.norm(np.maximum(q, 0.0), axis=-1) + np.minimum(q.max(axis=-1), 0.0)
    return -out


def top_area_value(values, areas, area_mm2):
    """値の大きい順に面積を足して area_mm2 に達する位置の値。"""
    o = np.argsort(values)[::-1]
    cs = np.cumsum(areas[o])
    k = int(np.searchsorted(cs, area_mm2))
    return float(values[o[min(k, len(o) - 1)]])


def readings(model, pts, inward, depths=(0.0, 0.25, 0.4, 0.5), eps=1e-5):
    """表面点 pts(内向きの単位法線 inward)の、深さごとの von Mises と、0.25/0.5 mm からの直線外挿。
    深さ 0 は材料の側へ eps だけ入れた点。戻り dict(キーは深さ、'x' が外挿)。"""
    out = {}
    for d in depths:
        s, ok = model.stress_at(pts + (max(d, eps)) * inward)
        v = von_mises(s)
        v[~ok] = np.nan
        out[d] = v
    if 0.25 in out and 0.5 in out:
        out["x"] = 2 * out[0.25] - out[0.5]
    return out

"""点と三角形の幾何(距離・巻き数・角柱判定)。すべて点の配列についてベクトル化する。"""
from __future__ import annotations

import numpy as np


def closest_on_triangle(P, a, b, c):
    """点群 P (n,3) から三角形 abc への最近点 (n,3)。Ericson の領域判定を後ろから上書きして先勝ちを再現する。"""
    ab, ac = b - a, c - a
    ap, bp, cp = P - a, P - b, P - c
    d1, d2 = ap @ ab, ap @ ac
    d3, d4 = bp @ ab, bp @ ac
    d5, d6 = cp @ ab, cp @ ac
    va, vb, vc = d3 * d6 - d5 * d4, d5 * d2 - d1 * d6, d1 * d4 - d3 * d2
    with np.errstate(divide='ignore', invalid='ignore'):
        s = va + vb + vc
        v, w = vb / s, vc / s
        Q = a + v[:, None] * ab + w[:, None] * ac
        m = (va <= 0) & ((d4 - d3) >= 0) & ((d5 - d6) >= 0)
        t = (d4 - d3) / ((d4 - d3) + (d5 - d6))
        Q[m] = b + t[m, None] * (c - b)
        m = (vb <= 0) & (d2 >= 0) & (d6 <= 0)
        t = d2 / (d2 - d6)
        Q[m] = a + t[m, None] * ac
        m = (d6 >= 0) & (d5 <= d6)
        Q[m] = c
        m = (vc <= 0) & (d1 >= 0) & (d3 <= 0)
        t = d1 / (d1 - d3)
        Q[m] = a + t[m, None] * ab
        m = (d3 >= 0) & (d4 <= d3)
        Q[m] = b
        m = (d1 <= 0) & (d2 <= 0)
        Q[m] = a
    return Q


def distance_to_triangles(P, tris):
    """点群 P から三角形群 tris (m,3,3) への最短距離 (n,)。"""
    P = np.asarray(P, float)
    best = np.full(len(P), np.inf)
    for a, b, c in tris:
        best = np.minimum(best, np.linalg.norm(P - closest_on_triangle(P, a, b, c), axis=1))
    return best


def winding_number(P, tris, chunk=4000):
    """一般化巻き数 (n,)。閉じた面の内側で ±1、外側で 0。"""
    P = np.asarray(P, float)
    out = np.empty(len(P))
    A, B, C = tris[:, 0], tris[:, 1], tris[:, 2]
    for s in range(0, len(P), chunk):
        p = P[s:s + chunk, None, :]
        a, b, c = A[None] - p, B[None] - p, C[None] - p
        la, lb, lc = (np.linalg.norm(x, axis=2) for x in (a, b, c))
        num = np.einsum('nmi,nmi->nm', a, np.cross(b, c))
        den = (la * lb * lc + np.einsum('nmi,nmi->nm', a, b) * lc + np.einsum('nmi,nmi->nm', b, c) * la
               + np.einsum('nmi,nmi->nm', c, a) * lb)
        out[s:s + chunk] = np.arctan2(num, den).sum(axis=1) / (2 * np.pi)
    return out


def in_prisms(P, tris, normals, depth, tol=1e-9):
    """三角形を外向き法線 normals の方向へ depth だけ押し出した角柱のどれかに入るか (n,) bool。"""
    P = np.asarray(P, float)
    hit = np.zeros(len(P), bool)
    for (a, b, c), n in zip(tris, normals):
        t = (P - a) @ n
        cand = (t > tol) & (t < depth)
        if not cand.any():
            continue
        q = P[cand] - t[cand, None] * n
        # 重心座標で三角形の内側か
        v0, v1, v2 = b - a, c - a, q - a
        d00, d01, d11 = v0 @ v0, v0 @ v1, v1 @ v1
        d20, d21 = v2 @ v0, v2 @ v1
        den = d00 * d11 - d01 * d01
        v = (d11 * d20 - d01 * d21) / den
        w = (d00 * d21 - d01 * d20) / den
        inside = (v >= -1e-6) & (w >= -1e-6) & (v + w <= 1 + 1e-6)
        idx = np.flatnonzero(cand)[inside]
        hit[idx] = True
    return hit

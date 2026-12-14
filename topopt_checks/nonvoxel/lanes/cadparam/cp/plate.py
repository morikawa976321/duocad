"""押し出した板のブラケット(スケッチ+押し出し+フランジ+肉抜き穴)を変数で表す CAD モデル。

形 = x-z 面の輪郭(上辺・下辺の点を区間ごとに直線で結ぶ)を y 方向へ押し出した板。
- 輪郭の縁から r の帯はフランジ: 幅 w(x)(各区切りの値を直線補間)
- その内側はウェブ: 厚さ tw
- ウェブに丸穴(中心 x, z と半径)。穴は輪郭ごと抜く
- 保持の箱との入隅に smooth-min の隅肉(半径 k)
"""
from __future__ import annotations

import numpy as np

import frame as F


def poly_sdf2(X, Z, pts):
    """x-z 面の閉じた多角形の符号付き距離(内側が負)。"""
    pts = np.asarray(pts, float)
    d2 = None
    inside = np.zeros(X.shape, bool)
    n = len(pts)
    for i in range(n):
        ax, az = pts[i]
        bx, bz = pts[i - 1]
        ex, ez = bx - ax, bz - az
        wx, wz = X - ax, Z - az
        t = np.clip((wx * ex + wz * ez) / max(ex * ex + ez * ez, 1e-12), 0, 1)
        dd = (wx - ex * t) ** 2 + (wz - ez * t) ** 2
        d2 = dd if d2 is None else np.minimum(d2, dd)
        c1 = Z >= az
        c2 = Z < bz
        c3 = ex * wz > ez * wx
        inside ^= (c1 & c2 & c3) | (~c1 & ~c2 & ~c3)
    return np.where(inside, -1.0, 1.0) * np.sqrt(d2)


def smoothstep(e0, e1, x):
    t = np.clip((x - e0) / (e1 - e0), 0, 1)
    return t * t * (3 - 2 * t)


def bracket_field(sp: F.Space, P: dict, keep_boxes=(), keepouts=(), crop=None):
    """P: xs(区切りの x)、zt / zb(上辺・下辺の z)、w(フランジ幅)、yc、r(フランジ帯の幅)、tw(ウェブ厚)、
    holes [(x, z, 半径)]、k(保持との隅肉)、x0 / x1(輪郭の両端の x。保持の中に入れる)。"""
    X, Y, Z = sp.X, sp.Y, sp.Z
    xs = np.asarray(P["xs"], float)
    zt, zb = np.asarray(P["zt"], float), np.asarray(P["zb"], float)
    top = [(P["x0"], zt[0])] + list(zip(xs, zt)) + [(P["x1"], zt[-1])]
    bot = [(P["x0"], zb[0])] + list(zip(xs, zb)) + [(P["x1"], zb[-1])]
    pts = top + bot[::-1]
    s2 = poly_sdf2(X, Z, pts)
    hw = 0.5 * np.interp(X, xs, np.asarray(P["w"], float))
    web = smoothstep(-0.5, 0.5, s2 + P["r"])          # 0: ウェブの内側 / 1: フランジ帯
    half = 0.5 * P["tw"] + (hw - 0.5 * P["tw"]) * web
    for hx, hz, hr in P.get("holes", ()):
        s2 = np.maximum(s2, -(np.hypot(X - hx, Z - hz) - hr))
    phi = np.maximum(s2, np.abs(Y - P["yc"]) - half)
    for lo, hi in keep_boxes:                         # 保持との入隅の隅肉だけを足す(保持そのものは保持が戻す)
        kb = F.box_sdf(X, Y, Z, lo, hi)
        phi = F.smin(phi, kb, P.get("k", 0.0))
    for ko in keepouts:
        phi = np.maximum(phi, -F.keepout_sdf(X, Y, Z, ko))
    return phi

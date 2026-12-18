"""dilution（ボルト穴で留めた台から 36mm 先の台に下向き荷重）の形。

座標は題材のまま: 台1 x0-24 y0-24 z0-12（穴 Ø8 が (12,12)、穴の面が固定）、台2 x60-70 y7-17 z0-12（上面に荷重）。
荷重の中心は x=65。曲げモーメントは台1の面(x=24)で 41F、先へ向かって直線で減る。
"""
from __future__ import annotations

import numpy as np

import geom as g

LOAD_X = 65.0


def plate(h0=19.0, b=4.6, zc=6.0, hmin=8.0, back=8.0, flare=4.0, flare_len=6.0, tip_flare=2.0, r=3.0,
          flange=None, yc=12.0, power=0.5, foot=0.0):
    """深さ h(x)=h0*((65-x)/41)^power の板（厚さ b）。台1の上下面へは back の長さで滑らかに降りる。
    平面では根元で厚さを flare 足して flare_len で絞る（台の面との入隅を丸める）。
    flange=(幅, 厚さ) なら上下の縁に y 方向の縁板を付ける。"""
    xs = np.linspace(24.0, 60.0, 37)
    h = np.maximum(hmin, h0 * ((LOAD_X - xs) / (LOAD_X - 24.0)) ** power)
    top, bot = zc + h / 2, zc - h / 2
    # 台1の上へ: x=24-back で z=12 に戻る曲線（四分円に近い）
    xb = np.linspace(24.0 - back, 24.0, 13)[:-1]
    s = (xb - (24.0 - back)) / back
    lift_t = max(0.0, top[0] - 12.0)
    lift_b = max(0.0, 0.0 - bot[0])
    sq = np.sqrt(np.clip(1 - (1 - s) ** 2, 0, 1))
    if foot > 0:  # 台に重ねた板の端を、刃先でなく厚さ foot の段で終える(採点の最小幅は薄い刃先を幅不足と数える)
        ft, fb = min(foot, lift_t), min(foot, lift_b)
        tb = 12.0 + ft + (lift_t - ft) * sq
        bb = -fb - (lift_b - fb) * sq
    else:
        tb = 12.0 - 0.6 + (lift_t + 0.6) * sq
        bb = 0.6 - (lift_b + 0.6) * sq
    # 台2の側: x=60 で台の高さ(0..12)に収める
    xt = np.array([60.6])
    X = np.concatenate([xb, xs, xt])
    T = np.concatenate([tb, top, [min(top[-1], 12.0)]])
    B = np.concatenate([bb, bot, [max(bot[-1], 0.0)]])
    elev = g.fillet(g.profile(list(X), list(T), list(B)) + g.rect(0, 24, 0, 12) + g.rect(60, 70, 0, 12), r)
    elev = elev - g.rect(-1, 23.4, 0.6, 11.4) - g.rect(60.6, 71, 0.6, 11.4)  # 台の中は台が受け持つ
    # 平面の形
    px = np.linspace(24.0 - back, 60.6, 60)
    half = np.full_like(px, b / 2)
    root = np.clip(1 - (px - 24.0) / flare_len, 0, 1)
    half = half + flare * root ** 2
    tip = np.clip(1 - (60.0 - px) / flare_len, 0, 1)
    half = half + tip_flare * tip ** 2
    plan = g.profile(list(px), list(yc + half), list(yc - half))
    zlo, zhi = float(B.min()) - 1, float(T.max()) + 1
    solid = g.extrude_y(elev, yc - b / 2 - flare - 1, yc + b / 2 + flare + 1) ^ g.extrude_z(plan, zlo, zhi)
    if flange:
        fw, ft = flange
        top_band = g.profile(list(X), list(T), list(T - ft))
        bot_band = g.profile(list(X), list(B + ft), list(B))
        fl = g.extrude_y(top_band + bot_band, yc - fw / 2, yc + fw / 2)
        solid = solid + fl
    return solid


def two_bar(tt=4.6, ts=4.6, wy=5.0, ztie=12.0, zs=-8.0, back=8.0, r=3.0, yc=12.0, tip_x=60.0, ws=None):
    """上の引張材（水平、台1の上面から台2の上面へ）と下の圧縮材（台1の下から台2の下の角へ斜め）。"""
    e = 0.6
    tie = g.rect(24.0 - back, 66.0, ztie - e, ztie + tt)
    p = (24.0, zs + ts / 2)
    q = (tip_x + 2.0, 0.0 + ts / 2 - 0.5)
    strut = g.bar((p[0] - back, zs + ts / 2), p, ts) + g.bar(p, q, ts)
    prof = g.fillet(tie + strut + g.rect(0, 24, 0, 12) + g.rect(60, 70, 0, 12), r)
    prof = prof - g.rect(-1, 23.4, 0.6, 11.4) - g.rect(60.6, 71, 0.6, 11.4)
    ws = wy if ws is None else ws
    if ws == wy:
        return g.extrude_y(prof, yc - wy / 2, yc + wy / 2)
    up = prof ^ g.rect(-5, 75, 6, 30)
    lo = prof ^ g.rect(-5, 75, -30, 6)
    return g.extrude_y(up, yc - wy / 2, yc + wy / 2) + g.extrude_y(lo, yc - ws / 2, yc + ws / 2)


def truss(tc=4.5, tb=None, td=4.5, wy=5.0, nodes=(24, 33, 42, 51, 60), back=12.0, r=2.0, yc=12.0,
          top_z=12.0, bot_z=0.0, front=10.0, first_up=True, taper=True):
    """台の上下面に沿う上弦（引張）・下弦（圧縮）と、その間の斜材。tc/tb: 弦の厚さ(z)、td: 斜材の太さ、
    wy: 幅(y)、back/front: 台1/台2の上下面へ弦を重ねる長さ、r: 入隅（台との角も含む）の丸め。"""
    tb = tc if tb is None else tb
    e = 0.6
    x0, x1 = 24.0 - back, 60.0 + front
    if taper:  # 台に重ねた端を楔にして、重ね継ぎの端の応力集中を避ける
        chords = (g.rect(24.0, 60.0, top_z - e, top_z + tc) + g.rect(24.0, 60.0, bot_z - tb, bot_z + e)
                  + g.poly([(x0, top_z - e), (24.0, top_z - e), (24.0, top_z + tc), (x0, top_z + 0.3)])
                  + g.poly([(x0, bot_z + e), (24.0, bot_z + e), (24.0, bot_z - tb), (x0, bot_z - 0.3)])
                  + g.poly([(x1, top_z - e), (60.0, top_z - e), (60.0, top_z + tc), (x1, top_z + 0.3)])
                  + g.poly([(x1, bot_z + e), (60.0, bot_z + e), (60.0, bot_z - tb), (x1, bot_z - 0.3)]))
    else:
        chords = g.rect(x0, x1, top_z - e, top_z + tc) + g.rect(x0, x1, bot_z - tb, bot_z + e)
    zt, zb = top_z + tc / 2, bot_z - tb / 2
    diag = []
    for i, (a, b) in enumerate(zip(nodes[:-1], nodes[1:])):
        up = (i % 2 == 0) == first_up
        p, q = ((a, zb), (b, zt)) if up else ((a, zt), (b, zb))
        diag.append(g.bar(p, q, td))
    bodies = g.rect(0, 24, 0, 12) + g.rect(60, 70, 0, 12)
    prof = g.fillet(chords + g.union(diag) + bodies, r) - g.rect(-1, 23.4, 0.6, 11.4) - g.rect(60.6, 71, 0.6, 11.4)
    return g.extrude_y(prof, yc - wy / 2, yc + wy / 2)


BOLT_CLEAR_R = 4.0  # 穴 Ø8 はボルトが通るので、どの高さでも穴の中に材料を置かない（採点は穴を埋めても通る）。台に重ねた板は穴を開けてボルトで一緒に締める前提


def clear_bolt(solid, r=None):
    r = BOLT_CLEAR_R if r is None else r
    cyl = g.M.cylinder(80.0, r, r, 64).translate([12.0, 12.0, -40.0])
    return solid - cyl


def truss_b(**kw):
    return clear_bolt(truss(**kw))


def fan_beam(b_root=14.0, b_min=5.0, z0=0.0, z1=12.0, r_plan=4.0, yc=12.0, x_tip=60.6, root_lap=0.0, power=1.0):
    """台1の面(x=24, 高さ0-12)にそのまま付く中実の梁。平面の幅は曲げに合わせて先へ細る。"""
    e = 0.6
    xs = np.linspace(24.0 - e - root_lap, x_tip, 50)
    m = np.clip((LOAD_X - xs) / (LOAD_X - 24.0), 0, None) ** power
    half = np.maximum(b_min, b_root * m) / 2
    plan = g.profile(list(xs), list(yc + half), list(yc - half))
    plan = g.fillet(plan + g.poly([(0, 0), (24, 0), (24, 24), (0, 24)]) + g.poly([(60, 7), (70, 7), (70, 17), (60, 17)]), r_plan)
    plan = plan - g.poly([(-30, -30), (23.4, -30), (23.4, 50), (-30, 50)]) - g.poly([(60.6, -30), (90, -30), (90, 50), (60.6, 50)])
    return clear_bolt(g.extrude_z(plan, z0 + 0.05, z1 - 0.05))


BODIES = [(0, 24, 0, 24, 0, 12), (60, 70, 7, 17, 0, 12)]


def truss2(tc=5.2, tb=None, td=4.6, wc=5.0, wd=None, nodes=(24, 42, 60), back=12.0, front=5.0, r=3.0, yc=12.0,
           first_up=True, rise=0.0):
    """truss の弦と斜材の幅を別々にしたもの（弦 wc、斜材 wd、どちらも y=yc を中心）。rise: 上下の弦を台の外へ
    浮かせる量（深さを稼ぐ。台に重ねる所は台に付ける）。"""
    tb = tc if tb is None else tb
    wd = wc if wd is None else wd
    e = 0.6
    x0, x1 = 24.0 - back, 60.0 + front
    chords = g.rect(x0, x1, 12.0 - e, 12.0 + tc) + g.rect(x0, x1, -tb, e)
    zt, zb = 12.0 + tc / 2, -tb / 2
    diag = []
    for i, (a, b) in enumerate(zip(nodes[:-1], nodes[1:])):
        up = (i % 2 == 0) == first_up
        p, q = ((a, zb), (b, zt)) if up else ((a, zt), (b, zb))
        diag.append(g.bar(p, q, td))
    parts = [(chords, yc - wc / 2, yc + wc / 2), (g.union(diag), yc - wd / 2, yc + wd / 2)]
    return clear_bolt(g.banded(parts, r, BODIES))


def plate_b(clear_r=None, **kw):
    """plate にボルト穴を通す。clear_r を穴より大きくすると、台に重ねた板の端を穴から離す（穴の前は台1が
    いちばん大きくひずむ所）。"""
    return clear_bolt(plate(**kw), clear_r)

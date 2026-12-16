"""dilution の手設計(3回目)。台1の +y 側の側面に側板を回して、台2へ曲がった腕で結ぶ形(levelset 1回目の形を読んで描き直したもの)。

座標: 台1 x0-24 y0-24 z0-12(穴 Ø8 が (12,12))、台2 x60-70 y7-17 z0-12(上面に荷重)。
側板: y=24 の面に沿う厚さ tg の板(x=xa..xp、z=-a0..12+a1)。腕: 側板から台2の左の面 (60, 12) へ向かう平面で曲がった帯。
平面形(x-y)を z 方向へ押し出したものと、立面(x-z)を y 方向へ押し出したものの共通部分。
"""
from __future__ import annotations

import numpy as np

import geom as g

E = 0.6


def arm(tg=5.0, xa=2.0, xp=22.0, a0=3.0, a1=4.0, w0=8.0, w1=4.5, yc0=None, zt0=0.3, zt1=11.7, hs=None, r=3.0,
        mid=0.0, ztip_lo=None, both=False, y_lap=None):
    yc0 = 24.0 + tg / 2 if yc0 is None else yc0
    # 平面
    pts_top, pts_bot = [], []
    n = 24
    for i in range(n + 1):
        s = i / n
        x = xp - 2.0 + s * (60.6 - (xp - 2.0))
        # 腕の中心線: 側板の外側 yc0 から台2の中心 12 へ(S 字: smoothstep)
        t = s * s * (3 - 2 * s)
        yc = yc0 + (12.0 - yc0) * t
        w = (w0 + (w1 - w0) * s) / 2
        pts_top.append((x, yc + w)); pts_bot.append((x, yc - w))
    arm_plan = g.poly(pts_top + pts_bot[::-1])
    y_in = 24.0 - E if y_lap is None else y_lap  # y_lap を与えると台1の上下面の縁(y>20.5)へ重ねる(座面 r=8 の外)
    plate = g.poly([(xa, y_in), (xp, y_in), (xp, 24.0 + tg), (xa, 24.0 + tg)])
    bodies = g.poly([(0, 0), (24, 0), (24, 24), (0, 24)]) + g.poly([(60, 7), (70, 7), (70, 17), (60, 17)])
    plan = g.fillet(arm_plan + plate + bodies, r)
    if y_lap is None:
        plan = plan - g.poly([(-30, -30), (24.5, -30), (24.5, 23.4), (-30, 23.4)])  # 台1の中は台が受け持つ
    else:  # 重ねる縁より内側(y<y_lap)は台1と無関係。台1の外形(x<24, y<y_lap)だけ除く
        plan = plan - g.poly([(-30, -30), (24.5, -30), (24.5, y_lap - 0.01), (-30, y_lap - 0.01)])
    plan = plan - g.poly([(60.6, -30), (90, -30), (90, 50), (60.6, 50)])
    zlo, zhi = -a0 - 1, 12 + a1 + 1
    plan_s = g.extrude_z(plan, zlo, zhi)
    # 立面
    el = g.poly([(xa, -a0), (xp, -a0), (60.6, zt0), (60.6, zt1), (xp, 12.0 + a1), (xa, 12.0 + a1)])
    el_s = g.extrude_y(el, -5.0, 45.0)
    s = plan_s ^ el_s
    if both:  # y=0 側にも同じ側板と腕(y 反転)
        m = s.mirror([0, 1, 0]).translate([0, 24.0, 0])
        s = s + m
    return s


def deep_bar(w0=24.0, w1=8.0, p_w=1.0, a0=5.0, a1=5.0, a0t=None, a1t=None, zt0=0.3, zt1=11.7, p_h=1.0, x_tip=60.6,
             r=3.0, yc=12.0, root_flare=8.0, lap=0.0, lap_t=3.0, lap_mid=0.0, lap_mid_t=None, cp_x=None, cp_t=3.0, cp_r=8.6):
    """台1の +x 面(x=24)から台2へ、y 中央の深い梁。平面の幅は w0→w1(s^p_w)、立面は台の上下へ a0/a1 だけ張り出した所から
    台2の高さ(zt0..zt1)へ絞る。root_flare は根元の幅が w0 になる長さ。lap>0 なら台1の上下面の x=24-lap..24 に厚さ lap_t の板を重ねる
    (座面 r=8 の外=y 方向の縁だけ。穴の周りは空ける)。"""
    n = 30
    xs = np.linspace(23.4, x_tip, n + 1)
    s = (xs - 24.0) / (x_tip - 24.0)
    s = np.clip(s, 0, 1)
    half = (w1 + (w0 - w1) * (1 - s) ** p_w) / 2
    plan = g.poly(list(zip(xs, yc + half)) + list(zip(xs[::-1], yc - half[::-1])))
    bodies = g.poly([(0, 0), (24, 0), (24, 24), (0, 24)]) + g.poly([(60, 7), (70, 7), (70, 17), (60, 17)])
    plan = g.fillet(plan + bodies, r)
    plan = plan - g.poly([(-30, -30), (23.4, -30), (23.4, 60), (-30, 60)]) - g.poly([(60.6, -30), (90, -30), (90, 60), (60.6, 60)])
    a0t = zt0 if a0t is None else a0t
    a1t = zt1 if a1t is None else a1t
    plan_s = g.extrude_z(plan, -a0 - 1, 12 + a1 + 1)
    top = [(x, a1t + ((12 + a1) - a1t) * (1 - si) ** p_h) for x, si in zip(xs, s)]
    bot = [(x, a0t + ((-a0) - a0t) * (1 - si) ** p_h) for x, si in zip(xs, s)]
    el = g.profile(list(xs), [t for _, t in top], [b for _, b in bot])
    out = plan_s ^ g.extrude_y(el, -5.0, 45.0)
    if lap > 0:
        # 台1の上下面の縁(穴の座面 r=8 の外: y<4 か y>20)に lap の長さ・lap_t の厚さで重ねる
        e = 0.0
        for z0, z1 in ((12.0 - 0.5, 12.0 + lap_t), (-lap_t, 0.5)):
            for y0, y1 in ((20.6, 24.0), (0.0, 3.4)):
                out = out + g.box(24.0 - lap, 24.0 + 1.0, y0, y1, z0, z1)
    if lap_mid > 0:
        # 座面 r=8 の外にある x>=20.6 の帯を、台1の全幅(y 0..24)で上下面に重ねる
        tm = lap_t if lap_mid_t is None else lap_mid_t
        for z0, z1 in ((12.0 - 0.5, 12.0 + tm), (-tm, 0.5)):
            out = out + g.box(24.0 - lap_mid, 24.0 + 1.0, 0.0, 24.0, z0, z1)
    if cp_x is not None:
        # 台1の上下面を、ボルト座面の円(半径 cp_r)を避けて x>=cp_x から台の端まで板で覆う
        cyl = g.M.cylinder(80.0, cp_r, cp_r, 64).translate([12.0, 12.0, -40.0])
        for z0, z1 in ((12.0 - 0.5, 12.0 + cp_t), (-cp_t, 0.5)):
            out = out + (g.box(cp_x, 25.0, 0.0, 24.0, z0, z1) - cyl)
    return out

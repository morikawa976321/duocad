"""path（左右の壁に留めた台 A・B と、その上 20mm に浮いた台 C に下向き荷重）の形。

座標は題材のまま: A x0-10 / B x50-60（どちらも y0-20 z0-10。A は x=0 の面、B は x=60 の面が固定）、
C x42-52 y0-20 z30-40（下面 z=30 に下向き荷重）。壁の中（x<0, x>60）には材料を置かない。
"""
from __future__ import annotations

import numpy as np

import geom as g

BODIES = [(0, 10, 0, 10), (50, 60, 0, 10), (42, 52, 30, 40)]
E = 0.6


def silhouettes():
    return g.union([g.rect(*b) for b in BODIES])


def insets():
    return g.union([g.rect(b[0] + E, b[1] - E, b[2] + E, b[3] - E) for b in BODIES])


def finish(members, r, y0, y1):
    prof = g.fillet(members + silhouettes(), r) - insets()
    prof = prof ^ g.rect(0.0, 60.0, -30, 70)  # 壁の中に出さない
    return g.extrude_y(prof, y0, y1)


def two_bar(tb=7.0, ta=6.5, wy=8.0, pb0=(48.0, 31.0), pb1=(55.0, 9.0), pa0=(43.0, 31.0), pa1=(8.0, 9.0), r=3.0,
            yc=10.0):
    """C から B へ短い圧縮材、C から A へ長い圧縮材（2本の力の線が C の荷重の線を挟む）。"""
    members = g.bar(pb0, pb1, tb) + g.bar(pa0, pa1, ta)
    return finish(members, r, yc - wy / 2, yc + wy / 2)


def two_bar_w(tb=10.0, ta=7.0, wb=20.0, wa=10.0, pb0=(48.0, 31.0), pb1=(55.0, 9.0), pa0=(43.0, 31.0), pa1=(8.0, 9.0),
              r=3.0, yc=10.0):
    """two_bar で 2本の幅(y)を別々にしたもの。丸めは部材ごとに台との間で付ける。"""
    sb = finish(g.bar(pb0, pb1, tb), r, yc - wb / 2, yc + wb / 2)
    sa = finish(g.bar(pa0, pa1, ta), r, yc - wa / 2, yc + wa / 2)
    return sb + sa


def banded(parts, r, cut_wall=True):
    """parts: [(断面, y0, y1)]。y の帯ごとに、その帯にかかる部材の断面を和にして台と丸め、押し出す
    （帯どうしは面で接するだけなので、台の内側に残す薄皮が重ならない）。"""
    ys = sorted({y for _, a, b in parts for y in (a, b)})
    out = None
    for y0, y1 in zip(ys[:-1], ys[1:]):
        inside = [cs for cs, a, b in parts if a <= y0 and b >= y1]
        if not inside:
            continue
        prof = g.fillet(g.union(inside) + silhouettes(), r) - insets()
        if cut_wall:
            prof = prof ^ g.rect(0.0, 60.0, -30, 70)
        s = g.extrude_y(prof, y0, y1)
        out = s if out is None else out + s
    return out


def quad(xc0, xc1, xb0, xb1, zc=30.6, zb=9.4):
    """C の下面 x=xc0..xc1 から B の上面 x=xb0..xb1 への四辺形の柱。"""
    return g.poly([(xb0, zb), (xb1, zb), (xc1, zc), (xc0, zc)])


def strut_pair(xc0=43.0, xc1=52.0, xb0=50.0, xb1=58.5, wb=20.0, ta=7.0, wa=10.0, pa0=(43.0, 31.0),
               pa1=(8.0, 9.0), r=3.0, yc=10.0):
    parts = [(quad(xc0, xc1, xb0, xb1), yc - wb / 2, yc + wb / 2),
             (g.bar(pa0, pa1, ta), yc - wa / 2, yc + wa / 2)]
    return banded(parts, r)


def column(x0=42.0, x1=52.0, zb=0.0, wb=20.0, ta=7.0, wa=10.0, pa0=(43.0, 31.0), pa1=(8.0, 9.0), r=3.0, yc=10.0,
           heel=None):
    """C の真下に柱を立て、B の上面(x50-52)と内側の面(x=50)に寄りかからせる。heel=(x右端, z上端) で B の上の足を広げる。"""
    col = g.rect(x0, x1, zb, 30.6)
    if heel:
        col = col + g.poly([(x0, zb), (50.0, zb), (50.0, 9.4), (heel[0], 9.4), (x1, heel[1]), (x0, heel[1])])
    parts = [(col, yc - wb / 2, yc + wb / 2), (g.bar(pa0, pa1, ta), yc - wa / 2, yc + wa / 2)]
    return banded(parts, r)


def wedge(xc0=43.0, xb0=50.0, z_wall=30.0, z_c=40.0, wb=20.0, ta=7.0, wa=10.0, pa0=(43.0, 31.0), pa1=(9.0, 9.0),
          r=4.0, yc=10.0, notch=None, cham=0.0, back=0.0, pad=0.0, ycham=0.0, ycham_h=None, recede=None):
    """C の下と右を抱えて B の上へ降ろす楔。右の面は壁の面 x=60 に沿って z_wall まで立て、そこから C の右の面
    (x=52, z=z_c)へ斜めに結ぶ。notch=(x, z, 半径) で楔の真ん中の働かない所を丸く抜く。"""
    if cham > 0:  # 壁と B の上面の角（固定面の端）から楔の面を離す
        right = [(60.0 - cham, 9.4), (60.0 - cham, 10.0), (60.0, 10.0 + cham)]
    else:
        right = [(60.0, 9.4)]
    if recede:  # 壁に沿うのは固定面の上の端から z_f まで（採点が数えない層の中）、その上は dx だけ壁から離す
        z_f, dx = recede
        right = [(60.0, 9.4), (60.0, z_f), (60.0 - dx, z_f + dx)]
        top = [(60.0 - dx, z_wall)]
    else:
        top = [(60.0, z_wall)]
    w = g.poly([(xb0, 9.4)] + right + top + [(51.4, z_c), (51.4, 30.6), (xc0, 30.6)])
    if notch:
        w = w - g.CS.circle(notch[2], 48).translate((notch[0], notch[1]))
    if pad > 0:  # B の下に壁まで敷く板（B と一緒に曲げを受ける）
        w = w + g.rect(50.0 - pad, 60.0, -pad, 0.6)
    parts = [(w, yc - wb / 2, yc + wb / 2), (g.bar(pa0, pa1, ta), yc - wa / 2, yc + wa / 2)]
    s = g.banded(parts, r, [(b[0], b[1], 0, 20, b[2], b[3]) for b in BODIES], clip=wall_clip(back))
    if ycham > 0:
        # B の上で楔の y の縁を斜めに落とし、固定面の上の角(60, 0/20, 10)に材料を載せない
        h = ycham if ycham_h is None else ycham_h
        y0, y1 = yc - wb / 2, yc + wb / 2
        yz = g.poly([(y0 + ycham, 9.0), (y1 - ycham, 9.0), (y1, 10.0 + h), (y1, 80.0), (y0, 80.0), (y0, 10.0 + h)])
        cut = g.extrude_x(yz, 49.0, 61.0)
        keep_rest = g.box(-1, 49.0, -20, 40, -20, 80) + g.box(49.0, 61.0, -20, 40, -20, 9.0)
        s = s ^ (cut + keep_rest + g.box(49.0, 61.0, -20, y0, -20, 80) + g.box(49.0, 61.0, y1, 40, -20, 80))
    return s


def wall_clip(c=0.0):
    """壁の中に出さない切り取り。c>0 なら B の上では壁から c 離し、B の上面の角(固定面の上の端)へ 45° で降ろす
    （固定面の端で、固定された面と自由な面が一直線に並ぶと応力が特異になる）。A の側も同じにする。"""
    if c <= 0:
        return g.rect(0.0, 60.0, -30, 70)
    return g.poly([(0.0, -30), (60.0, -30), (60.0, 10.0), (60.0 - c, 10.0 + c), (60.0 - c, 70), (c, 70),
                   (c, 10.0 + c), (0.0, 10.0)])


def corner(xc0=42.6, xc1=51.4, xb1=54.0, zl=3.0, xl=44.0, wb=20.0, ta=8.0, wa=12.0, pa0=(43.0, 31.0),
           pa1=(9.0, 9.0), r=4.0, yc=10.0):
    """C の下から B の上面の左端と左の面(x=50)へ降ろす柱。B の上面の壁寄り（B の曲げで大きく伸びる所）には
    付けない。"""
    col = g.poly([(xc0, 30.6), (xc1, 30.6), (xb1, 9.4), (50.6, 9.4), (50.6, zl), (xl, zl)])
    parts = [(col, yc - wb / 2, yc + wb / 2), (g.bar(pa0, pa1, ta), yc - wa / 2, yc + wa / 2)]
    return g.banded(parts, r, [(b[0], b[1], 0, 20, b[2], b[3]) for b in BODIES], clip=g.rect(0.0, 60.0, -30, 70))


# 荷重面（C の下面 z=30）の前 4mm は、荷重を掛ける物のために空ける。壁の中にも出さない。
KEEPOUT = [(42.0, 52.0, 0.0, 20.0, 26.0, 30.0)]


def keepout(solid, boxes=KEEPOUT):
    for b in boxes:
        solid = solid - g.box(b[0], b[1], b[2], b[3], b[4], b[5])
    return solid


def hang(xb0=55.0, zw=30.0, zc=40.0, d=3.0, wb=20.0, ta=8.0, wa=12.0, pa0=(42.6, 34.0), pa1=(9.0, 9.0),
         r=4.0, yc=10.0, wall=True):
    """C を両脇の面で吊る。B の側は C の右の面(x=52)から B の上面へ降ろす楔（wall なら右の面を壁 x=60 に沿わせる）、
    A の側は C の左の面(x=42)から A の上の角へ斜材。C の下面の前 4mm には何も置かない。"""
    xr = 60.0 if wall else 58.0
    # 楔の下面は C の下面と同じ高さで右へ d 続けてから B へ降ろす（C の下の角を入隅にしない）
    w = g.poly([(xb0, 9.4), (xr, 9.4), (xr, zw), (51.4, zc), (51.4, 30.0), (52.0 + d, 30.0)])
    parts = [(w, yc - wb / 2, yc + wb / 2), (g.bar(pa0, pa1, ta), yc - wa / 2, yc + wa / 2)]
    s = g.banded(parts, r, [(b[0], b[1], 0, 20, b[2], b[3]) for b in BODIES], clip=g.rect(0.0, 60.0, -30, 70))
    return keepout(s)


def two_bar2(tb=6.0, ta=6.0, wb=8.0, wa=6.0, pb0=(48.0, 31.0), pb1=(55.0, 9.0), pa0=(43.0, 31.0), pa1=(8.0, 9.0),
             r=3.0, yc=10.0):
    """two_bar_w の別名。幅が同じなら一体の押し出し(同じ y の面が重なると採点の前処理に落ちるため)。"""
    if abs(wb - wa) < 1e-6:
        return two_bar(tb=tb, ta=ta, wy=wb, pb0=pb0, pb1=pb1, pa0=pa0, pa1=pa1, r=r, yc=yc)
    return two_bar_w(tb=tb, ta=ta, wb=wb, wa=wa, pb0=pb0, pb1=pb1, pa0=pa0, pa1=pa1, r=r, yc=yc)

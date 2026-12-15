"""題材ごとの骨組みの型(どこに節点を置き、どれをつなぐか)と逃げ。

逃げは採点が禁じていない所も、物として成り立たせるために自分で課している(REPORT.md「自分で課した制約」):
- dilution: ボルト穴とその座面(穴の半径の 2 倍、上下とも)は空ける。荷重面(台2の上面)の上は空ける。
- path: 固定面の平面(x=0 / x=60)の向こうは壁なので置かない。荷重面(C の下面)の前 4 mm は空ける。
"""
from __future__ import annotations

from frame import Frame

DILUTION_KEEPOUTS = [
    ("cylz", 12.0, 12.0, 8.0),                       # ボルト穴(r=4)と座面(r=8)。保持の中は保持が戻す
    ("box", (59.0, 6.0, 12.0), (71.0, 18.0, 30.0)),   # 荷重面(台2の上面 z=12)の上
]
# 台1の上下面に材料を付けない(穴の周りのひずみをそのまま受けて最大になる)。台1へは側面だけで付ける
DILUTION_SIDE_ONLY = [("box", (-20.0, -20.0, 12.0), (24.0, 44.0, 40.0)), ("box", (-20.0, -20.0, -40.0), (24.0, 44.0, 0.0))]
PATH_KEEPOUTS = [
    ("half", 0, 0.0, -1.0),                           # x<0(A の固定面の壁)
    ("half", 0, 60.0, 1.0),                           # x>60(B の固定面の壁)
    ("box", (41.0, -1.0, 26.0), (51.0, 21.0, 30.0)),  # 荷重面(C の下面 z=30, x 42..50)の前 4 mm
]


def dilution_cheek(p: dict, d0=5.0, b=4.5, t=4.5, cheek=(4.0, 26.0, -4.0, 16.0), side_only=True):
    """台1の両側面(y=0 / y=24)に頬板を貼り、そこから台2(y 7..17)へ左右 2 面のトラスで渡す。y=12 で鏡映。

    cheek = (x0, x1, z0, z1): 頬板の範囲。上弦は頬板の上端、下弦は下端から出る。
    """
    x0, x1, z0, z1 = cheek
    yc = -t / 2
    n = dict(Rt=(x1 - 3.0, yc, z1 - d0 / 2), Rb=(x1 - 3.0, yc, z0 + d0 / 2), Tt=(64.0, 9.5, 9.0), Tb=(64.0, 9.5, 3.0),
             Mb=(44.0, 3.0, z0 / 2))
    n.update(p)
    s = [["Rt", "Tt"], ["Rb", "Mb"], ["Mb", "Tb"], ["Rt", "Mb"]]
    return Frame(n, [[a, c, d0, b] for a, c in s], panels=[((x0, -t, z0), (x1, 0.0, z1))], fillet=2.0,
                 keepouts=list(DILUTION_KEEPOUTS) + (DILUTION_SIDE_ONLY if side_only else []), mirror_y=12.0)


def path_frame(p: dict, d0=8.0, b=8.0, yc=10.0):
    """C を B へ柱で下ろし、A へは斜めの腕でつなぐ。"""
    n = dict(Ai=(6.0, yc, 6.0), Ci=(47.0, yc, 35.0), Cb=(51.0, yc, 33.0), Bi=(55.0, yc, 6.0))
    n.update(p)
    s = [["Ai", "Ci"], ["Cb", "Bi"]]
    return Frame(n, [[a, c, d0, b] for a, c in s], fillet=2.0, keepouts=list(PATH_KEEPOUTS))

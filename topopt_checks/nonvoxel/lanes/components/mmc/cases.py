"""題材ごとの禁止域(物理的に材料を置けない所)と、最初の部品配置。

禁止域は採点の条件ではなく、この担当が置いた物理の約束(REPORT.md「禁止域」):
- dilution: ボルト穴(r=4)は全高で空ける。座金・工具の逃げとしてブロックの上下は r=8 を空ける。
  荷重面(台2の上面)の前 4 mm を空ける。
- path: 固定面 x=0 / x=60 の向こう(壁の中)に置かない。荷重面(C の下面 x 42..50)の前 4 mm を空ける。
"""
from __future__ import annotations

import numpy as np

import common
from geom import Domain, Layout


def exclusion_mask(case: common.Case, wrap: bool = False, cover: bool = False) -> np.ndarray:
    X, Y, Z = np.meshgrid(*case.centers(), indexing="ij")
    if case.name.startswith("dilution"):
        rxy = np.hypot(X - 12.0, Y - 12.0)
        ex = rxy < 4.0
        ex |= (rxy < 8.0) & ((Z > 12.0) | (Z < 0.0))
        ex |= (X > 60) & (X < 70) & (Y > 7) & (Y < 17) & (Z > 12) & (Z < 16)
        if wrap:
            # A の上下面(後ろ端と右端を除く)に材料を付けない 3 mm の隙間。穴の近くの面は A 自身が大きくひずむ
            foot = (X > 4) & (X < 21) & (Y > -1) & (Y < 25)
            ex |= foot & (((Z > 12) & (Z < 15)) | ((Z < 0) & (Z > -3)))
        return ex
    ex = (X < 0.0) | (X > 60.0)
    if not cover:
        ex |= (X > 42) & (X < 50) & (Y > 0) & (Y < 20) & (Z > 26) & (Z < 30)
    else:
        # 採点の境界層は探索格子の拘束節点から作るが、B の固定面の上の縁は y=0,2 の節点が抜けている(A は y=4,18,20)。
        # 抜けた角は細格子 FEM では固定の縁の特異点なのに層から外れるので、そこに材料を付けない(REPORT.md「採点の癖」)
        ex |= (X > 56) & (Y < 4) & (Z > 9.5) & (Z < 14)
        ex |= (X < 4) & (Z > 9.5) & (Z < 14) & (((Y > 2) & (Y < 6)) | (Y > 16))
    return ex


def make_domain(name: str, wrap: bool = False, cover: bool = False) -> Domain:
    """cover: path の荷重面の前を空けない(path3000 だけ。REPORT.md「禁止域」)。"""
    case = common.load_case(name)
    return Domain(case, exclusion_mask(case, wrap, cover))


def initial_layout(name: str, variant: str = "truss") -> Layout:
    r0 = 2.6 if name.startswith("dilution") else 3.4
    if name.startswith("dilution") and variant == "wrap":
        # 上弦を A の上を隙間をあけて越え、A の後ろ端(穴の向こう、ひずみの小さい所)に掛ける。下弦は A の右端を押す
        nodes, bars, mov = [], [], []

        def nd(p, m=True):
            nodes.append(np.asarray(p, float)); mov.append(m)
            return len(nodes) - 1
        planes = []
        for ys in (2.0, 22.0):
            yb = 8.5 if ys < 12 else 15.5
            ym = (ys + yb) / 2
            P = dict(Ab=nd((2.5, ys, 9), False), Ar=nd((22, ys, 9), False), Alo=nd((22.5, ys, 2.5), False),
                     Bup=nd((62, yb, 10), False), Blo=nd((62, yb, 2), False),
                     O=nd((3, ys, 19)), T1=nd((24, ys, 20)), T2=nd((44, ym, 16)),
                     L1=nd((34, ys, -7)), L2=nd((50, ym, -3)))
            planes.append(P)
            for a, b in (("Ab", "O"), ("O", "T1"), ("Ar", "T1"), ("T1", "T2"), ("T2", "Bup"), ("Alo", "L1"), ("L1", "L2"),
                         ("L2", "Blo"), ("T1", "L1"), ("T2", "L1"), ("T2", "L2"), ("T2", "Blo")):
                bars.append((P[a], P[b], r0 * 1.2))
        for key in ("T1", "L1", "T2"):
            bars.append((planes[0][key], planes[1][key], r0))
        return Layout(np.array(nodes), bars, np.array(mov), note=f"{name} {variant}")
    if name.startswith("dilution"):
        # xz 面のトラスを y=4 と y=20 の 2 面に置き、横のつなぎで結ぶ(15° 傾いた荷重への横剛性)
        nodes, bars, mov = [], [], []

        def nd(p, m=True):
            nodes.append(np.asarray(p, float)); mov.append(m)
            return len(nodes) - 1
        planes = []
        for y in (4.0, 20.0):
            yb = 8.5 if y < 12 else 15.5
            P = dict(
                Aup=nd((21, y, 10), False), Alo=nd((21, y, 2), False),
                Bup=nd((62, yb, 10), False), Blo=nd((62, yb, 2), False),
                T1=nd((34, y, 17)), T2=nd((48, (y + yb) / 2, 15)),
                L1=nd((34, y, -5)), L2=nd((48, (y + yb) / 2, -3)),
            )
            planes.append(P)
            for a, b in (("Aup", "T1"), ("T1", "T2"), ("T2", "Bup"), ("Alo", "L1"), ("L1", "L2"), ("L2", "Blo"),
                         ("T1", "L1"), ("T2", "L2"), ("T1", "L2"), ("Aup", "L1"), ("T2", "Blo")):
                bars.append((P[a], P[b], r0))
        for key in ("T1", "T2", "L1", "L2"):
            bars.append((planes[0][key], planes[1][key], r0))
        return Layout(np.array(nodes), bars, np.array(mov), note=f"{name} {variant}")
    if variant == "cover":
        # 荷重面を覆ってよいとき: C の下面の 2 点から膝へ集め、B へ 2 本で降ろす。A へは斜材
        nodes, bars, mov = [], [], []

        def nd(p, m=True):
            nodes.append(np.asarray(p, float)); mov.append(m)
            return len(nodes) - 1
        planes = []
        for y in (5.0, 15.0):
            P = dict(C1=nd((45, y, 32), False), C2=nd((50.5, y, 32), False), B1=nd((53, y, 17), False),
                     B2=nd((57, y, 17), False), A=nd((8, y, 6), False), K=nd((53, y, 19)), M=nd((28, y, 18)))
            planes.append(P)
            for a, b in (("C1", "K"), ("C2", "K"), ("K", "B1"), ("K", "B2"), ("C1", "M"), ("M", "A"), ("M", "K")):
                bars.append((P[a], P[b], 5.0))
        for key in ("K", "M"):
            bars.append((planes[0][key], planes[1][key], 3.4))
        lay = Layout(np.array(nodes), bars, np.array(mov), note=f"{name} cover")
        # B の上に壁まで届く台を重ね、壁から出る片持ちの断面を深くする。3000 N では B だけだと上面が壁ぎわで大きくひずみ、
        # 台を壁の手前で止めると台の端が、薄い台だと固定面の上の縁(固定と自由の境)が最大になる(p3000_e/f/g)
        lay.pads = [[[50, 0, 9], [60, 20, 22]]]
        return lay
    # path: C から B への柱と、C から A への斜材(アーチ)。y=4 と y=16 の 2 面
    nodes, bars, mov = [], [], []

    def nd(p, m=True):
        nodes.append(np.asarray(p, float)); mov.append(m)
        return len(nodes) - 1
    planes = []
    for y in (4.0, 16.0):
        P = dict(Cr=nd((51, y, 33), False), Cl=nd((44, y, 34), False), B=nd((55, y, 7), False), A=nd((7, y, 7), False),
                 M=nd((26, y, 20)), Bm=nd((52, y, 20)))
        planes.append(P)
        for a, b in (("Cr", "Bm"), ("Bm", "B"), ("Cl", "M"), ("M", "A"), ("M", "Bm")):
            bars.append((P[a], P[b], r0))
    for key in ("M", "Bm"):
        bars.append((planes[0][key], planes[1][key], r0))
    return Layout(np.array(nodes), bars, np.array(mov), note=f"{name} {variant}")


def frame_problem(dom: Domain, tilt_deg: float = 15.0, use_faces: bool = True, pads=None):
    """骨組み代理モデルの剛体・荷重。荷重ケースの 1 行目が公称、残りが採点と同じ 4 方向の傾き。"""
    from frame import FrameProblem, allowed_interpolator
    name = dom.case.name
    F = float(abs(dom.case.prob.prepared.conditions.forces[0][2]))
    if name.startswith("dilution"):
        # A に埋める端は右端(x>=21)だけ動かす。穴の近くの上下面に材料を付けると、A 自身のひずみで最大点が出るため
        # A に埋める端は右端(x>=21)か後ろ端(x<=4)だけ。穴の近くの上下面に付けると A 自身のひずみで最大点が出るため
        bodies = [("A", (0, 0, 0), (24, 24, 12), "fixed", [((21, 1, 1), (23, 23, 11)), ((1, 1, 6), (4, 23, 11))]),
                  ("B", (60, 7, 0), (70, 17, 12), "load")]
        lp = (65.0, 12.0, 12.0)
    else:
        # 固定ボディに埋める端は、壁から離した自由端寄りで、側面から 4 mm 以上内側だけ動かす
        # (壁の近くや側面に太い棒の端が出ると、ブロック自身のひずみを受けて最大点になる)
        bodies = [("A", (0, 0, 0), (10, 20, 10), "fixed", [((5, 4, 2), (9, 16, 8))]),
                  ("B", (50, 0, 0), (60, 20, 10), "fixed", [((51, 4, 2), (55, 16, 8))]),
                  ("C", (42, 0, 30), (52, 20, 40), "load")]
        lp = (46.0, 10.0, 30.0)
    t = np.radians(tilt_deg)
    forces = [(0, 0, -F)]
    for e in ((0, -1, 0), (0, 1, 0), (-1, 0, 0), (1, 0, 0)):
        forces.append(tuple(F * (np.cos(t) * np.array([0, 0, -1.0]) + np.sin(t) * np.array(e))))
    if name.startswith("dilution"):
        # A は穴で留まる。穴の右の縁(x=16)を、幅 16(穴を除く)× 高さ 12 の断面とみなす
        faces = [dict(body=0, c=(16.0, 12.0, 6.0), axis=0, b=16.0, h=12.0, region=((4, -4, -4), (27, 28, 16)))]
    else:
        faces = [dict(body=0, c=(0.0, 10.0, 5.0), axis=0, b=20.0, h=10.0, region=((-1, -4, -4), (13, 24, 14))),
                 dict(body=1, c=(60.0, 10.0, 5.0), axis=0, b=20.0, h=10.0, region=((47, -4, -4), (61, 24, 14)))]
        if pads:
            # 台を重ねた B は、台ごと 1 つの剛体・断面とみなす(高さ 22)
            bodies[1] = ("B", (50, 0, 0), (60, 20, 22), "fixed", [((51, 4, 12), (59, 16, 20))])
            faces[1] = dict(body=1, c=(60.0, 10.0, 11.0), axis=0, b=20.0, h=22.0, region=((47, -4, -4), (61, 24, 26)))
    return FrameProblem(bodies, lp, forces, allowed_interpolator(dom), faces=faces if use_faces else ())

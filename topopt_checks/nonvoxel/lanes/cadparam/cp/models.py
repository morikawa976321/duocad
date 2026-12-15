"""型(パラメトリックな CAD モデル)の一覧。各型は spec(case) と field(sp, v) を持つ。

spec: [(名前, 下限, 上限, 初期値)]。field: 変数 v(dict) から細格子のセル中心の符号付き距離を返す。
"""
from __future__ import annotations

import numpy as np

import frame as F
import plate as PL
from cases import DILUTION_KEEPOUTS, PATH_KEEPOUTS

DIL_KEEP = [((0.0, 0.0, 0.0), (24.0, 24.0, 12.0)), ((60.0, 7.0, 0.0), (70.0, 17.0, 12.0))]
PATH_KEEP = [((0.0, 0.0, 0.0), (10.0, 20.0, 10.0)), ((50.0, 0.0, 0.0), (60.0, 20.0, 10.0)),
             ((42.0, 0.0, 30.0), (52.0, 20.0, 40.0))]


class DilBracket:
    """台1の側面(x=24)から台2へ渡す、テーパの付いた I 形の板。上辺・下辺の点、フランジ幅、ウェブ厚、肉抜き穴 2 つ。"""

    @staticmethod
    def spec(mw):
        lo_w = mw + 0.5
        return [("zt0", 10, 14, 12), ("zt1", 6, 25, 18), ("zt2", 6, 25, 16), ("zt3", 6, 25, 13), ("zt4", 7, 12, 11),
                ("zb0", -2, 2, 0), ("zb1", -13, 6, -6), ("zb2", -13, 6, -4), ("zb3", -13, 6, -1), ("zb4", 0, 5, 1),
                ("w0", lo_w, 24, 24), ("w2", lo_w, 24, 8), ("w4", lo_w, 12, 10),
                ("r", lo_w, 10, 5), ("tw", lo_w, 10, 5), ("k", 0, 4, 2),
                ("h1x", 28, 56, 36), ("h1z", -8, 20, 6), ("h1r", 0, 8, 0.5),
                ("h2x", 28, 56, 50), ("h2z", -8, 20, 6), ("h2r", 0, 8, 0.5)]

    @staticmethod
    def params(v, mw):
        xs = [24.0, 33.0, 42.0, 51.0, 60.0]
        zt = [v[f"zt{i}"] for i in range(5)]
        zb = [v[f"zb{i}"] for i in range(5)]
        gap = mw + 0.5
        for i in range(5):  # 上辺と下辺の間は最小幅以上
            if zt[i] - zb[i] < gap:
                m = 0.5 * (zt[i] + zb[i]); zt[i] = m + gap / 2; zb[i] = m - gap / 2
        holes = [(v[f"h{j}x"], v[f"h{j}z"], v[f"h{j}r"]) for j in (1, 2) if v[f"h{j}r"] >= 2.0]
        w = [v["w0"], 0.5 * (v["w0"] + v["w2"]), v["w2"], 0.5 * (v["w2"] + v["w4"]), v["w4"]]
        return dict(xs=xs, zt=zt, zb=zb, w=w, yc=12.0, r=v["r"], tw=v["tw"], holes=holes, k=v["k"], x0=20.0, x1=64.0)

    @classmethod
    def field(cls, sp, v, mw):
        return PL.bracket_field(sp, cls.params(v, mw), DIL_KEEP, DILUTION_KEEPOUTS)


class DilBracketDeep(DilBracket):
    """dilution300 用: 根元の上辺・下辺を台1の上下面の外まで、幅を台の幅の外まで許す(根元の入隅は隅肉 k で丸める)。"""

    @staticmethod
    def spec(mw):
        S = dict((s[0], s) for s in DilBracket.spec(mw))
        S["zt0"] = ("zt0", 10, 22, 14); S["zb0"] = ("zb0", -10, 2, -2)
        S["w0"] = ("w0", mw + 0.5, 32, 24); S["w2"] = ("w2", mw + 0.5, 28, 12); S["k"] = ("k", 0, 6, 3)
        S["tw"] = ("tw", mw + 0.5, 16, 6)
        return list(S.values())


class DilCheek(DilBracketDeep):
    """DilBracketDeep に、台1の両側面(y=0 / y=24)へ貼る頬板を足す。台1そのものの曲げを下げ、根元の面のひずみを減らす狙い。
    頬板の厚さ tc が最小幅未満なら頬板なし。"""

    @staticmethod
    def spec(mw):
        return DilBracketDeep.spec(mw) + [("tc", 0, 10, 5), ("cx0", 0, 16, 4), ("cx1", 0, 10, 4),
                                          ("cz0", -10, 0, -3), ("cz1", 12, 22, 15)]

    @classmethod
    def field(cls, sp, v, mw):
        phi = PL.bracket_field(sp, cls.params(v, mw), DIL_KEEP, ())
        if v["tc"] >= mw + 0.5:
            X, Y, Z = sp.X, sp.Y, sp.Z
            lo, hi = (v["cx0"], -v["tc"], v["cz0"]), (24.0 + v["cx1"], 0.0, v["cz1"])
            for a, b in ((lo, hi), ((lo[0], 24.0, lo[2]), (hi[0], 24.0 + v["tc"], hi[2]))):
                phi = F.smin(phi, F.box_sdf(X, Y, Z, a, b), v["k"])
        for ko in DILUTION_KEEPOUTS:
            phi = np.maximum(phi, -F.keepout_sdf(sp.X, sp.Y, sp.Z, ko))
        return phi


class PathColumn:
    """C を B へ下ろす柱(輪郭 6 点の板、y 方向の幅は上下で補間)+ A から C への腕(折れ点 1 つの板の部材)。"""

    @staticmethod
    def spec(mw):
        lo_w = mw + 0.5
        return [("xb0", 42, 58, 50), ("xb1", 54, 60, 60), ("xm0", 44, 58, 52), ("zm", 14, 26, 20), ("xm1", 54, 60, 60),
                ("xc0", 44, 52, 51), ("xc1", 52, 60, 58), ("zc1", 30, 40, 38),
                ("wb", lo_w, 20, 14), ("wc", lo_w, 20, 14), ("tw", lo_w, 20, 14), ("r", lo_w, 10, 5),
                ("az", 2, 8, 6), ("amx", 10, 40, 25), ("amz", 8, 36, 22), ("cx", 43, 50, 46), ("cz", 32, 38, 35),
                ("ad", lo_w, 14, 7), ("ab", lo_w, 20, 8), ("k", 0, 4, 2)]

    @staticmethod
    def field(sp, v, mw):
        X, Y, Z = sp.X, sp.Y, sp.Z
        g = mw + 0.5  # 輪郭の面内の幅も最小幅以上(上端は荷重面の前の逃げ x<51 の右から測る)
        xb1 = min(60.0, max(v["xb1"], v["xb0"] + g))
        xm1 = min(60.0, max(v["xm1"], v["xm0"] + g))
        xc1 = min(60.0, max(v["xc1"], max(v["xc0"], 51.0) + g))
        pts = [(v["xb0"], 5.0), (xb1, 5.0), (xm1, v["zm"]), (xc1, v["zc1"]), (v["xc0"], 35.0),
               (v["xm0"], v["zm"])]
        s2 = PL.poly_sdf2(X, Z, pts)
        hw = 0.5 * np.interp(Z, [10.0, 30.0], [v["wb"], v["wc"]])
        web = PL.smoothstep(-0.5, 0.5, s2 + v["r"])
        half = 0.5 * v["tw"] + (hw - 0.5 * v["tw"]) * web
        half = np.minimum(half, hw)
        phi = np.maximum(s2, np.abs(Y - 10.0) - half)
        A = (5.0, 10.0, v["az"]); M = (v["amx"], 10.0, v["amz"]); Cn = (v["cx"], 10.0, v["cz"])
        arm = np.minimum(F.strut_sdf(X, Y, Z, A, M, v["ad"], v["ab"]), F.strut_sdf(X, Y, Z, M, Cn, v["ad"], v["ab"]))
        phi = F.smin(phi, arm, v["k"])
        for lo, hi in PATH_KEEP:
            phi = F.smin(phi, F.box_sdf(X, Y, Z, lo, hi), v["k"])
        for ko in PATH_KEEPOUTS:
            phi = np.maximum(phi, -F.keepout_sdf(X, Y, Z, ko))
        return phi


MODELS = {"dil_bracket": DilBracket, "dil_deep": DilBracketDeep, "dil_cheek": DilCheek, "path_column": PathColumn}

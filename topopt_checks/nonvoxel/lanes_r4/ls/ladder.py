"""仕上げ(run2c / run2e の Finisher)の最後の段。目標の傾き(15°)で合格が無いときの扱いを、芯骨格(sdf_v*)と揃える。

1. まだ判定していない形で安全率が足りるものを、軽い順に判定する(r55 は安全率 2.05 の補強した形を一度も判定せずに捨てていた)。
2. 無ければ傾きを 15→10→5→0° と下げ、手持ちの形の安全率を測り直して、同じことをする。
3. それでも無ければ、安全率が最大の形を不合格の参考として返す。
どの形も judged() を通す = 幅の修理が必ず掛かる(元の fallback は補強した形だけ修理を飛ばし、0° で 2.96 の r46 を幅で落とした)。
"""
import numpy as np

import core
import judge

LEVELS = (15.0, 10.0, 5.0, 0.0)
TRIES = 3          # 1 つの傾きで判定する形の数(判定 1 回は 1〜3 分)
CLEARLY_LOW = 1.5  # 自分で置いた値。1/1 格子は粗いので、これを割ったときだけ「全部埋めても届かない」とみなす


def feasible_alpha(name, alpha, log=print):
    """全部埋めた形の安全率(1/1 格子)が CLEARLY_LOW 以上になる、一番大きい傾き。"""
    c = judge.case_at(name, 1)
    for a in (x for x in LEVELS if x <= alpha):
        core.set_cone(a)
        sf = core.strength(c, c.domain | c.keep, want_field=False).get("sf")
        if sf is not None and sf >= CLEARLY_LOW:
            return a
        log(f"全部埋めた形の安全率(1/1 格子、傾き {a:.0f}°) {sf} → 傾きを下げる", flush=True)
    return 0.0


def attach(mod):
    """mod.Finisher の fallback を、上の段に差し替える。"""
    def same_as_mesh(self, key, v, f):   # run() の最後の確かめと同じ(小さい題材は占有化が射影と一致する前提で解いている)
        if not self.small:
            return True
        vf, ff = judge.finalized(self.name, v, f)
        occ, mat = judge.occupy(self.name, 3, vf, ff), self.cache[key][2]
        if occ.shape == mat.shape and bool((occ == mat).all()):
            return True
        sf = judge.sf_at(self.name, 3, vf, ff, mat=occ)
        return sf is not None and sf >= mod.SF_MIN

    def fallback(self):
        top = core.CONE["alpha"]
        for a in (x for x in LEVELS if x <= top):
            if a < top:
                core.set_cone(a, core.CONE["ring_step"], core.CONE["n_az"])
                self.judged_cache.clear()
                for k, (sf, vol, mat) in list(self.cache.items()):
                    if sf is not None:
                        self.cache[k] = (core.strength(self.c3, mat, want_field=False).get("sf"), vol, mat)
            ready = sorted((k for k, c in self.cache.items() if c[0] is not None and c[0] >= mod.SF_MIN and k not in self.judged_cache),
                           key=lambda k: self.cache[k][1])
            self.log(f"最後の段: 傾き {a:.0f}° で安全率が足りる未判定の形 {len(ready)} 個")
            for k in ready[:TRIES]:
                ok, _o, _f, v, f = self.judged(k)
                if ok and same_as_mesh(self, k, v, f):
                    self.log(f"最後の段で合格: 傾き {a:.0f}° {mod.label(k)} 材料 {self.cache[k][1]:.0f} mm³")
                    return v, f
        have = [k for k, c in self.cache.items() if c[0] is not None]
        if not have:
            return None
        key = max(have, key=lambda k: self.cache[k][0])
        _ok, _o, _f, v, f = self.judged(key)
        self.log(f"不合格の参考: {mod.label(key)} 材料 {self.cache[key][1]:.0f} mm³ 安全率(1/3) {self.cache[key][0]:.3f}")
        return v, f

    mod.Finisher.fallback = fallback


def lower_alpha_in_argv(argv, name):
    i = argv.index("--alpha") + 1
    argv[i] = str(feasible_alpha(name, float(argv[i])))

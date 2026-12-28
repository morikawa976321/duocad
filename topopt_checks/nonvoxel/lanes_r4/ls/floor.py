"""仕上げ(run2c / run2e の Finisher)の 2 つの直し(12/20)。repair.attach の後に attach する。探索中(1/1・1/2 格子)の太らせは変えない。

1. 細い点のうち太さ 2 標本(セル)以下を直さない。採点(final_width.NOISE_FLOOR_SAMPLES = 2)は表面のうねりとして数えないのに、
   thin_points は 1 標本超を全部返していた。うねりへ足した球の縁がまた細い点になり、球を足し続けた
   (k5 のレベルセット 13.6k → 26.7k、k6 の剥がし 19.8k → 28.8k。この点を除けば 13.6k・19.9k で幅は合格。lanes/loop/width_diag2.py)。
   1/3 格子の射影の中の太らせも同じで、2 セル以下を除くと 2〜10% 軽く、安全率は同じか上がった(lanes/loop/thick_diag.py)。
2. 採点の粗い方の格子で安全率が目標に届かない形は、細かい方を解かない(どちらか一方で落ちれば不合格)。
"""
import core
import judge

FLOOR = 2.0


def attach(mod):
    F = mod.Finisher
    old_init, old_thin, old_sf = F.__init__, mod.thin_points, judge.sf_at
    last = [None, None]

    def thin_points(mat, required_cells):
        pts, w = old_thin(mat, required_cells)
        g = w > FLOOR + 1e-9
        return pts[g], w[g]

    def sf_at(name, k, vf, ff, **kw):
        key = (name, core.CONE["alpha"], vf.shape, float(vf.sum()), float((vf ** 2).sum()))
        if last[0] == key and last[1] is not None and last[1] < mod.SF_MIN:
            return last[1]
        last[:] = [key, old_sf(name, k, vf, ff, **kw)]
        return last[1]

    def init(self, *a, **k):
        mod.thin_points, judge.sf_at = thin_points, sf_at
        old_init(self, *a, **k)

    F.__init__ = init

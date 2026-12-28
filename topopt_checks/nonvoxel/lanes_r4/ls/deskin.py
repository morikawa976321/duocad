"""仕上げ(run2c / run2e の Finisher)で、必要領域をくるむ薄い皮を落とす(12/20)。floor.attach の後に attach する。

一様なオフセットは必要領域の周りにも材料を付ける。採点の安全率は必要領域の中を数えず、皮は力を運ばないので無駄になる(k4 のレベルセットは荷重の板が丸ごと皮でくるまれていた)。
皮 = 必要領域の外で、その面から SKIN mm 以内にあり、SKIN mm より上へ立ち上がる材料(部材)から ROOT mm より離れたセル。
値は lanes/loop/skin_diag.py の 6 形で決めた: 1.7 / 4.0 で体積 −0〜6%、安全率 −0〜2%、幅は全部合格。根元 2.5 は幅で落ちる形があり、皮 2.6 は安全率が半分になる形があった。
"""
import numpy as np
from scipy import ndimage

SKIN, ROOT = 1.7, 4.0
edt = ndimage.distance_transform_edt


def deskin(case, mat):
    fs, keep = float(case.fine.spacing), case.keep
    ex = mat & ~keep
    member = ex & (edt(~keep) * fs > SKIN)
    if not member.any():
        return mat
    out = keep | member | (ex & (edt(~member) * fs <= ROOT))
    lab, _n = ndimage.label(out)
    ids = np.unique(lab[keep])
    return np.isin(lab, ids[ids > 0])


def attach(mod):
    F, old_init, old_project = mod.Finisher, mod.Finisher.__init__, mod.project

    def project(case, *a, **k):
        mat, ok = old_project(case, *a, **k)
        if not ok:
            return mat, ok
        new = deskin(case, mat)
        return (new, True) if ndimage.label(new)[1] == 1 else (mat, ok)

    def init(self, *a, **k):
        mod.project = project
        old_init(self, *a, **k)

    F.__init__ = init

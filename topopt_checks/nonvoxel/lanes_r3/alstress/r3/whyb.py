"""AL の密度場 xt の閾値を下げていったとき、保持ボディどうしがつながる最大の閾値(荷重経路のいちばん細い所の密度)。

    python whyb.py <case> <al.npz>
"""
import sys
from pathlib import Path
import numpy as np
from scipy import ndimage

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import judge  # noqa: E402
import ls_run2  # noqa: E402

case, al = sys.argv[1:3]
z = np.load(al)
F = int(z["factor"]); eta = float(z["eta"])
c3 = judge.case_at(case, 3)
xt3 = ls_run2.resample(z["xt_full"].astype(float), F, 3, c3.fine.shape)
klab, kn = ndimage.label(c3.keep)
print(f"{case}: 保持ボディ {kn} 個、閾値 η_out={eta:.3f}、xt の分位(材料域): 50% {np.percentile(xt3[c3.domain], 50):.3f} 90% {np.percentile(xt3[c3.domain], 90):.3f} 99% {np.percentile(xt3[c3.domain], 99):.3f}")
for thr in (eta, 0.8 * eta, 0.6 * eta, 0.4 * eta, 0.25 * eta, 0.1 * eta, 0.03 * eta, 0.01 * eta):
    m = ((xt3 > thr) & c3.domain) | c3.keep
    lab, n = ndimage.label(m)
    comps = len(np.unique(lab[c3.keep & (lab > 0)]))
    print(f"  閾値 {thr:.4f}: 材料 {m.sum() * c3.fine.spacing ** 3:8.0f} mm3、保持のつながり {comps}")
m = ((xt3 > eta) & c3.domain) | c3.keep
lab, n = ndimage.label(m)
org = np.asarray(c3.grid.origin, float)
for k in range(1, kn + 1):
    ii = np.argwhere(klab == k); pp = org + (ii + 0.5) * c3.fine.spacing
    print(f"  保持ボディ {k}: {len(ii)} セル、x {pp[:,0].min():.0f}..{pp[:,0].max():.0f} y {pp[:,1].min():.0f}..{pp[:,1].max():.0f} z {pp[:,2].min():.0f}..{pp[:,2].max():.0f}、材料のつながり番号 {int(np.unique(lab[klab == k])[0])}")

"""AL の形(等値面)を一様オフセットしても保持が切れる原因を見る: 開き(最小幅)で消える部材の量と場所。

    python why.py <case> <al.npz>
"""
import sys
from pathlib import Path
import numpy as np
from scipy import ndimage

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import alfinish  # noqa: E402
import judge  # noqa: E402
import lsopt  # noqa: E402

case, al = sys.argv[1:3]
z = np.load(al)
psi3, s, c3 = alfinish.psi_from_density(case, z["xt_full"], int(z["factor"]), float(z["eta"]))
h = c3.fine.spacing
r_cells = 0.5 * c3.min_width / h
print(f"{case}: 最小幅 {c3.min_width} mm、開きの半径 {r_cells:.1f} セル({h:.3f} mm)", flush=True)
org = np.asarray(c3.grid.origin, float)
for off in (0.0, 0.4, 0.8, 1.2):
    raw = ((psi3 - off < 0) & c3.domain) | c3.keep
    opened = lsopt.open_width(raw, r_cells, 0.25) | c3.keep
    lost = raw & ~opened
    lab, n = ndimage.label(opened)
    lab_raw, _n = ndimage.label(raw)
    ncomp_raw = len(np.unique(lab_raw[c3.keep & (lab_raw > 0)]))
    ncomp = len(np.unique(lab[c3.keep & (lab > 0)]))
    li = np.argwhere(lost)
    msg = f"  off={off:+.1f}: 材料 {raw.sum() * h**3:.0f} mm3、開きで消える {lost.sum() * h**3:.0f} mm3、保持の連結成分 開く前 {ncomp_raw} → 開いた後 {ncomp}"
    if len(li):
        pp = org + (li + 0.5) * h
        msg += f"、消える所の範囲 x {pp[:,0].min():.0f}..{pp[:,0].max():.0f} y {pp[:,1].min():.0f}..{pp[:,1].max():.0f} z {pp[:,2].min():.0f}..{pp[:,2].max():.0f}"
    print(msg, flush=True)
th = ndimage.distance_transform_edt((psi3 < 0) & c3.domain | c3.keep) * h
sk = th > 0
print(f"  オフセット 0 の材料の内接球の半径(材料全体)の 5% 点 {np.percentile(th[sk], 5):.2f}、中央値 {np.median(th[sk]):.2f}、要求の半径 {0.5 * c3.min_width:.1f} mm")

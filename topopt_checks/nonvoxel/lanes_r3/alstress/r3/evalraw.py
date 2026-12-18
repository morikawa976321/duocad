"""AL の形を一様オフセットだけで 1/3 格子(0.667 mm)の安全率にかける(幅の修理・保持のつなぎ直しなし)。

保持ボディどうしがつながらない形(path で壁 A が余る)でも、保持につながる部分だけで安全率を測る。つながり次第の体積の下限を見る目的。
    python evalraw.py <case> <al.npz> [オフセット ...]
"""
import sys
from pathlib import Path
import numpy as np
from scipy import ndimage

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import alfinish  # noqa: E402
import core  # noqa: E402

case, al = sys.argv[1:3]
offs = [float(x) for x in sys.argv[3:]] or [0.0, 0.2, 0.4, 0.6, 0.8, 1.0]
z = np.load(al)
psi3, s, c3 = alfinish.psi_from_density(case, z["xt_full"], int(z["factor"]), float(z["eta"]))
h3 = c3.fine.spacing ** 3
for off in offs:
    m = ((psi3 - off < 0) & c3.domain) | c3.keep
    lab, _n = ndimage.label(m)
    ids = np.unique(lab[c3.keep & (lab > 0)])
    m = np.isin(lab, ids)
    klab, kn = ndimage.label(c3.keep)
    joined = len(np.unique(lab[c3.keep & (lab > 0)]))
    r = core.strength(c3, m, want_field=False)
    print(f"{case} {al.split('/')[-1]} off={off:+.2f}: 材料 {m.sum() * h3:8.0f} mm3、保持のつながり {joined}/{kn}、sf(1/3)={r.get('sf')} {r.get('reason', '')}", flush=True)

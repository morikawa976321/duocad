"""駆動応力の高い所を出す: hot_probe.py <case> [factor] [材料マスク.npy]（マスク省略時は凸包の出発形）"""
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import core  # noqa: E402
import lsopt  # noqa: E402

name = sys.argv[1]
fac = int(sys.argv[2]) if len(sys.argv) > 2 else 2
c = core.load_case(name, fac)
mat = np.load(sys.argv[3]) if len(sys.argv) > 3 else lsopt.project(c, lsopt.init_psi(lsopt.hull_mask(c)), 0.25)[0]
r = core.strength(c, mat)
d = np.nan_to_num(r["drive"], nan=0)
X, Y, Z = c.centers()
print("sf", r["sf"], "top", r["top"], "vol", mat.sum() * c.fine.spacing ** 3)
for i in np.argsort(d.ravel())[::-1][:12]:
    print(round(d.ravel()[i], 1), X.ravel()[i], Y.ravel()[i], Z.ravel()[i])

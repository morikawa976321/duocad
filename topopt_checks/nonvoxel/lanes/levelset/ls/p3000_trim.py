"""path3000: 保存した psi3 の形から、壁際(保持の外)の材料を幅 w だけ削ったときの安全率を測る。合格すれば候補を書く。"""
import sys
from pathlib import Path
import numpy as np
sys.path.insert(0, str(Path(__file__).resolve().parent))
import core, lsopt  # noqa: E402
c = core.load_case("path3000", 3)
psi = np.load(sys.argv[1])
mat0, ok = lsopt.core_project(c, psi)
r = core.strength(c, mat0)
d = np.nan_to_num(r["drive"], nan=0)
X, Y, Z = c.centers()
print("base sf", round(r["sf"], 3), "vol", round(mat0.sum() * c.fine.spacing ** 3))
for i in np.argsort(d.ravel())[::-1][:6]:
    print(" hot", round(d.ravel()[i], 1), X.ravel()[i], Y.ravel()[i], Z.ravel()[i])
best = None
for w in (1.0, 2.0, 3.0):
    m = mat0 & ~((X > 60 - w) & ~c.keep)
    m, ok = lsopt.project(c, np.where(m, -1.0, 1.0), 0.25)
    rr = core.strength(c, m, want_field=False) if ok else {}
    vol = m.sum() * c.fine.spacing ** 3
    print("trim", w, "ok", ok, "sf", rr.get("sf"), "vol", round(vol))
    if ok and rr.get("sf") and rr["sf"] >= 2.0 and (best is None or vol < best[0]):
        best = (vol, m)
if best:
    lsopt.write_mesh(c, best[1])
    print("cand written", best[0])

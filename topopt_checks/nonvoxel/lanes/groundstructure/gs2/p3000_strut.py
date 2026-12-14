"""path3000: 最適化した形に C→A の支柱を足すと、B の壁際の応力が下がるか(荷重の一部を A へ回す)。0.667 mm で測る。"""
import sys
import numpy as np
sys.path.insert(0, "gs2")
import core
import run
c = core.load_case("path3000", 3, load_front=False)
base, _ok = run.project(c, np.load("gs2/out/path3000_tierA3_psi3.npy").astype(float))
def strut(mat, p0, p1, r):
    m = run.rods_mask(c, [(p0, p1, 0.0, 0, 0)], 1.0, r)
    return (mat | (m & c.domain))
cases = [("base", base)]
for r in (3.5, 5.0):
    cases.append((f"strut y10 r{r}", strut(base, (43, 10, 31), (9, 10, 9), r)))
from duocad.topopt import finalize, voxelize
d = np.load("../levelset/submissions/path3000.npz")
v, f = finalize.finalize(np.asarray(d["vertices"], float), np.asarray(d["faces"], np.int64), c.prob.keep_shapes, c.prob.exclude_shapes)
soup = voxelize.TriangleSoup(positions=np.asarray(v), triangles=np.asarray(f), face_index=np.zeros(len(f), dtype=np.int64))
cases = [cases[0], cases[2], ("levelset", voxelize.occupancy(soup, c.fine, allow_empty=True)[0])]
best = None
for name, mat in cases:
    if name != 'levelset':
        mat, ok = run.project(c, run.init_psi(mat, 1.0))
    r = core.strength(c, mat, want_reactions=True)
    rx = r["reactions"]
    vol = mat.sum() * c.fine.spacing ** 3
    print(f"{name}: vol={vol:.0f} sf={r['sf']:.3f} top={r['top']:.1f} A_Rz={rx['low'][2]:.0f} B_Rz={rx['high'][2]:.0f} split_x={rx['split_x']:.1f}", flush=True)
    if best is None or r["sf"] > best[0]:
        best = (r["sf"], name, mat)
print("best", best[1], best[0])
c.cleanup()

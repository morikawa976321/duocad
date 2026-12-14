"""path3000 の形を採点と同じ 0.667 mm 格子で解き、A(x=0)と B(x=60)の固定面の反力と応力の山の位置を出す。"""
import sys
import numpy as np
sys.path.insert(0, "gs2")
import core
from duocad.topopt import finalize, voxelize
c = core.load_case("path3000", 3, load_front=False)
import os
import run
for path in sys.argv[1:]:
    if not os.path.exists(path):
        print(path, "missing"); continue
    if path.endswith(".npy"):
        mat, _ok = run.project(c, np.load(path).astype(float))
        v = None
    else:
        d = np.load(path)
        v = 1
    if v is not None:
      v, f = finalize.finalize(np.asarray(d["vertices"], float), np.asarray(d["faces"], np.int64), c.prob.keep_shapes, c.prob.exclude_shapes)
      soup = voxelize.TriangleSoup(positions=np.asarray(v), triangles=np.asarray(f), face_index=np.zeros(len(f), dtype=np.int64))
      mat = voxelize.occupancy(soup, c.fine, allow_empty=True)[0]
    r = core.strength(c, mat, want_reactions=True)
    rx = r["reactions"]
    print(path, f"vol={mat.sum()*c.fine.spacing**3:.0f} sf={r['sf']:.3f} top={r['top']:.1f}",
          "A(Rz)=%.0f B(Rz)=%.0f" % (rx["low"][2], rx["high"][2]), "A(Rx)=%.0f B(Rx)=%.0f" % (rx["low"][0], rx["high"][0]))
    print("  top cells", np.round(r["top_xyz"], 1).tolist())
c.cleanup()

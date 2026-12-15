"""メッシュを 2mm 格子で占有化して xz / xy 投影を文字で出す(形を見るだけの道具)。"""
import sys, numpy as np
sys.path.insert(0, "mmc")
from duocad.topopt import voxelize
d = np.load(sys.argv[1]); v, f = d["vertices"], d["faces"]
h = float(sys.argv[2]) if len(sys.argv) > 2 else 2.0
lo = np.floor(v.min(0)) - h; hi = np.ceil(v.max(0)) + h
shape = tuple(int(x) for x in np.ceil((hi - lo) / h))
g = voxelize.Grid(origin=tuple(lo), spacing=h, shape=shape)
m = voxelize.occupancy(voxelize.TriangleSoup(positions=v, triangles=f, face_index=np.zeros(len(f), np.int64)), g, allow_empty=True)[0]
print("origin", lo, "h", h)
for ax, name in ((1, "xz (y-count, top=+z)"), (2, "xy (z-count, top=+y)")):
    p = m.sum(ax)
    print(name)
    for row in p.T[::-1]:
        print("".join(" " if c == 0 else ("." if c < 3 else ("o" if c < 7 else "#")) for c in row))

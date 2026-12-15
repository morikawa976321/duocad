import sys, numpy as np
sys.path.insert(0, "gs2")
import core
from duocad.topopt import anchor, stress
c = core.load_case("path3000", 1)
cond, g = c.prob.prepared.conditions, c.grid
nodes = [anchor.face_node_ids(cond.table, f) for f in tuple(cond.fixed_faces) + tuple(cond.load_faces)]
layer = stress.boundary_layer_cells(g.shape, np.concatenate(nodes))
ix = lambda v: int((v + 14) // 2)
print("x cells 54..62 at y=13, z=7 -> keep_c, layer, design")
for x in (55, 57, 59, 61):
    i, j, k = ix(x), ix(13), ix(7)
    print(x, bool(c.keep_c[i, j, k]), bool(layer[i, j, k]), bool(c.prob.prepared.space.mask[i, j, k]))
print("layer cells", int(layer.sum()), "keep cells", int(c.keep_c.sum()))
idx = np.argwhere(c.keep_c); o = np.asarray(g.origin)
from scipy import ndimage
lab, n = ndimage.label(c.keep_c)
for L in range(1, n + 1):
    p = np.argwhere(lab == L); print("keep", L, o + p.min(0) * 2, o + (p.max(0) + 1) * 2, len(p))
p = np.argwhere(layer); print("layer bbox x", sorted(set((o[0] + p[:, 0] * 2).tolist())))
c.cleanup()

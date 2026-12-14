import sys, numpy as np
sys.path.insert(0, (__import__("pathlib").Path(__file__).resolve().parents[3].as_posix() + "/ref"))
import score
from duocad.topopt import anchor
for case in ("path600", "dilution120"):
    prob = score.load_case(case)
    cond = prob.prepared.conditions; sp = prob.prepared.space; g = sp.grid
    m = sp.mask
    np.savez(f"work/space_{case[:4]}.npz", mask=m, keep=cond.keep_cells, origin=np.array(g.origin), spacing=g.spacing)
    print(case, g.origin, g.shape, "mask", m.sum())
    # mask extents per axis in mm (cell centers)
    c = np.argwhere(m) * g.spacing + np.array(g.origin) + g.spacing/2
    print(" mask mm min", c.min(0), "max", c.max(0))
    # slice through y-middle: print xz occupancy
    j = int((10 - g.origin[1]) / g.spacing) if case.startswith("path") else int((12 - g.origin[1]) / g.spacing)
    sl = m[:, j, :]; kp = cond.keep_cells[:, j, :]
    print(" xz slice at y index", j, "(rows = z top->bottom, cols = x)")
    for k in range(sl.shape[1]-1, -1, -1):
        print("  %5.0f " % (g.origin[2]+g.spacing*(k+.5)) + "".join("K" if kp[i,k] else ("#" if sl[i,k] else ".") for i in range(sl.shape[0])))
    # y extent at the mid x
    print(" y-extent cells per x (count over y at z mid)")
    nodes = [anchor.face_node_ids(cond.table, f) for f in tuple(cond.fixed_faces)]
    print(" fixed node counts", [len(n) for n in nodes])
    prob.cleanup()

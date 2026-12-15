import sys, numpy as np
sys.path.insert(0, "mmc")
from common import load_case, finalize
from duocad.topopt import anchor
for name in sys.argv[1:]:
    c = load_case(name)
    g = c.grid; cond = c.prob.prepared.conditions
    print("==", name, "grid", g.origin, g.spacing, g.shape, "allow", c.allowable, "E", cond.youngs_modulus_mpa, "minw", c.min_width)
    m = c.prob.prepared.space.mask
    idx = np.argwhere(m); o = np.asarray(g.origin)
    print("mask bbox mm", o + idx.min(0)*g.spacing, o + (idx.max(0)+1)*g.spacing, "cells", m.sum())
    for s in c.prob.keep_shapes:
        v, f = finalize.tessellate_body(s)[:2]; v = np.asarray(v)
        print("keep bbox", v.min(0).round(2), v.max(0).round(2), "nv", len(v))
    for s in c.prob.exclude_shapes:
        v, f = finalize.tessellate_body(s)[:2]; v = np.asarray(v)
        print("excl bbox", v.min(0).round(2), v.max(0).round(2))
    for kind, faces in (("fixed", cond.fixed_faces), ("load", cond.load_faces)):
        for fc in faces:
            ids = anchor.face_node_ids(cond.table, fc)
            n1 = np.array(g.shape) + 1
            ijk = np.stack(np.unravel_index(ids, n1), 1)
            p = o + ijk * g.spacing
            print(kind, fc if not hasattr(fc,'__len__') or len(str(fc))<80 else str(fc)[:80], "nodes", len(ids), p.min(0), p.max(0))
    print("forces", cond.forces)
    c.prob.cleanup()

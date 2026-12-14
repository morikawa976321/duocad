import sys, numpy as np
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as C
from duocad.topopt import finalize, anchor
def _main():
    for name in sys.argv[1:]:
      case = C.load_case(name)
      p = case.prob; cond = p.prepared.conditions; space = p.prepared.space
      g = case.grid
      print("==", name, "grid", g.origin, g.spacing, g.shape, "allow", cond.allowable_mpa, "E", cond.youngs_modulus_mpa)
      for i, s in enumerate(p.keep_shapes):
          v, f = finalize.tessellate_body(s)[:2]; v = np.asarray(v)
          print(" keep", i, v.min(0).round(2), v.max(0).round(2), len(f))
      for i, s in enumerate(p.exclude_shapes):
          v, f = finalize.tessellate_body(s)[:2]; v = np.asarray(v)
          print(" excl", i, v.min(0).round(2), v.max(0).round(2))
      print(" forces", cond.forces)
      for kind, faces in (("fixed", cond.fixed_faces), ("load", cond.load_faces)):
          for f in faces:
              ids = anchor.face_node_ids(cond.table, f)
              print(" ", kind, f if not hasattr(f, '__dict__') else type(f).__name__, "nodes", len(ids))
      idx = np.argwhere(space.mask)
      org = np.array(g.origin); h = g.spacing
      print(" space bbox", (org + idx.min(0)*h).round(1), (org + (idx.max(0)+1)*h).round(1), "cells", space.mask.sum())
      print(" keep_f vol", case.keep_f.sum()*case.fine.spacing**3)
      p.cleanup()

def face_coords(case, f):
    cond = case.prob.prepared.conditions; g = case.grid
    ids = anchor.face_node_ids(cond.table, f)
    ijk = np.array(np.unravel_index(ids, tuple(n + 1 for n in g.shape))).T
    return np.array(g.origin) + ijk * g.spacing

if __name__ == '__main__':
    _main()

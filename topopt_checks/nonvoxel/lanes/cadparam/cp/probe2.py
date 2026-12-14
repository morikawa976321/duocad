import sys, numpy as np
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as C
from probe import face_coords
for name in sys.argv[1:]:
    case = C.load_case(name); cond = case.prob.prepared.conditions
    for kind, faces in (("fixed", cond.fixed_faces), ("load", cond.load_faces)):
        for f in faces:
            x = face_coords(case, f)
            print(name, kind, f, x.min(0), x.max(0), "uniq x", np.unique(x[:,0])[:8], "uniq z", np.unique(x[:,2])[:8])
    case.prob.cleanup()

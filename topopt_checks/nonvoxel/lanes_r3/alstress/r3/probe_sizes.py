import sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import numpy as np
import core
for name in sys.argv[1:]:
    for F in (1, 2):
        t = time.time()
        c = core.load_case(name, F)
        idx = np.argwhere(c.domain)
        print(name, F, "grid", c.fine.shape, "spacing", c.fine.spacing, "domain", int(c.domain.sum()), "keep", int(c.keep.sum()),
              "bbox", idx.min(0), idx.max(0), "allow", c.allowable, "minw", c.min_width, f"{time.time()-t:.1f}s", flush=True)
        cond = c.prob.prepared.conditions
        print("  forces", np.asarray(cond.forces).tolist(), "E", cond.youngs_modulus_mpa, "fixed_faces", cond.fixed_faces, "load_faces", cond.load_faces)

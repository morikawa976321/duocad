"""題材の形を数値で見るだけの使い捨て。"""
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "topopt_checks" / "sdf_remodel"))
from bench_common import load_problem  # noqa: E402
from duocad.topopt import anchor  # noqa: E402

CASES = {
    "dilution": ("topopt_idle_dilution_small.json", dict(element_size_mm=2.0, min_width_mm=4.0, load_scale=1.0)),
    "path": ("topopt_idle_path_small.json", dict(element_size_mm=2.0, min_width_mm=6.0, load_scale=1.0)),
}
for name, (model, kw) in CASES.items():
    prob = load_problem(model, target_safety_factor=2.0, **kw)
    sp, c = prob.prepared.space, prob.prepared.conditions
    g = sp.grid
    print("==", name, "grid", g.origin, g.spacing, g.shape, "mask", sp.mask.sum(), "keep", sp.keep.sum())
    idx = np.argwhere(sp.mask)
    ctr = g.centers_of(idx)
    print(" space bbox", ctr.min(0).round(1), ctr.max(0).round(1))
    kidx = np.argwhere(sp.keep)
    if len(kidx):
        from scipy import ndimage
        lab, n = ndimage.label(sp.keep)
        for i in range(1, n + 1):
            kc = g.centers_of(np.argwhere(lab == i))
            print(" keep comp", i, len(kc), kc.min(0).round(1), kc.max(0).round(1))
    ng = c.table.node_grid
    print(" forces", c.forces, "fixed", c.fixed_faces, "load", c.load_faces)
    for tag, faces in (("fixed", c.fixed_faces), ("load", c.load_faces)):
        for f in faces:
            ids = anchor.face_node_ids(c.table, f)
            nshape = np.array(g.shape) + 1
            ijk = np.stack(np.unravel_index(ids, nshape), 1)
            xyz = np.asarray(g.origin) + ijk * g.spacing
            print(f"  {tag} face {f}: {len(ids)} nodes, bbox {xyz.min(0).round(1)} {xyz.max(0).round(1)}")
    print(" preserves", len(c.preserves), "excludes", len(c.excludes), "allow", c.allowable_mpa)
    prob.cleanup()

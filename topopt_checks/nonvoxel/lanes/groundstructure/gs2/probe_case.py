import sys, math, numpy as np
sys.path.insert(0, "gs")
import common
common.CASES["hanger90"] = ("hanger_bar_attachment_200n.json", dict(element_size_mm=3.969, min_width_mm=11.90, load_scale=0.45))
from duocad.topopt import final_check
for name in sys.argv[1:]:
    model, kw = common.CASES[name]
    prob = common.load_problem(model, target_safety_factor=2.0, **kw)
    sp, cond = prob.prepared.space, prob.prepared.conditions
    g = sp.grid
    print(name, "grid", g.shape, "h", g.spacing, "origin", np.round(g.origin, 2))
    print(" design cells", int(sp.mask.sum()), "keep cells", None if cond.keep_cells is None else int(np.asarray(cond.keep_cells).sum()))
    print(" forces", np.round(np.asarray(cond.forces), 2), "allow", cond.allowable_mpa, "minw", prob.resolved.min_width)
    print(" n keep", len(prob.keep_shapes), "n excl", len(prob.exclude_shapes), "fixed", len(cond.fixed_faces), "load", len(cond.load_faces))
    idx = np.argwhere(sp.mask | (np.asarray(cond.keep_cells) if cond.keep_cells is not None else 0))
    lo, hi = idx.min(0), idx.max(0) + 1
    print(" bbox cells", lo, hi, "elements", int(np.prod(hi - lo + 2)))
    lo_mm = np.asarray(g.origin) + lo * g.spacing; hi_mm = np.asarray(g.origin) + hi * g.spacing
    print(" bbox mm", np.round(lo_mm, 1), np.round(hi_mm, 1))
    for fac in range(8, 0, -1):
        if int(np.prod(hi - lo + 2)) * fac ** 3 <= final_check.MAX_FINE_ELEMENTS:
            print(" max factor by elements", fac, "spacing", g.spacing / fac, "penalty", final_check.coarse_penalty(g.spacing / fac)); break
    prob.cleanup()

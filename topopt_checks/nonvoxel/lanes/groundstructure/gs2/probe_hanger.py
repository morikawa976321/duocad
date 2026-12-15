import sys, numpy as np
sys.path.insert(0, "gs")
import common
common.CASES["hanger90"] = ("hanger_bar_attachment_200n.json", dict(element_size_mm=3.969, min_width_mm=11.90, load_scale=0.45))
from duocad.topopt import finalize, anchor
name = sys.argv[1]
model, kw = common.CASES[name]
prob = common.load_problem(model, target_safety_factor=2.0, **kw)
cond = prob.prepared.conditions
for tag, shapes in (("keep", prob.keep_shapes), ("excl", prob.exclude_shapes)):
    for s in shapes:
        v, f = finalize.tessellate_body(s)[:2]
        v = np.asarray(v)
        print(tag, np.round(v.min(0), 1), np.round(v.max(0), 1))
tab = cond.table
for kind, faces in (("fixed", cond.fixed_faces), ("load", cond.load_faces)):
    for fc in faces:
        ids = anchor.face_node_ids(tab, fc)
        print(kind, fc if not hasattr(fc, '__dict__') else '', "nodes", len(ids))
sp = prob.prepared.space
g = sp.grid
idx = np.argwhere(sp.mask)
ctr = np.asarray(g.origin) + (idx + 0.5) * g.spacing
print("design mm", np.round(ctr.min(0),1), np.round(ctr.max(0),1), "vol", sp.mask.sum()*g.spacing**3)
for ax in range(3):
    h = np.bincount(idx[:, ax], minlength=g.shape[ax])
    print("axis", ax, "profile", h.tolist())
prob.cleanup()

import sys, json, numpy as np
sys.path.insert(0, (__import__("pathlib").Path(__file__).resolve().parents[3].as_posix() + "/ref"))
import score
case = sys.argv[1]
prob = score.load_case(case)
doc = prob.doc
print("loads", json.dumps(doc.optimize.loads, default=str)[:800])
for k in ("fixed", "constraints", "preserves", "excludes", "design_space", "material"):
    if hasattr(doc.optimize, k): print(k, json.dumps(getattr(doc.optimize, k), default=str)[:800])
print("optimize attrs", [a for a in dir(doc.optimize) if not a.startswith('_')])
cond = prob.prepared.conditions; sp = prob.prepared.space
g = sp.grid
print("grid", g.origin, g.spacing, g.shape)
m = sp.mask; idx = np.argwhere(m)
print("mask cells", m.sum(), "bbox idx", idx.min(0), idx.max(0))
print("forces", cond.forces, "allow", cond.allowable_mpa, "E", cond.youngs_modulus_mpa)
print("cond attrs", [a for a in dir(cond) if not a.startswith('_')])
print("fixed_faces", cond.fixed_faces, "load_faces", cond.load_faces)
if cond.keep_cells is not None:
    k = np.argwhere(cond.keep_cells); print("keep cells", len(k), k.min(0), k.max(0))
for name, s in cond.preserves: 
    bb = s.bounding_box(); print("preserve", name, bb.min, bb.max)
for name, s in cond.excludes:
    bb = s.bounding_box(); print("exclude", name, bb.min, bb.max)
print("bodies:")
for b in getattr(doc, 'bodies', {}) if isinstance(getattr(doc,'bodies',None), dict) else []:
    print(b)
prob.cleanup()

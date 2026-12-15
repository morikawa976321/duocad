import sys, numpy as np
sys.path.insert(0, (__import__("pathlib").Path(__file__).resolve().parents[3].as_posix() + "/ref"))
import score
for case in sys.argv[1:]:
    prob = score.load_case(case)
    c, s = prob.prepared.conditions, prob.prepared.space
    soup = s.soup
    print("==", case, "E", c.youngs_modulus_mpa, "allow", c.allowable_mpa, "nu", getattr(c, "poisson", None), "grid", s.grid.shape, s.grid.spacing, s.grid.origin if hasattr(s.grid,'origin') else None)
    print(" fixed", list(c.fixed_faces), "load", list(c.load_faces), "forces", c.forces)
    for f in list(c.fixed_faces)+list(c.load_faces):
        t = soup.triangles[soup.face_index == f]
        p = soup.positions[t.reshape(-1)]
        print("  face", f, "ntri", len(t), "bbox", p.min(0).round(2), p.max(0).round(2))
    print(" keep", len(prob.keep_shapes), "excl", len(prob.exclude_shapes), [type(k).__name__ for k in prob.keep_shapes][:3])
    print(" attrs", [a for a in dir(c) if not a.startswith('_')])
    prob.cleanup()

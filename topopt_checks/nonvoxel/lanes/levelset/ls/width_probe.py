"""提出物の最小幅の最も細い所を出す(採点と同じ finalize → final_width)。"""
import sys, numpy as np
sys.path.insert(0, 'ls')
import core
from duocad.topopt import finalize, final_width
name, path = sys.argv[1], sys.argv[2]
c = core.load_case(name, 1)
d = np.load(path)
v, f = finalize.finalize(d['vertices'], d['faces'], c.prob.keep_shapes, c.prob.exclude_shapes)
w = final_width.measure(np.asarray(v), np.asarray(f), spacing=2.0, required_mm=c.min_width)
print({k: w[k] for k in ('min_width_mm', 'thinnest_point_mm', 'thin_points', 'medial_points')})

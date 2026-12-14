import sys, json; sys.path.insert(0, 'designer')
import geom as g, dilution as d, evaluate as ev
case = ev.Case(sys.argv[1])
fn = getattr(d, sys.argv[2])
extra = {}
for a in sys.argv[3:]:
    if a.startswith('+'): extra[a[1:]] = True; continue
    kw = json.loads(a); s = fn(**kw); v, f = g.to_arrays(s)
    r = case.analyze(v, f, tilt=extra.get('tilt', False), width=extra.get('width', False))
    print(kw, ev.fmt(r), flush=True)
    if extra.get('save'): g.save(f"work/{sys.argv[1]}_last.npz", s)
case.close()

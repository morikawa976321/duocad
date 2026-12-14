import sys, json; sys.path.insert(0, 'designer')
import importlib, geom as g, evaluate as ev
mod = importlib.import_module(sys.argv[2])
case = ev.Case(sys.argv[1])
fn = getattr(mod, sys.argv[3])
extra = {}
for a in sys.argv[4:]:
    if a.startswith('+'): extra[a[1:]] = True; continue
    kw = json.loads(a); s = fn(**kw); v, f = g.to_arrays(s)
    try:
        r = case.analyze(v, f, tilt=extra.get('tilt', False), width=extra.get('width', False))
        print(kw, ev.fmt(r), flush=True)
    except Exception as e:
        print(kw, 'ERROR', str(e)[:300], flush=True)
    if extra.get('save'): g.save(f"work/{sys.argv[1]}_last.npz", s)
case.close()

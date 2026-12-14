import sys, time, numpy as np
sys.path.insert(0, 'ls')
import core as C
for name in sys.argv[1:]:
    t=time.time(); c=C.load_case(name)
    cond=c.prob.prepared.conditions; sp=c.prob.prepared.space
    print(name, 'grid', c.grid.shape, c.grid.origin, c.grid.spacing, 'fine', c.fine.shape,
          'mask', int(sp.mask.sum()), 'allowed_f', int(c.allowed_f.sum()), 'keep_f', int(c.keep_f.sum()),
          'allow', c.allowable, 'solver', cond.solver, 'load', time.time()-t)
    print(' fixed', [ (f.__class__.__name__) for f in cond.fixed_faces][:5], 'forces', np.asarray(cond.forces).round(1).tolist())
    b=np.load(f'../../ref/baseline/{name}.npz'); print(' baseline verts', b['vertices'].min(0).round(1), b['vertices'].max(0).round(1))

import sys, time, pickle
import numpy as np
sys.path.insert(0, 'gs')
from common import load_case, TARGET_SF
from lp import GroundStructure, tilt_cases
case = load_case(sys.argv[1]); step=int(sys.argv[2]); ms=int(sys.argv[3]); tilt=float(sys.argv[4])
t=time.time()
gs = GroundStructure(case, step, ms)
print('nodes', len(gs.xyz), 'kinds', np.bincount(gs.kind), 'cands', len(gs.A), f'{time.time()-t:.1f}s')
loads=[gs.force]; sig=[case.allowable/TARGET_SF]
if tilt>0:
    loads += tilt_cases(gs.force, 15.0); sig += [case.allowable/tilt]*2
bars, a, q, fun = gs.optimize(loads[:1], sig[:1])
print(f'pool {len(bars)} {time.time()-t:.1f}s')
amin = np.pi*(case.min_width/2)**2
gs.method='highs-ipm'
bars, a, q = gs.sparsify(bars, loads, sig, amin)
print(f'{time.time()-t:.1f}s')
for i in np.argsort(-a):
    b=bars[i]; print(f'{a[i]:8.2f} q0 {q[0][i]:9.1f}', gs.xyz[gs.A[b]].round(0), gs.xyz[gs.B[b]].round(0), gs.kind[gs.A[b]], gs.kind[gs.B[b]])
pickle.dump(gs.members(bars, a), open(f'gs/out/lp_{sys.argv[1]}_{step}_{ms}_{tilt}.pkl','wb'))
case.prob.cleanup()

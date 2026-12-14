import sys, time, math
import numpy as np
sys.path.insert(0, 'gs')
from common import load_case, TARGET_SF
from lp import GroundStructure, tilt_cases, simplify_members
case = load_case(sys.argv[1])
amin = math.pi*(case.min_width/2+0.15)**2
for step, ms, tilt in [(3,4,0),(3,4,1.0),(4,5,0),(4,5,1.0)]:
  try:
      t=time.time()
      gs = GroundStructure(case, step, ms)
      loads=[gs.force]; sig=[case.allowable/TARGET_SF]
      if tilt: loads += tilt_cases(gs.force, 15.0); sig += [case.allowable/tilt]*2
      bars,a,q,_ = gs.optimize(loads[:1], sig[:1], log=lambda *x: None)
      if tilt:
          gs.method='highs-ipm'; a,q,_,_ = gs.solve(bars, loads, sig); gs.method='highs'
      v, live = gs.real_volume(bars, a, amin)
      ms_ = simplify_members(gs.members(bars[live], a[live]), frac=0.05)
      L = sum(np.linalg.norm(np.asarray(m[1])-np.asarray(m[0])) for m in ms_)
      print(f'step {step} ms {ms} tilt {tilt}: nodes {len(gs.xyz)} cand {len(gs.A)} LPvol {np.sum(gs.cost[bars]*a):.0f} real {v:.0f} bars {live.sum()} -> simplified {len(ms_)} L {L:.0f} ({time.time()-t:.0f}s)', flush=True)
  except Exception as e:
    print("step", step, "failed", type(e).__name__, str(e)[:80])
case.prob.cleanup()

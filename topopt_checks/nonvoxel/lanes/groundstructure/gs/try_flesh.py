import sys, time
import numpy as np
sys.path.insert(0, 'gs')
from common import load_case, mesh_from_field
from flesh import Flesh, size_members
case = load_case('dilution300')
t=time.time(); fl = Flesh(case); print('flesh init', f'{time.time()-t:.1f}s')
a=np.pi*4
members=[((20,4,10),(62,8,10),a*3,0,0),((20,20,10),(62,14,10),a*3,0,0),((20,12,-6),(64,11,4),a*3,0,0)]
members=[(np.array(p,float),np.array(q,float),ar,0,0) for p,q,ar,_,_ in members]
best,hist,_=size_members(fl, members, iters=2)
print(f'{time.time()-t:.1f}s')
case.prob.cleanup()

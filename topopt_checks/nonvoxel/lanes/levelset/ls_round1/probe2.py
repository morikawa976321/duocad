import sys, numpy as np
sys.path.insert(0, 'ls')
import core as C
from duocad.topopt import anchor, finalize
for name in sys.argv[1:]:
    c=C.load_case(name); cond=c.prob.prepared.conditions; g=c.grid
    for s in c.prob.keep_shapes:
        v,f=finalize.tessellate_body(s)[:2]; v=np.asarray(v); print(' keep bbox', v.min(0).round(1), v.max(0).round(1))
    nx,ny,nz=g.shape
    for kind,faces in (('fixed',cond.fixed_faces),('load',cond.load_faces)):
        for fc in faces:
            ids=anchor.face_node_ids(cond.table, fc)
            i,j,k=np.unravel_index(ids,(nx+1,ny+1,nz+1))
            p=np.stack([i,j,k],1)*g.spacing+np.asarray(g.origin)
            print(' ',kind,fc,len(ids),'nodes bbox',p.min(0),p.max(0))

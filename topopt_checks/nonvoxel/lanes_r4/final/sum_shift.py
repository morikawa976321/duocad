"""原点をずらした採点の集計と、15° の安全率・時間。 python sum_shift.py <json> <方式> <最初> <最後>"""
import json,sys,numpy as np
from pathlib import Path
p,m,a,b=sys.argv[1],sys.argv[2],int(sys.argv[3]),int(sys.argv[4]); d=json.load(open(p,encoding='utf8')); D=(Path('../loop/mac/out'),Path('out'))
S=("0.0,0.0,0.0","0.2,0.3,0.1","0.35,0.15,0.4","0.1,0.45,0.25"); ok=[0]*4; allok=0; tilt=[]; sec=[]
for i in range(a,b+1):
    t=f'{m}_kb{i:02d}_s0'; r=[d.get(f'{t}@{s}') for s in S]
    if None in r: print(t,'欠け'); continue
    for j,x in enumerate(r): ok[j]+=bool(x['valid'])
    allok+=all(x['valid'] for x in r)
    if not all(x['valid'] for x in r): print(t,[(('合' if x['valid'] else ','.join(x['reasons'])),round(min(x['sf'],x['sf_fine'] or 9),3),round(x['w'] or 0,2)) for x in r])
    q=next(x for x in D if (x/f'{t}.npz').exists()); u=q/f'{t}.tilt.json'
    if u.exists():
        k=json.load(open(u,encoding='utf8'))
        if i==a: print({x:(y if not isinstance(y,(list,dict)) else type(y).__name__) for x,y in k.items()})
        tilt.append((i,k))
    run=json.load(open(q/f'{t}.run.json',encoding='utf8')); e=run.get('extra') or {}; sec.append((q.parent.name,e.get('seconds')))
print(m,'原点ごとの合格',ok,'全部の原点で合格',allok)
for n in ('mac','final'):
    v=[s for k,s in sec if k==n and s]
    if v: print(n,len(v),'仕上げ秒 中央',np.median(v),'範囲',min(v),max(v))
json.dump(tilt,open(f'tilt_{m}.json','w'),default=float)

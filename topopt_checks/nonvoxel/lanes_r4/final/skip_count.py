import re,glob,collections
R=[]
for f in sorted(set(glob.glob("final/q*_?.log")+glob.glob("loop/mac/**/[sq]E-*.log",recursive=True))):
    cur=None; mac="mac" in f
    for l in open(f,encoding="utf-8",errors="replace"):
        if l.startswith("== ") and len(l.split())>3: cur=dict(tag=l.split()[3],run=0,best=0,tot=0,sm=0,same=0,pv=None,skip=False,ok_after=0); R.append(cur)
        if mac and cur is None: cur=dict(tag=f.replace("\\","/").split("/")[-1][:-4]+"(Mac)",run=0,best=0,tot=0,sm=0,same=0,pv=None,skip=False,ok_after=0); R.append(cur)
        if cur is None: continue
        if "場の作り直しを見送る" in l: cur["run"]+=1; cur["tot"]+=1; cur["best"]=max(cur["best"],cur["run"]); cur["skip"]=True
        m=re.search(r"  削り (周\d) .*?'vol': (\d+)",l)
        if m:
            if not cur["skip"] and cur["run"]: cur["ok_after"]+=cur["run"]>=3; cur["run"]=0
            cur["skip"]=False; k=(m[1],m[2]); cur["same"]=cur["same"]+1 if k==cur["pv"] else 0; cur["sm"]=max(cur["sm"],cur["same"]); cur["pv"]=k
R=[r for r in R if r["pv"] and re.match(r"[sq][EF]-",r["tag"])]
h=[r for r in R if "hanger" in r["tag"]]; s=[r for r in R if "hanger" not in r["tag"]]
print("小さい題材",len(s),"本: 見送りが 3 回以上続いた",sum(r["best"]>=3 for r in s),"本、そのあと作り直せた",sum(r["ok_after"]>0 for r in s),"本 / 同じ体積が 3 回以上続いた",sum(r["sm"]>=3 for r in s),"本")
print("  見送り連続の分布",sorted(collections.Counter(r["best"] for r in s).items())); print("  同じ体積の連続の分布",sorted(collections.Counter(r["sm"] for r in s).items()))
for r in h: print(" ",r["tag"],"見送り連続",r["best"],"計",r["tot"],"3 回以上続いた後に作り直せた",r["ok_after"],"同じ体積の連続",r["sm"])

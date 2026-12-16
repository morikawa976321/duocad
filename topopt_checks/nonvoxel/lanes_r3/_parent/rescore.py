import glob,json,os,subprocess,sys
L="<lab>"; O=L+"/shared/parent_out"
for c in("dilution120","dilution300","path600"):
    for s in("S0","S1","S2","S3","S4"):
        o=f"{O}/s2_q3_{c}_{s}.json"
        subprocess.run([sys.executable,"score2.py",c,f"{L}/lanes/lsnull/r3/out/q3_{c}_{s}.npz","--json",o],cwd=L+"/ref",stdout=subprocess.DEVNULL)
        d=json.load(open(o,encoding="utf-8")); e=json.load(open(f"{L}/lanes/lsnull/r3/out/q3_{c}_{s}_s2.json",encoding="utf-8"))
        k=("valid","volume_mm3","safety_factor","safety_factor_fine","sf_tilt15_worst","min_width_mm","keepout_mm3")
        print(c,s,[d[x] if isinstance(d[x],bool) else round(d[x],3) for x in k],"一致" if all(abs(float(d[x])-float(e.get(x,0)))<1e-3*max(1,abs(float(d[x]))) for x in k) else ("相違",{x:e.get(x) for x in k}),flush=True)

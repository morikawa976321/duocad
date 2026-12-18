import json,os,subprocess,sys
L="<lab>"; O=L+"/shared/parent_out"; R=L+"/lanes/coresdf/r3/out/"
J=[("v2c",c) for c in("dilution120","dilution300","path600")]+[("v2c10","dilution120"),("v2c25","dilution120"),("v2c35","dilution120"),("v2c45","dilution120"),("v2c25","dilution300"),("v2c45","dilution300"),("v2c25","path600"),("v2c5","path600"),("pf2","dilution120"),("pf2","path600"),("v2c","hanger90")]
for t,c in J:
    o=f"{O}/s2_core_{t}_{c}.json"
    subprocess.run([sys.executable,"score2.py",c,f"{R}{t}_{c}.npz","--json",o],cwd=L+"/ref",stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    if not os.path.exists(o): print(t,c,"採点できず",flush=True); continue
    d=json.load(open(o,encoding="utf-8")); e=json.load(open(f"{R}{t}_{c}.score.json",encoding="utf-8")); e=e.get("score",e)
    k=("valid","volume_mm3","safety_factor","safety_factor_fine","sf_tilt15_worst","min_width_mm","keepout_mm3")
    print(t,c,[d.get(x) if isinstance(d.get(x),(bool,type(None))) else round(d[x],3) for x in k],d.get("reasons"),"一致" if all(abs(float(d.get(x) or 0)-float(e.get(x) or 0))<2e-3*max(1,abs(float(d.get(x) or 0))) for x in k) else ("相違",{x:e.get(x) for x in k}),flush=True)

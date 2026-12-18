import json,os,subprocess,sys
L="<lab>"; O=L+"/shared/parent_out"; R=L+"/lanes/tilt/r3/out/"
for t in ("ls_dilution120_a10_t2","ls_dilution120_a15_t2","ls_dilution300_a15_t2","ls_path600_a10_t2","ls_path600_a15_t2","p_dilution120_a10_t2","p_dilution120_a15_t2","p_dilution300_a10_t2","p_path600_a10_t2"):
    c=t.split("_")[1]; o=f"{O}/s2_tilt_{t}.json"
    subprocess.run([sys.executable,"score2.py",c,R+t+".npz","--json",o],cwd=L+"/ref",stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    if not os.path.exists(o): print(t,"採点できず",flush=True); continue
    d=json.load(open(o,encoding="utf-8"))
    print(t,[d.get(x) if isinstance(d.get(x),(bool,type(None))) else round(d[x],3) for x in("valid","volume_mm3","safety_factor","safety_factor_fine","sf_tilt15_worst","min_width_mm")],d.get("reasons"),flush=True)

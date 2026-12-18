"""3方式を1本ずつ、CPU 3スレッドで作り直して秒と体積を測る(形を作るまで。採点は含まない)。"""
import os,subprocess,time,json,numpy as np
L="<lab>"
env=dict(os.environ,LAB_FEM_DEVICE="cpu",TOPOPT_THREADS="3",PYTHONIOENCODING="utf-8")
def vol(p):
    d=np.load(p); t=d["vertices"][d["faces"]]; return float(np.einsum("ij,ij->i",t[:,0],np.cross(t[:,1],t[:,2])).sum()/6)
def one(name,lane,args,out):
    t=time.perf_counter(); r=subprocess.run([f"{L}/lanes/{lane}/.venv/Scripts/python.exe",*args],cwd=f"{L}/lanes/{lane}",env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    s=time.perf_counter()-t
    print(name,"秒",round(s),"体積",round(vol(f"{L}/lanes/{lane}/{out}")) if r.returncode==0 else f"失敗 {r.returncode}",flush=True)
for c in("path600","dilution120","dilution300"):
    one(f"今の方式 {c}","widthshift",["r3/run_shift.py",c,"0","0","0","ptime"],f"r3/out/shift/{c}_ptime.npz")
    one(f"芯骨格 {c}","coresdf",["r3/run_sdf.py",c,"--out",f"{L}/lanes/coresdf/r3/out/ptime_{c}.npz","--module","sdf_v2"],f"r3/out/ptime_{c}.npz")
    one(f"レベルセット {c}","lsnull",["r3/ls/run3.py",c,"--update","quant","--iters3","6","--out",f"{L}/lanes/lsnull/r3/out/ptime_{c}.npz"],f"r3/out/ptime_{c}.npz")

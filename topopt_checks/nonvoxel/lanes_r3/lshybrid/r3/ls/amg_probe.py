"""0.5 mm の安全率の確認を PARDISO と pyamg(AMG)で比べる: 値・秒・最大メモリ。 amg_probe.py <case> <mesh.npz> amg|pardiso"""
import sys, time
from pathlib import Path
import numpy as np
import psutil
sys.path.insert(0, str(Path(__file__).resolve().parent))
import core, judge
case, mesh, mode = sys.argv[1:4]
d = np.load(mesh)
vf, ff = judge.finalized(case, d["vertices"], d["faces"])
core.AMG_CELLS = 0 if mode == "amg" else 10**9
t0 = time.time()
sf = judge.sf_at(case, 4, vf, ff)
print(mode, "sf(0.5mm)=", sf, "秒", round(time.time() - t0, 1), "peak_gb", round(psutil.Process().memory_info().peak_wset / 2**30, 2), flush=True)

"""LS の円錐評価(core.strength の cone 分岐)の検算: 2 mm 格子のハルで α=0 と α=15 を同じ形で評価し、
公称成分が一致し、円錐の最悪が公称以上になること、感度の形が合うことを見る(数秒〜数十秒)。"""
import os
import sys
import time
from pathlib import Path

os.environ.setdefault("OMP_NUM_THREADS", "2")
sys.path.insert(0, str(Path(__file__).resolve().parent))
import numpy as np

import core
import judge
import lsopt

case = sys.argv[1] if len(sys.argv) > 1 else "dilution120"
c1 = judge.case_at(case, 1)
psi = lsopt.init_psi(lsopt.hull_mask(c1), 1.0)
mat = psi < 0
print("cells", int(mat.sum()), flush=True)
core.set_cone(0.0)
t = time.time()
r0 = core.strength(c1, mat, adjoint=True)
print("alpha0", {k: r0[k] for k in ("sf", "top", "peak")}, round(time.time() - t, 1), "s", flush=True)
core.set_cone(15.0, 5.0, 8)
t = time.time()
r1 = core.strength(c1, mat, adjoint=True)
print("alpha15", {k: r1[k] for k in ("sf", "top", "peak", "top_nominal", "worst_dir")}, round(time.time() - t, 1), "s", flush=True)
assert abs(r1["top_nominal"] - r0["top"]) < 1e-6 * r0["top"], (r1["top_nominal"], r0["top"])
assert r1["top"] >= r0["top"] - 1e-9
a, b = r0["sens"], r1["sens"]
m = np.isfinite(a) & np.isfinite(b)
print("sens corr", float(np.corrcoef(a[m], b[m])[0, 1]), "ratio of norms", float(np.linalg.norm(b[m]) / np.linalg.norm(a[m])))
d0, d1 = r0["drive"], r1["drive"]
m = np.isfinite(d0) & np.isfinite(d1)
print("drive: cone >= nominal everywhere:", bool((d1[m] >= d0[m] - 1e-6).all()), "max ratio", float((d1[m] / np.maximum(d0[m], 1e-9)).max()))
print("peak_mem_gb", round(__import__("tiltlib").peak_mem_gb(), 2))

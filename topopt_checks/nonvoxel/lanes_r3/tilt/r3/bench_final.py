"""課題 2: 完成形検査(0.667 mm)の求解の秒を、右辺 1 本(今の方式)・CG で 3 本・PARDISO で 3 本で比べる(前の解を初期値にする CG は製品の solve が初期値を受け付けないので測らない)。

    <python> r3/bench_final.py <case> <形.npz> --json <出力.json>      (LAB_FEM_DEVICE=cpu を付けて走らせる。GPU では CG だけ速くなる)
"""
import argparse
import json
import time
from pathlib import Path

import numpy as np

import tiltlib as T
from duocad.topopt import anchor, fem, stress

ap = argparse.ArgumentParser()
ap.add_argument("case")
ap.add_argument("mesh")
ap.add_argument("--json")
a = ap.parse_args()
d = np.load(a.mesh)
prob = T.load_case(a.case, "none")
out = {"case": a.case}
try:
    v, f = T.finalize.finalize(np.asarray(d["vertices"], float), np.asarray(d["faces"], np.int64), prob.keep_shapes, prob.exclude_shapes)
    s = T.fine_setup(prob, v, f, 3)
    fine, material, table, cond = s["fine"], s["material"], s["table"], s["cond"]
    f0 = sum(table.load_vector([x], cond.forces[i]) for i, x in enumerate(cond.load_faces))
    f1, f2 = T.tilted_loads(table, cond.load_faces, cond.forces)
    fixed = table.fixed_dofs(cond.fixed_faces)
    model = fem.Model(*material.shape, fixed_dofs=fixed, load=f0, extra_fixed_dofs=anchor.floating_dofs(material), active_mask=material)
    out["cells"] = int(material.sum())
    t = time.perf_counter()
    prep = model.prepare(material.astype(float), stress.PENAL, solver="cg")
    out["prepare_s"] = round(time.perf_counter() - t, 2)
    out["solver"] = prep.solver
    t = time.perf_counter()
    u1 = prep.solve(np.stack([f0]), cg_rtol=1e-8)
    out["cg_1rhs_s"] = round(time.perf_counter() - t, 2)
    t = time.perf_counter()
    u3 = prep.solve(np.stack([f0, f1, f2]), cg_rtol=1e-8)
    out["cg_3rhs_s"] = round(time.perf_counter() - t, 2)
    t = time.perf_counter()
    up = T.pardiso_solve(model, material.astype(float), np.stack([f0, f1, f2]))
    out["pardiso_3rhs_s"] = round(time.perf_counter() - t, 2)
    out["max_rel_diff_cg_vs_pardiso"] = float(np.abs(up - u3).max() / np.abs(u3).max())
    out["peak_mem_gb"] = round(T.peak_mem_gb(), 2)
finally:
    prob.cleanup()
text = json.dumps(out, ensure_ascii=False, indent=1, default=float)
print(text)
if a.json:
    Path(a.json).write_text(text, encoding="utf-8")

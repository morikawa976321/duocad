"""課題 2: 探索の 1 回の評価(safety_check)の秒を、公称だけ・円錐(右辺 3 本)で比べる。形は今の方式の完成形を探索格子へ占有化した材料。

    <python> r3/bench_eval.py <case> <形.npz> --json <出力.json>

比べる: product(製品そのまま)/ cone15_default(製品の解法選択で 3 本)/ cone15_pardiso(分解 1 回)/ nominal_pardiso(円錐なし、PARDISO)。
各条件を warmup 1 回 + 本番 N 回の中央値(秒)。energy も同じ呼び出しで出す(順位づけに必要)。
"""
import argparse
import json
import statistics
import time
from pathlib import Path

import numpy as np

import cone
import tiltlib as T
from duocad.topopt import acceptance, voxelize

ap = argparse.ArgumentParser()
ap.add_argument("case")
ap.add_argument("mesh")
ap.add_argument("--json")
ap.add_argument("--n", type=int, default=7)
a = ap.parse_args()
prob = T.load_case(a.case, "A")
cond, space = prob.prepared.conditions, prob.prepared.space
d = np.load(a.mesh)
soup = voxelize.TriangleSoup(positions=np.asarray(d["vertices"], float), triangles=np.asarray(d["faces"]),
                             face_index=np.zeros(len(d["faces"]), dtype=np.int64))
mask = voxelize.occupancy(soup, space.grid, allow_empty=True)[0]
mask = mask & (space.mask | (cond.keep_cells if cond.keep_cells is not None else False))


def once():
    fields = {}
    t0 = time.perf_counter()
    _rep, fixed, load = acceptance.condition_check(mask, cond.table, cond.fixed_faces, cond.load_faces, cond.forces)
    t1 = time.perf_counter()
    region = acceptance.member_region(mask, cond.table, cond.fixed_faces, cond.load_faces, cond.keep_cells)
    s = acceptance.safety_check(mask, space.grid, fixed, load, target=cond.target_safety_factor,
                                allowable_mpa=cond.allowable_mpa, youngs_modulus_mpa=cond.youngs_modulus_mpa,
                                percentile=99.5, solver="auto", fields=fields, member_region=region,
                                member_volume_mm3=cond.member_volume_mm3)
    return time.perf_counter() - t1, t1 - t0, s


out = {"case": a.case, "cells": int(mask.sum()), "grid": list(space.grid.shape)}
for name, alpha, solver in (("product", 0.0, "default"), ("cone15_default", 15.0, "default"),
                            ("cone15_pardiso", 15.0, "pardiso"), ("cone5_pardiso", 5.0, "pardiso")):
    cone.install(alpha, solver=solver)
    once()
    ts, cs = [], []
    for _ in range(a.n):
        t, c, s = once()
        ts.append(t)
        cs.append(c)
    out[name] = dict(median_s=statistics.median(ts), min_s=min(ts), condition_check_s=statistics.median(cs),
                     sf=s.get("safety_factor"), nominal_sf=s.get("nominal_safety_factor"), solver=s.get("solver"),
                     directions=int(len(cone.CFG["W"])))
out["peak_mem_gb"] = round(T.peak_mem_gb(), 2)
text = json.dumps(out, ensure_ascii=False, indent=1, default=float)
print(text)
if a.json:
    Path(a.json).write_text(text, encoding="utf-8")
prob.cleanup()

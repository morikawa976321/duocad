"""cone.py の差し替えが、α=0 の製品の評価と同じ値を出し、円錐の値が公称以下になることを確かめる(1 回きりの検査)。

    <python> r3/check_cone.py <case> <形.npz>
"""
import sys
import time

import numpy as np

import tiltlib as T
import cone
from duocad.topopt import acceptance, voxelize

case, path = sys.argv[1], sys.argv[2]
prob = T.load_case(case, "A")
cond, space = prob.prepared.conditions, prob.prepared.space
d = np.load(path)
soup = voxelize.TriangleSoup(positions=np.asarray(d["vertices"], float), triangles=np.asarray(d["faces"]),
                             face_index=np.zeros(len(d["faces"]), dtype=np.int64))
mask = voxelize.occupancy(soup, space.grid, allow_empty=True)[0]
mask = mask & (space.mask | (cond.keep_cells if cond.keep_cells is not None else False))
print("cells", int(mask.sum()), "grid", space.grid.shape)


def run(alpha, energy="nominal", solver="default"):
    cone.install(alpha, energy=energy, solver=solver)
    cone.reset_stats()
    fields = {}
    t0 = time.perf_counter()
    _rep, fixed, load = acceptance.condition_check(mask, cond.table, cond.fixed_faces, cond.load_faces, cond.forces)
    region = acceptance.member_region(mask, cond.table, cond.fixed_faces, cond.load_faces, cond.keep_cells)
    s = acceptance.safety_check(mask, space.grid, fixed, load, target=cond.target_safety_factor,
                                allowable_mpa=cond.allowable_mpa, youngs_modulus_mpa=cond.youngs_modulus_mpa,
                                percentile=99.5, solver="auto", fields=fields, member_region=region,
                                member_volume_mm3=cond.member_volume_mm3)
    dt = time.perf_counter() - t0
    return s, fields, dt


s0, f0, t0 = run(0.0)
print("alpha0", s0.get("status"), s0.get("safety_factor"), "t", round(t0, 2))
for alpha, energy, solver in ((15.0, "nominal", "default"), (15.0, "mean", "default"), (15.0, "max", "default"),
                              (15.0, "nominal", "pardiso"), (5.0, "nominal", "default")):
    s, f, t = run(alpha, energy, solver)
    e0, e1 = f0["element_energy"], f["element_energy"]
    print(alpha, energy, solver, s.get("status"), "sf", s.get("safety_factor"), "nominal_sf", s.get("nominal_safety_factor"),
          "t", round(t, 2), "stats", {k: round(v, 3) for k, v in cone.STATS.items()},
          "energy_ratio_sum", float(e1.sum() / e0.sum()), "worst", cone.STASH.get("last", {}).get("worst"))
prob.cleanup()

"""evaluate.solve_mesh の拡張。
- `factor`: 細かい格子の分割数を指定する(採点は 3 = 0.667mm)。4 (0.5mm) で解いて、形が採点の格子に合わせ込まれて
  いないかを見る(基準形と同じ割合で応力が上がるなら、格子の癖ではなく細分で表面の値が上がる一般の性質)。
- `tilt_deg`: 荷重を同じ大きさのまま tilt_deg 傾けた 4 方向(bench_common.evaluate_off_axis_sf と同じ組)を、
  名目と直交 2 方向の 3 本の重ね合わせで解き、面ごとの最大(包絡)を返す。
"""
from __future__ import annotations

import math

import numpy as np

from duocad.topopt import acceptance, anchor, fem, final_check, stress, voxelize
from bench_common import orthogonal_axes
from evaluate import _FACE_DIR


def solve(vertices, faces, prob, *, factor=None, tilt_deg=None, max_bytes: float = 2.0e9) -> dict:
    cond, space = prob.prepared.conditions, prob.prepared.space
    grid = space.grid
    v = np.asarray(vertices, float)
    f = np.asarray(faces, np.int64)
    soup = voxelize.TriangleSoup(positions=v, triangles=f, face_index=np.zeros(len(f), np.int64))
    lo, hi = final_check._crop(grid, v)
    if factor is None:
        mask = voxelize.occupancy(soup, grid, allow_empty=True)[0]
        count = int(mask[lo[0]:hi[0], lo[1]:hi[1], lo[2]:hi[2]].sum())
        factor, method, fine, material, _ = final_check._occupy(soup, grid, lo, hi, count,
                                                               max_bytes / final_check.MEMORY_FRACTION)
    else:
        h0 = float(grid.spacing)
        fine = voxelize.Grid(origin=tuple(float(o) + h0 * int(i) for o, i in zip(grid.origin, lo)),
                             spacing=h0 / factor, shape=tuple(int(n) * factor for n in hi - lo))
        material = voxelize.occupancy(soup, fine, allow_empty=True)[0]
        method = "assembled" if final_check.fits(int(np.prod(hi - lo)), int(material.sum() / factor ** 3) + 1,
                                                 factor, max_bytes / final_check.MEMORY_FRACTION) else "matrix_free"
    table = anchor.build_anchors(space.soup, fine, allowed_nodes=acceptance.active_nodes(material))
    report, fixed, load0 = acceptance.condition_check(material, table, cond.fixed_faces, cond.load_faces, cond.forces)
    nodes = [anchor.face_node_ids(cond.table, x) for x in tuple(cond.fixed_faces) + tuple(cond.load_faces)]
    layer = final_check._refine_cells(stress.boundary_layer_cells(grid.shape, np.concatenate(nodes)), lo, hi, factor)
    keep = (np.zeros(material.shape, bool) if cond.keep_cells is None
            else final_check._refine_cells(cond.keep_cells, lo, hi, factor))
    region = material & ~layer & ~keep
    loads = [load0]
    if tilt_deg is not None:
        for k in range(2):
            rotated = []
            for fv in cond.forces:
                fv = np.asarray(fv, float)
                e = orthogonal_axes(fv)[k]
                rotated.append(tuple(float(x) for x in np.linalg.norm(fv) * e))
            loads.append(acceptance.condition_check(material, table, cond.fixed_faces, cond.load_faces,
                                                    tuple(rotated))[2])
    solver = cond.solver if method == "assembled" else "matrix_free"
    model = fem.Model(*material.shape, fixed_dofs=fixed, load=load0, extra_fixed_dofs=anchor.floating_dofs(material),
                      active_mask=material)
    prepared = model.prepare(material.astype(float), stress.PENAL, solver=solver)
    U = prepared.solve(np.stack(loads))
    scale = stress.UnitScale(fine.spacing, 1.0, cond.youngs_modulus_mpa, solved_load=1.0)
    h = float(fine.spacing)
    penalty = final_check.coarse_penalty(h)
    combos = [U[0]]
    if tilt_deg is not None:
        c, s = math.cos(math.radians(tilt_deg)), math.sin(math.radians(tilt_deg))
        combos += [c * U[0] + s * U[1], c * U[0] - s * U[1], c * U[0] + s * U[2], c * U[0] - s * U[2]]
    fields = [stress.exposed_face_von_mises(model, u, material, scale, cells=region) for u in combos]
    idx = np.argwhere(np.isfinite(fields[0]))
    per = np.stack([fl[idx[:, 0], idx[:, 1], idx[:, 2], idx[:, 3]] for fl in fields])
    sfs = [float(cond.allowable_mpa / (final_check.top_area_value(p, final_check.TOP_AREA_MM2, h) * penalty))
           for p in per]
    normal = _FACE_DIR[idx[:, 3]]
    pos = np.asarray(fine.origin) + (idx[:, :3] + 0.5) * h + 0.5 * h * normal
    return dict(factor=int(factor), spacing=h, conditions=report["status"], sf=sfs[0],
                sf_tilt_worst=min(sfs[1:]) if len(sfs) > 1 else None, positions=pos, normals=normal,
                vm=per[0], vm_envelope=per.max(axis=0), material_cells=int(material.sum()))

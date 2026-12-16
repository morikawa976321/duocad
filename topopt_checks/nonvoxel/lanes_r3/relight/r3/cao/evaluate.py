"""採点(`final_check.inspect`)と同じ細かい格子・条件・部材域で完成形を解き、部材域の露出面の von Mises を
面中心の座標と外向き法線つきで返す。成長則の入力と、反復ごとの安全率の見積もりに使う。

採点と食い違うのは分割数の選び方だけ: 採点はその時の空きメモリで選ぶが、ここは `max_bytes` を上限にする
(このPCは 1 プロセス 2.5GB まで)。分割数が採点と同じなら安全率は採点と一致する(dilution120 の基準形で確認)。
"""
from __future__ import annotations

import numpy as np

from duocad.topopt import acceptance, anchor, final_check, stress, voxelize

_FACE_DIR = np.array([[-1, 0, 0], [1, 0, 0], [0, -1, 0], [0, 1, 0], [0, 0, -1], [0, 0, 1]], float)


def solve_mesh(vertices, faces, prob, *, max_bytes: float = 2.0e9, forces=None) -> dict:
    """完成メッシュ(保持を足した後)を解く。`forces` を渡すと荷重の向きだけ差し替える(大きさ・面は同じ)。"""
    cond, space = prob.prepared.conditions, prob.prepared.space
    grid = space.grid
    v = np.asarray(vertices, float)
    f = np.asarray(faces, np.int64)
    soup = voxelize.TriangleSoup(positions=v, triangles=f, face_index=np.zeros(len(f), np.int64))
    mask = voxelize.occupancy(soup, grid, allow_empty=True)[0]
    lo, hi = final_check._crop(grid, v)
    count = int(mask[lo[0]:hi[0], lo[1]:hi[1], lo[2]:hi[2]].sum())
    factor, method, fine, material, _ = final_check._occupy(soup, grid, lo, hi, count,
                                                           max_bytes / final_check.MEMORY_FRACTION)
    if factor is None:
        raise RuntimeError("grid too large for max_bytes")
    table = anchor.build_anchors(space.soup, fine, allowed_nodes=acceptance.active_nodes(material))
    mapping = anchor.condition_mapping(table, cond.fixed_faces, cond.load_faces, cond.forces, material=material)
    use_forces = cond.forces if forces is None else forces
    report, fixed, load = acceptance.condition_check(material, table, cond.fixed_faces, cond.load_faces, use_forces)
    nodes = [anchor.face_node_ids(cond.table, x) for x in tuple(cond.fixed_faces) + tuple(cond.load_faces)]
    layer = final_check._refine_cells(stress.boundary_layer_cells(grid.shape, np.concatenate(nodes)), lo, hi, factor)
    keep = (np.zeros(material.shape, bool) if cond.keep_cells is None
            else final_check._refine_cells(cond.keep_cells, lo, hi, factor))
    region = material & ~layer & ~keep
    out = dict(factor=int(factor), spacing=float(fine.spacing), conditions=report["status"],
               mapping=mapping["status"], material_cells=int(material.sum()))
    if report["status"] != "pass" or mapping["status"] != "pass":
        out.update(sf=None)
        return out
    solver = cond.solver if method == "assembled" else "matrix_free"
    model, _d, u, scale, _rel = acceptance.solve_material(material, fine, fixed, load,
                                                         youngs_modulus_mpa=cond.youngs_modulus_mpa, solver=solver)
    vm = stress.exposed_face_von_mises(model, u, material, scale, cells=region)
    idx = np.argwhere(np.isfinite(vm))
    values = vm[idx[:, 0], idx[:, 1], idx[:, 2], idx[:, 3]]
    h = float(fine.spacing)
    normal = _FACE_DIR[idx[:, 3]]
    pos = np.asarray(fine.origin) + (idx[:, :3] + 0.5) * h + 0.5 * h * normal
    top = final_check.top_area_value(values, final_check.TOP_AREA_MM2, h)
    judged = top * final_check.coarse_penalty(h)
    out.update(sf=float(cond.allowable_mpa / judged), top_area_mpa=float(top), peak_mpa=float(values.max()),
               peak_pos=[round(float(x), 1) for x in pos[int(np.argmax(values))]],
               penalty=float(final_check.coarse_penalty(h)), positions=pos, normals=normal, vm=values)
    return out

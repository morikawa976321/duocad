"""骨組み方式の共通部品: 題材の読み込み、細格子、採点と同じ強度評価、メッシュ化。

細格子は採点(final_check)が使う格子と同じ点に揃える: 探索格子 h を 3 分割(0.667 mm、採点の割り増しが 1 になる間隔)。
採点は完成メッシュを細格子のセル中心で占有化して解くので、ここでもセル中心の符号で材料を決め、
メッシュはその符号と一致するように切る(層をまたぐ契約: 中心の内外がずれると採点の形と自分の形が食い違う)。
"""
from __future__ import annotations

import math
import sys
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from scipy import ndimage

ROOT = Path(__file__).resolve().parents[1]  # 出典: lanes/groundstructure/gs/common.py の写し
for p in (ROOT, ROOT / "topopt_checks" / "sdf_remodel"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from bench_common import load_problem  # noqa: E402
from duocad.topopt import acceptance, anchor, finalize, final_check, stress, voxelize  # noqa: E402

# 採点スクリプト(ref/score.py)の CASES の写し。値が食い違えば採点側が正。
CASES = {
    "dilution120": ("topopt_idle_dilution_small.json", dict(element_size_mm=2.0, min_width_mm=4.0, load_scale=0.4)),
    "dilution300": ("topopt_idle_dilution_small.json", dict(element_size_mm=2.0, min_width_mm=4.0, load_scale=1.0)),
    "path600": ("topopt_idle_path_small.json", dict(element_size_mm=2.0, min_width_mm=6.0, load_scale=0.2)),
    "path3000": ("topopt_idle_path_small.json", dict(element_size_mm=2.0, min_width_mm=6.0, load_scale=1.0)),
}
TARGET_SF = 2.0
FACTOR = 3


@dataclass
class Case:
    name: str
    prob: object
    grid: voxelize.Grid          # 探索格子(2 mm)
    fine: voxelize.Grid          # 探索格子全体を FACTOR 分割した格子
    keep_f: np.ndarray           # 保持ソリッドの細格子占有
    allowed_f: np.ndarray        # 材料を置いてよい細格子セル(採点の設計空間判定と同じ範囲)
    keep_c: np.ndarray           # 探索格子の保持セル
    min_width: float
    allowable: float

    def centers(self):
        return [self.fine.centers_1d(a) for a in range(3)]


def load_case(name: str) -> Case:
    model, kw = CASES[name]
    prob = load_problem(model, target_safety_factor=TARGET_SF, **kw)
    space, cond = prob.prepared.space, prob.prepared.conditions
    grid = space.grid
    fine = voxelize.Grid(origin=grid.origin, spacing=grid.spacing / FACTOR,
                         shape=tuple(int(n) * FACTOR for n in grid.shape))
    keep_f = np.zeros(fine.shape, bool)
    for shape in prob.keep_shapes:
        v, f = finalize.tessellate_body(shape)[:2]
        soup = voxelize.TriangleSoup(positions=np.asarray(v, float), triangles=np.asarray(f),
                                     face_index=np.zeros(len(f), dtype=np.int64))
        keep_f |= voxelize.occupancy(soup, fine, allow_empty=True)[0]
    keep_c = np.asarray(cond.keep_cells, bool) if cond.keep_cells is not None else np.zeros(grid.shape, bool)
    allowed_c = space.mask | keep_c
    allowed_c = ndimage.binary_dilation(allowed_c, iterations=1)
    allowed_f = refine(allowed_c)
    mw = prob.resolved.min_width
    return Case(name, prob, grid, fine, keep_f, allowed_f, keep_c, float(mw.requested_mm), float(cond.allowable_mpa))


def refine(a: np.ndarray, factor: int = FACTOR) -> np.ndarray:
    return a.repeat(factor, 0).repeat(factor, 1).repeat(factor, 2)


def strength(case: Case, material_f: np.ndarray, tilt_deg: float | None = None) -> dict:
    """採点の final_check.inspect の強度部分を、メッシュを経ずに細格子の材料から直接解く。

    戻り値: sf、top_area、faces(切り出し格子の面応力 (nx,ny,nz,6))、lo(切り出しの細格子オフセット)、region。
    """
    grid, cond = case.grid, case.prob.prepared.conditions
    idx = np.argwhere(material_f)
    clo = np.clip(idx.min(0) // FACTOR - 1, 0, grid.shape)
    chi = np.clip(idx.max(0) // FACTOR + 2, 0, grid.shape)
    lo, hi = clo * FACTOR, chi * FACTOR
    material = material_f[lo[0]:hi[0], lo[1]:hi[1], lo[2]:hi[2]]
    h = float(grid.spacing)
    fine = voxelize.Grid(origin=tuple(float(o) + h * int(i) for o, i in zip(grid.origin, clo)),
                         spacing=h / FACTOR, shape=material.shape)
    table = anchor.build_anchors(case.prob.prepared.space.soup, fine, allowed_nodes=acceptance.active_nodes(material))
    report, fixed, load = acceptance.condition_check(material, table, cond.fixed_faces, cond.load_faces, cond.forces)
    if report["status"] != "pass":
        return dict(sf=None, reason="conditions", report=report)
    nodes = [anchor.face_node_ids(cond.table, f) for f in tuple(cond.fixed_faces) + tuple(cond.load_faces)]
    layer_c = stress.boundary_layer_cells(grid.shape, np.concatenate(nodes))
    layer = final_check._refine_cells(layer_c, clo, chi, FACTOR)
    keep = final_check._refine_cells(case.keep_c, clo, chi, FACTOR)
    region = material & ~layer & ~keep
    est = final_check.estimated_bytes(material.size, int(material.sum()), 1, "assembled")
    solver = None if est < 1.6e9 else "matrix_free"
    model, _d, u, scale, _rel = acceptance.solve_material(
        material, fine, fixed, load, youngs_modulus_mpa=cond.youngs_modulus_mpa,
        solver=cond.solver if solver is None else solver)
    faces = stress.exposed_face_von_mises(model, u, material, scale, cells=region)
    vals = faces[np.isfinite(faces)]
    top = final_check.top_area_value(vals, final_check.TOP_AREA_MM2, fine.spacing)
    out = dict(sf=case.allowable / top, top_area=float(top), peak=float(vals.max()), faces=faces, lo=lo,
               region=region, material_cells=int(material.sum()))
    if tilt_deg:
        # 傾いた荷重 = cos·公称 + sin·直交。線形なので直交 2 方向を解けば ±2 方向の 4 通りが重ね合わせで出る
        F = np.asarray(cond.forces, float)
        tot = F.sum(0)
        u_hat = tot / np.linalg.norm(tot)
        ref = np.array([1.0, 0, 0]) if abs(u_hat[0]) < 0.8 else np.array([0, 1.0, 0])
        e1 = np.cross(u_hat, ref); e1 /= np.linalg.norm(e1)
        e2 = np.cross(u_hat, e1)
        c, sn = math.cos(math.radians(tilt_deg)), math.sin(math.radians(tilt_deg))
        worst = None
        for e in (e1, e2):
            forces = tuple(tuple(np.linalg.norm(f) * e) for f in F)
            _r, fx, ld = acceptance.condition_check(material, table, cond.fixed_faces, cond.load_faces, forces)
            _m, _d2, ue, _s, _rel2 = acceptance.solve_material(
                material, fine, fx, ld, youngs_modulus_mpa=cond.youngs_modulus_mpa,
                solver=cond.solver if solver is None else solver)
            for sg in (1.0, -1.0):
                ft = stress.exposed_face_von_mises(model, c * u + sg * sn * ue, material, scale, cells=region)
                worst = ft if worst is None else np.fmax(worst, ft)
        tv = worst[np.isfinite(worst)]
        out.update(faces_tilt=worst, sf_tilt=case.allowable / final_check.top_area_value(tv, final_check.TOP_AREA_MM2, fine.spacing))
    return out


def mesh_from_field(case: Case, field: np.ndarray, material: np.ndarray):
    """細格子のセル中心の値 field(負が内側)から、符号が material と一致する面を切る。"""
    from skimage import measure
    eps = 1e-3
    F = np.where(material, np.minimum(field, -eps), np.maximum(field, eps))
    F = np.pad(F, 1, constant_values=1.0)
    hf = case.fine.spacing
    v, f, _n, _ = measure.marching_cubes(F, level=0.0, spacing=(hf, hf, hf))
    v = v + np.asarray(case.fine.origin) + 0.5 * hf - hf
    f = f.astype(np.int64)
    # 外向きにそろえる(符号付き体積が正)
    a, b, c = v[f[:, 0]], v[f[:, 1]], v[f[:, 2]]
    if np.einsum("ij,ij->i", a, np.cross(b, c)).sum() < 0:
        f = f[:, ::-1].copy()
    return v, f


def volume_mm3(material_f: np.ndarray, case: Case) -> float:
    return float(material_f.sum()) * case.fine.spacing ** 3

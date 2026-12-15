"""題材の読み込み、採点と同じ強度評価(細格子 0.667 mm)、メッシュ化。

strength() は lanes/groundstructure/gs/common.py の写し(採点 final_check.inspect の強度部分をメッシュを経ずに解く。
groundstructure が採点との一致を確認済み)。細格子のセル中心の符号で材料を決め、メッシュもその符号に揃えて切る
(層をまたぐ契約: 中心の内外がずれると採点の形と自分の形が食い違う)。
"""
from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from scipy import ndimage

ROOT = Path(__file__).resolve().parents[1]
for p in (ROOT, ROOT / "topopt_checks" / "sdf_remodel"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from bench_common import load_problem  # noqa: E402
from duocad.topopt import acceptance, anchor, finalize, final_check, stress, voxelize  # noqa: E402

# 採点スクリプト(ref/score.py)の CASES の写し。食い違えば採点側が正。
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
    grid: voxelize.Grid
    fine: voxelize.Grid
    keep_f: np.ndarray
    allowed_f: np.ndarray      # 採点の設計空間判定と同じ範囲 ∧ 自主規制の外
    keep_c: np.ndarray
    domain_c: np.ndarray       # 粗格子で解く要素(設計空間 ∪ 保持、自主規制を除く)
    min_width: float
    allowable: float


def physical_exclusion(name: str, X, Y, Z) -> np.ndarray:
    """採点は通すが実物では置けない所(levelset・tetdensity と同じ自主規制)。

    dilution: 固定面はボルト穴(中心 (12,12)、半径 4、z 0..12)。穴は貫いて空け、座金・ボルト頭の分(半径 8)を穴の上下に空ける。
      荷重面(B の上面 x60..70, y8..16, z=12)の前 4 mm を空ける。
    path: 固定面は x=0 と x=60 の壁。壁の向こうは空ける。荷重面(C の下面)の前は空けない(levelset の実測で角が入隅になり悪化)。
    """
    if name.startswith("dilution"):
        r = np.hypot(X - 12.0, Y - 12.0)
        ex = r < 4.0
        ex |= (r < 8.0) & ((Z > 12.0) | (Z < 0.0))
        ex |= (X > 60.0) & (X < 70.0) & (Y > 8.0) & (Y < 16.0) & (Z > 12.0) & (Z < 16.0)
        if os.environ.get("NN_SIDE_ONLY") == "1":
            # A(0..24×0..24×0..12)の上下面には付けず側面にだけ付ける(tetdensity の実測で dilution300 が素直になった規制)
            ex |= (X > 0.0) & (X < 24.0) & (Y > 0.0) & (Y < 24.0) & ((Z > 12.0) | (Z < 0.0))
        return ex
    return (X < 0.0) | (X > 60.0)


def centers(grid) -> list[np.ndarray]:
    return np.meshgrid(*[grid.centers_1d(a) for a in range(3)], indexing="ij")


def refine(a: np.ndarray, factor: int = FACTOR) -> np.ndarray:
    return a.repeat(factor, 0).repeat(factor, 1).repeat(factor, 2)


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
    allowed_c = ndimage.binary_dilation(space.mask | keep_c, iterations=1)
    excl_f = physical_exclusion(name, *centers(fine))
    excl_c = physical_exclusion(name, *centers(grid))
    allowed_f = refine(allowed_c) & ~excl_f
    domain_c = ((space.mask | keep_c) & ~excl_c) | keep_c
    mw = prob.resolved.min_width
    return Case(name, prob, grid, fine, keep_f, allowed_f, keep_c, domain_c, float(mw.requested_mm),
                float(cond.allowable_mpa))


def clean(material_f: np.ndarray, keep_f: np.ndarray) -> np.ndarray:
    """保持に触れる連結成分だけ残し、空洞を埋める。"""
    m = material_f | keep_f
    lab, n = ndimage.label(m)
    ids = np.unique(lab[keep_f])
    m = np.isin(lab, ids[ids > 0])
    return ndimage.binary_fill_holes(m)


def n_components(material_f: np.ndarray) -> int:
    return int(ndimage.label(material_f)[1])


def solve_material_pardiso(material, grid, fixed, load, youngs_modulus_mpa):
    """acceptance.solve_material と同じ系を Pardiso(対称正定値)で解く。細い首のある形で CG が遅いときの代わり。"""
    import pypardiso
    import scipy.sparse as sp
    from duocad.topopt import fem
    floating = anchor.floating_dofs(material)
    model = fem.Model(*material.shape, fixed_dofs=fixed, load=load, extra_fixed_dofs=floating, active_mask=material)
    density = material.astype(float)
    free = np.asarray(model.free)
    K = model.assemble(density, stress.PENAL)
    Kf = sp.triu(K[free][:, free], format="csr")
    solver = pypardiso.PyPardisoSolver(mtype=2)
    u = np.zeros(model.ndof)
    u[free] = solver.solve(Kf, model.f[free])
    scale = stress.UnitScale(grid.spacing, 1.0, youngs_modulus_mpa, solved_load=1.0)
    return model, density, u, scale, (solver, Kf, free)


PNORM = 8.0


def adjoint_sensitivity(model, u, material, region, scale, sys_) -> np.ndarray:
    """J = 部材域の露出面の面中心 von Mises の p ノルム。材料セルごとに g = −dJ/dρ(SIMP、ρ=1)。
    lanes/levelset/ls/core.py の adjoint_sensitivity の写し(随伴の解を Pardiso の分解の使い回しに替えた)。
    g > 0 はそのセルが J を下げている、g < 0 は居るせいで J が上がっている。露出面の入れ替わりは無視する一次近似。"""
    from duocad.topopt import fem
    solver, Kf, free = sys_
    d = fem.elasticity_matrix(model.E, model.nu)
    flat = np.flatnonzero(region.ravel())
    edof = model.edof[flat]
    ue = np.asarray(u, float)[edof]
    padded = np.pad(material, 1, constant_values=False)
    idx = np.unravel_index(flat, material.shape)
    sf = scale.stress_factor
    rows = []
    for f, point in enumerate(stress._FACE_POINTS):
        axis, step = f // 2, (-1 if f % 2 == 0 else 1)
        nb = [idx[a] + 1 for a in range(3)]
        nb[axis] = nb[axis] + step
        exposed = ~padded[tuple(nb)]
        if not exposed.any():
            continue
        DB = d @ stress._strain_displacement_at(*point)
        t = (ue[exposed] @ DB.T) * sf
        rows.append((exposed, DB, t, stress.von_mises(t)))
    vm_all = np.concatenate([r[3] for r in rows])
    vmax = float(vm_all.max())
    J = vmax * float(np.sum((vm_all / vmax) ** PNORM)) ** (1.0 / PNORM)
    g = np.zeros(model.ndof)
    for exposed, DB, t, vm in rows:
        sxx, syy, szz, sxy, syz, szx = (t[:, i] for i in range(6))
        vmc = np.maximum(vm, 1e-12)
        dvm = np.stack([(2 * sxx - syy - szz), (2 * syy - szz - sxx), (2 * szz - sxx - syy),
                        6 * sxy, 6 * syz, 6 * szx], 1) / (2 * vmc[:, None])
        ge = (((vm / J) ** (PNORM - 1.0))[:, None] * dvm) @ DB * sf
        np.add.at(g, edof[exposed], ge)
    lam = np.zeros(model.ndof)
    lam[free] = solver.solve(Kf, g[free])
    le = lam[model.edof]
    allu = np.asarray(u, float)[model.edof]
    val = stress.PENAL * (model.E - model.emin) * np.einsum("ij,jk,ik->i", le, model.ke, allu)
    out = np.zeros(material.size)
    act = material.ravel()
    out[act] = val[act]
    return out.reshape(material.shape), J


def strength(case: Case, material_f: np.ndarray, fast: bool = True, adjoint: bool = False) -> dict:
    """採点の final_check.inspect の強度部分を、細格子の材料から直接解く(groundstructure の写し)。"""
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
        return dict(sf=None, reason="conditions")
    nodes = [anchor.face_node_ids(cond.table, f) for f in tuple(cond.fixed_faces) + tuple(cond.load_faces)]
    layer_c = stress.boundary_layer_cells(grid.shape, np.concatenate(nodes))
    layer = final_check._refine_cells(layer_c, clo, chi, FACTOR)
    keep = final_check._refine_cells(case.keep_c, clo, chi, FACTOR)
    region = material & ~layer & ~keep
    est = final_check.estimated_bytes(material.size, int(material.sum()), 1, "assembled")
    solver = None if est < 1.6e9 else "matrix_free"
    if fast:
        model, _d, u, scale, _rel = solve_material_pardiso(material, fine, fixed, load, cond.youngs_modulus_mpa)
    else:
        model, _d, u, scale, _rel = acceptance.solve_material(
            material, fine, fixed, load, youngs_modulus_mpa=cond.youngs_modulus_mpa,
            solver=cond.solver if solver is None else solver)
    faces = stress.exposed_face_von_mises(model, u, material, scale, cells=region)
    vals = faces[np.isfinite(faces)]
    top = final_check.top_area_value(vals, final_check.TOP_AREA_MM2, fine.spacing)
    extra = {}
    if adjoint:
        sens, J = adjoint_sensitivity(model, u, material, region, scale, _rel)
        extra = dict(sens=sens, J=J)
    if fast:
        _rel[0].free_memory(everything=True)
    worst = np.unravel_index(np.nanargmax(np.nanmax(faces, axis=-1)), faces.shape[:3])
    pos = np.asarray(fine.origin) + (np.asarray(worst) + 0.5) * fine.spacing
    return dict(sf=case.allowable / top, top_area=float(top), peak=float(vals.max()), peak_pos=pos.round(1).tolist(),
                faces=faces, lo=lo, **extra)


def mesh_from_field(case: Case, field: np.ndarray, material: np.ndarray):
    """細格子のセル中心の値 field(負が内側)から、符号が material と一致する面を切る。
    値がちょうど 0 の節点は skimage が退化三角形を出す(surface のメモ)ので eps で外す。"""
    from skimage import measure
    eps = 1e-3
    F = np.where(material, np.minimum(field, -eps), np.maximum(field, eps))
    F = np.pad(F, 1, constant_values=1.0)
    hf = case.fine.spacing
    v, f, _n, _ = measure.marching_cubes(F, level=0.0, spacing=(hf, hf, hf))
    v = v + np.asarray(case.fine.origin) + 0.5 * hf - hf
    f = f.astype(np.int64)
    a, b, c = v[f[:, 0]], v[f[:, 1]], v[f[:, 2]]
    if np.einsum("ij,ij->i", a, np.cross(b, c)).sum() < 0:
        f = f[:, ::-1].copy()
    return v, f

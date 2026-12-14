"""2回目の共通部品: 題材(任意の細分)、置けない所、採点と同じ強度評価(随伴つき)、メッシュ化、採点と同じ検査。

強度評価と随伴は lanes/levelset/ls/core.py を写して、題材 hanger90 と置けない所(ref/keepout.py の tier A と
荷重面の前)を足したもの。細格子 = 探索格子 h の factor 分割。
"""
from __future__ import annotations

import math
import os
import sys
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from scipy import ndimage

ROOT = Path(__file__).resolve().parents[1]
REF = ROOT.parents[1] / "ref"
for p in (ROOT, ROOT / "topopt_checks" / "sdf_remodel"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from bench_common import load_problem  # noqa: E402
from duocad.topopt import acceptance, anchor, final_check, final_width, finalize, stress, voxelize  # noqa: E402

# ref/score.py・score2.py の CASES の写し。食い違えば採点側が正。
CASES = {
    "dilution120": ("topopt_idle_dilution_small.json", dict(element_size_mm=2.0, min_width_mm=4.0, load_scale=0.4)),
    "dilution300": ("topopt_idle_dilution_small.json", dict(element_size_mm=2.0, min_width_mm=4.0, load_scale=1.0)),
    "path600": ("topopt_idle_path_small.json", dict(element_size_mm=2.0, min_width_mm=6.0, load_scale=0.2)),
    "path3000": ("topopt_idle_path_small.json", dict(element_size_mm=2.0, min_width_mm=6.0, load_scale=1.0)),
    "hanger90": ("hanger_bar_attachment_200n.json", dict(element_size_mm=3.969, min_width_mm=11.90, load_scale=0.45)),
}
TARGET_SF = 2.0

# ref/keepout.py の ZONES の写し。tier A は採点(score2)が見る。"L" は荷重面の前 4 mm で、採点は見ないが
# 荷重を掛ける相手の居場所なので材料を置かない(荷重面を覆うと面の応力集中が数えられなくなる採点の癖を使わない)
ZONES = {
    "dilution": {
        "A": [("cyl", 12, 12, 4, -30, 40), ("cyl", 12, 12, 8, 12, 40), ("cyl", 12, 12, 8, -30, 0)],
        "L": [("box", 60, 70, 7, 17, 12, 40)],
    },
    "path": {
        "A": [("box", -30, 0, -30, 50, -30, 70), ("box", 60, 90, -30, 50, -30, 70)],
        "L": [("box", 42, 52, -30, 50, 26, 30)],
    },
}
# 採点は置けない所を 0.5 mm 縮めて見る。面はセル中心の間を通るので、中心をこの幅だけ余計に空けておけば食い込まない
ZONE_MARGIN_MM = 0.3


@dataclass
class Case:
    name: str
    prob: object
    factor: int
    grid: voxelize.Grid          # 探索格子
    fine: voxelize.Grid          # 探索格子全体を factor 分割した格子
    keep: np.ndarray             # 保持ソリッドの細格子占有
    domain: np.ndarray           # 材料を置いてよい細格子セル(設計空間 ∧ 置ける所)∪ 保持
    keep_c: np.ndarray           # 探索格子の保持セル
    forbid_c: np.ndarray         # 探索格子で置けない所(LP の候補棒が避ける)
    min_width: float
    allowable: float

    def centers(self):
        return np.meshgrid(*[self.fine.centers_1d(a) for a in range(3)], indexing="ij")

    def cleanup(self):
        self.prob.cleanup()


def refine(a: np.ndarray, factor: int) -> np.ndarray:
    return a.repeat(factor, 0).repeat(factor, 1).repeat(factor, 2)


def zone_mask(name: str, X, Y, Z, margin: float, with_load_front: bool = True) -> np.ndarray:
    if name == "hanger90":
        return np.zeros(X.shape, bool)
    z = ZONES["dilution" if name.startswith("dilution") else "path"]
    out = np.zeros(X.shape, bool)
    for zz in z["A"] + (z["L"] if with_load_front else []):
        if zz[0] == "box":
            _, x0, x1, y0, y1, z0, z1 = zz
            out |= ((X > x0 - margin) & (X < x1 + margin) & (Y > y0 - margin) & (Y < y1 + margin)
                    & (Z > z0 - margin) & (Z < z1 + margin))
        else:
            _, cx, cy, r, z0, z1 = zz
            out |= (np.hypot(X - cx, Y - cy) < r + margin) & (Z > z0 - margin) & (Z < z1 + margin)
    return out


def _occupy_shapes(shapes, grid) -> np.ndarray:
    out = np.zeros(grid.shape, bool)
    for shape in shapes:
        v, f = finalize.tessellate_body(shape)[:2]
        soup = voxelize.TriangleSoup(positions=np.asarray(v, float), triangles=np.asarray(f),
                                     face_index=np.zeros(len(f), dtype=np.int64))
        out |= voxelize.occupancy(soup, grid, allow_empty=True)[0]
    return out


def load_case(name: str, factor: int, load_front: bool = True) -> Case:
    model, kw = CASES[name]
    prob = load_problem(model, target_safety_factor=TARGET_SF, **kw)
    space, cond = prob.prepared.space, prob.prepared.conditions
    grid = space.grid
    fine = voxelize.Grid(origin=grid.origin, spacing=grid.spacing / factor,
                         shape=tuple(int(n) * factor for n in grid.shape))
    keep = _occupy_shapes(prob.keep_shapes, fine)
    keep_c = np.asarray(cond.keep_cells, bool) if cond.keep_cells is not None else np.zeros(grid.shape, bool)
    allowed_c = ndimage.binary_dilation(space.mask | keep_c, iterations=1)
    domain = refine(allowed_c, factor)
    X, Y, Z = np.meshgrid(*[fine.centers_1d(a) for a in range(3)], indexing="ij")
    domain &= ~zone_mask(name, X, Y, Z, ZONE_MARGIN_MM, load_front)
    if prob.exclude_shapes:
        # 除外ソリッドは採点の finalize が引く。中心を 1 セルぶん余計に空ける(面がセル中心の間を通るため)
        ex = _occupy_shapes(prob.exclude_shapes, fine)
        domain &= ~ndimage.binary_dilation(ex, iterations=1)
    domain |= keep
    # LP 用: 探索格子のセルの中心が置けない所に入るもの
    Xc, Yc, Zc = np.meshgrid(*[grid.centers_1d(a) for a in range(3)], indexing="ij")
    forbid_c = zone_mask(name, Xc, Yc, Zc, 0.5 * grid.spacing, load_front) & ~keep_c
    if prob.exclude_shapes:
        forbid_c |= _occupy_shapes(prob.exclude_shapes, grid) & ~keep_c
    return Case(name, prob, factor, grid, fine, keep, domain, keep_c, forbid_c,
                float(prob.resolved.min_width.requested_mm), float(cond.allowable_mpa))


def _crop(case: Case, material_f):
    F = case.factor
    idx = np.argwhere(material_f)
    clo = np.clip(idx.min(0) // F - 1, 0, case.grid.shape)
    chi = np.clip(idx.max(0) // F + 2, 0, case.grid.shape)
    return clo, chi


def strength(case: Case, material_f: np.ndarray, adjoint: bool = False, tilt_deg: float | None = None,
             tilt_adjoint: bool = False, want_reactions: bool = False) -> dict:
    """採点の final_check.inspect の強度部分を、メッシュを経ずに細格子の材料から直接解く。

    adjoint なら sens(細格子全体、材料セルの g = −dJ/dρ、他は nan)。J は部材域の露出面 von Mises の p ノルム。
    tilt_deg なら sf_tilt(15° 傾けた 4 方向の最悪。採点の evaluate_off_axis_sf は格子が粗いので値は合わない)。
    """
    F = case.factor
    grid, cond = case.grid, case.prob.prepared.conditions
    clo, chi = _crop(case, material_f)
    lo, hi = clo * F, chi * F
    material = material_f[lo[0]:hi[0], lo[1]:hi[1], lo[2]:hi[2]]
    h = float(grid.spacing)
    fine = voxelize.Grid(origin=tuple(float(o) + h * int(i) for o, i in zip(grid.origin, clo)),
                         spacing=h / F, shape=material.shape)
    table = anchor.build_anchors(case.prob.prepared.space.soup, fine, allowed_nodes=acceptance.active_nodes(material))
    report, fixed, load = acceptance.condition_check(material, table, cond.fixed_faces, cond.load_faces, cond.forces)
    if report["status"] != "pass":
        return dict(sf=None, reason="conditions")
    nodes = [anchor.face_node_ids(cond.table, f) for f in tuple(cond.fixed_faces) + tuple(cond.load_faces)]
    layer_c = stress.boundary_layer_cells(grid.shape, np.concatenate(nodes))
    layer = final_check._refine_cells(layer_c, clo, chi, F)
    keep = final_check._refine_cells(case.keep_c, clo, chi, F)
    region = material & ~layer & ~keep
    est = final_check.estimated_bytes(material.size, int(material.sum()), 1, "assembled")
    solver = cond.solver if est < 1.2e9 else "matrix_free"
    try:
        model, _d, u, scale, _rel = acceptance.solve_material(
            material, fine, fixed, load, youngs_modulus_mpa=cond.youngs_modulus_mpa, solver=solver)
    except RuntimeError as e:
        return dict(sf=None, reason=f"solve:{e}"[:80])
    faces = stress.exposed_face_von_mises(model, u, material, scale, cells=region)
    vals = faces[np.isfinite(faces)]
    top = final_check.top_area_value(vals, final_check.TOP_AREA_MM2, fine.spacing)
    out = dict(sf=case.allowable / top, top=float(top), peak=float(vals.max()), cells=int(material_f.sum()))
    # 上位 4 mm² を占める面のセル中心(診断用)
    flat = np.where(np.isfinite(faces), faces, -1.0).reshape(-1)
    n_top = int(math.ceil(final_check.TOP_AREA_MM2 / fine.spacing ** 2))
    cells = np.unravel_index(np.argsort(flat)[-n_top:] // 6, material.shape)
    out["top_xyz"] = np.asarray(fine.origin) + (np.stack(cells, 1) + 0.5) * fine.spacing
    if want_reactions:
        # 拘束面ごとの反力(fem.reaction_forces は合計しか返さない)。節点番号は (nx+1, ny+1, nz+1) の C 順
        res_ = model.stiffness_apply(material.astype(float), stress.PENAL, u) - model.f
        dofs = np.asarray(model.fixed)
        nodes = dofs // 3
        nx, ny, nz = material.shape
        x = fine.origin[0] + np.unravel_index(nodes, (nx + 1, ny + 1, nz + 1))[0] * fine.spacing
        mid = 0.5 * (x.min() + x.max())
        lo_ = np.bincount(dofs[x < mid] % 3, weights=res_[dofs[x < mid]], minlength=3)
        hi_ = np.bincount(dofs[x >= mid] % 3, weights=res_[dofs[x >= mid]], minlength=3)
        out["reactions"] = dict(split_x=float(mid), low=lo_.tolist(), high=hi_.tolist())
    us = [u]
    if tilt_deg:
        F_ = np.asarray(cond.forces, float)
        tot = F_.sum(0)
        u_hat = tot / np.linalg.norm(tot)
        ref = np.array([1.0, 0, 0]) if abs(u_hat[0]) < 0.8 else np.array([0, 1.0, 0])
        e1 = np.cross(u_hat, ref); e1 /= np.linalg.norm(e1)
        e2 = np.cross(u_hat, e1)
        c, sn = math.cos(math.radians(tilt_deg)), math.sin(math.radians(tilt_deg))
        worst = None
        for e in (e1, e2):
            forces = tuple(tuple(np.linalg.norm(f) * e) for f in F_)
            _r, fx, ld = acceptance.condition_check(material, table, cond.fixed_faces, cond.load_faces, forces)
            _m, _d2, ue, _s, _rel2 = acceptance.solve_material(
                material, fine, fx, ld, youngs_modulus_mpa=cond.youngs_modulus_mpa, solver=solver)
            for sg in (1.0, -1.0):
                ut = c * u + sg * sn * ue
                ft = stress.exposed_face_von_mises(model, ut, material, scale, cells=region)
                worst = ft if worst is None else np.fmax(worst, ft)
                us.append(ut)
        tv = worst[np.isfinite(worst)]
        out["sf_tilt"] = case.allowable / final_check.top_area_value(tv, final_check.TOP_AREA_MM2, fine.spacing)
    if adjoint:
        sens = adjoint_sensitivity(model, us if tilt_adjoint else [u], material, region, scale, solver)
        full = np.full(material_f.shape, np.nan)
        keep_f = case.keep[lo[0]:hi[0], lo[1]:hi[1], lo[2]:hi[2]]
        full[lo[0]:hi[0], lo[1]:hi[1], lo[2]:hi[2]] = np.where(material & ~keep_f, sens, np.nan)
        out["sens"] = full
    return out


PNORM = float(os.environ.get("GS2_PNORM", "8"))


def adjoint_sensitivity(model, us, material, region, scale, solver) -> np.ndarray:
    """J = 部材域の露出面の面中心 von Mises(荷重ケース us 全部の面を合わせた)の p ノルム。
    各材料セル e について g_e = −dJ/dρ_e(SIMP、ρ=1)を返す。露出面の入れ替わりは無視する一次近似。"""
    from duocad.topopt import fem
    d = fem.elasticity_matrix(model.E, model.nu)
    flat = np.flatnonzero(region.ravel())
    edof = model.edof[flat]
    padded = np.pad(material, 1, constant_values=False)
    idx = np.unravel_index(flat, material.shape)
    sf = scale.stress_factor
    rows = []
    for k, u in enumerate(us):
        ue = np.asarray(u, float)[edof]
        for f, point in enumerate(stress._FACE_POINTS):
            axis, step = f // 2, (-1 if f % 2 == 0 else 1)
            nb = [idx[a] + 1 for a in range(3)]
            nb[axis] = nb[axis] + step
            exposed = ~padded[tuple(nb)]
            if not exposed.any():
                continue
            DB = d @ stress._strain_displacement_at(*point)
            t = (ue[exposed] @ DB.T) * sf
            rows.append((k, exposed, DB, t, stress.von_mises(t)))
    vm_all = np.concatenate([r[4] for r in rows])
    vmax = float(vm_all.max())
    J = vmax * float(np.sum((vm_all / vmax) ** PNORM)) ** (1.0 / PNORM)
    gs = [np.zeros(model.ndof) for _ in us]
    for k, exposed, DB, t, vm in rows:
        sxx, syy, szz, sxy, syz, szx = (t[:, i] for i in range(6))
        vmc = np.maximum(vm, 1e-12)
        dvm = np.stack([(2 * sxx - syy - szz), (2 * syy - szz - sxx), (2 * szz - sxx - syy),
                        6 * sxy, 6 * syz, 6 * szx], 1) / (2 * vmc[:, None])
        dJ = (vm / J) ** (PNORM - 1.0)
        ge = (dJ[:, None] * dvm) @ DB * sf
        np.add.at(gs[k], edof[exposed], ge)
    for g in gs:
        g[model.fixed] = 0.0
    lams = model.solve_many(material.astype(float), stress.PENAL, np.stack(gs),
                            solver="cg" if solver == "auto" else solver)
    val = np.zeros(model.edof.shape[0])
    for lam, u in zip(lams, us):
        le = lam[model.edof]
        allu = np.asarray(u, float)[model.edof]
        val += stress.PENAL * (model.E - model.emin) * np.einsum("ij,jk,ik->i", le, model.ke, allu)
    out = np.zeros(material.size)
    act = material.ravel()
    out[act] = val[act]
    return out.reshape(material.shape)


def mesh_from_mask(case: Case, mat: np.ndarray, sigma: float = 0.8):
    """材料マスクの符号付き距離を軽く平滑化し、セル中心の符号が mat と一致する面を切る。

    層をまたぐ契約: 採点はメッシュをセル中心で占有化して解くので、中心の符号を mat に揃えないと
    採点の形と自分が解いた形が食い違う。|値|<1e-3 は marching cubes が退化三角形を出すのでずらす。
    """
    from skimage import measure
    sdf = (ndimage.distance_transform_edt(~mat) - 0.5) - (ndimage.distance_transform_edt(mat) - 0.5)
    sdf = np.where(mat, -np.maximum(-sdf, 0.5), np.maximum(sdf, 0.5))
    field = ndimage.gaussian_filter(sdf, sigma)
    eps = 1e-3
    Fv = np.where(mat, np.minimum(field, -eps), np.maximum(field, eps))
    Fv = np.pad(Fv, 1, constant_values=1.0)
    hf = case.fine.spacing
    v, f, _n, _ = measure.marching_cubes(Fv, level=0.0, spacing=(hf, hf, hf))
    v = v + np.asarray(case.fine.origin) + 0.5 * hf - hf
    f = f.astype(np.int64)
    a, b, c = v[f[:, 0]], v[f[:, 1]], v[f[:, 2]]
    if np.einsum("ij,ij->i", a, np.cross(b, c)).sum() < 0:
        f = f[:, ::-1].copy()
    return v, f


def scorer_factor(case: Case, v, spacing_mm: float) -> int:
    """採点(final_check)がこのメッシュに使う分割数。空きメモリは見ない(要素数の上限だけ)。"""
    h = float(case.grid.spacing)
    origin = np.asarray(case.grid.origin, float)
    lo = np.clip(np.floor((v.min(0) - origin) / h).astype(int) - 1, 0, case.grid.shape)
    hi = np.clip(np.ceil((v.max(0) - origin) / h).astype(int) + 1, 0, case.grid.shape)
    elements = int(np.prod(hi - lo))
    for k in range(max(1, math.ceil(h / spacing_mm - 1e-9)), 0, -1):
        if elements * k ** 3 <= final_check.MAX_FINE_ELEMENTS:
            return k
    return 1


def mesh_strength(case: Case, v, f, spacing_mm: float | None = None) -> dict:
    """採点と同じ手順(finalize → 細格子の中心で占有化 → 強度)でメッシュを測る。spacing_mm は採点の
    MEASURE_SPACING_MM(0.67 / 0.5)。戻り値に width(final_width.measure)も入れる。"""
    prob = case.prob
    vv, ff = finalize.finalize(np.asarray(v, float), np.asarray(f, np.int64), prob.keep_shapes, prob.exclude_shapes)
    vv, ff = np.asarray(vv, float), np.asarray(ff, np.int64)
    h = float(case.grid.spacing)
    k = scorer_factor(case, vv, spacing_mm or final_check.MEASURE_SPACING_MM)
    fine = voxelize.Grid(origin=case.grid.origin, spacing=h / k, shape=tuple(int(n) * k for n in case.grid.shape))
    soup = voxelize.TriangleSoup(positions=vv, triangles=ff, face_index=np.zeros(len(ff), dtype=np.int64))
    mat = voxelize.occupancy(soup, fine, allow_empty=True)[0]
    sub = Case(case.name, prob, k, case.grid, fine, case.keep, case.domain, case.keep_c, case.forbid_c,
               case.min_width, case.allowable)
    r = strength(sub, mat)
    pen = final_check.coarse_penalty(h / k)
    if r.get("sf") is not None:
        r["sf"] /= pen
    r.update(factor=k, penalty=pen, volume_mm3=float(finalize.final_mesh_checks(vv, ff)["volume_mm3"]))
    return r


def width_check(case: Case, v, f) -> dict:
    prob = case.prob
    vv, ff = finalize.finalize(np.asarray(v, float), np.asarray(f, np.int64), prob.keep_shapes, prob.exclude_shapes)
    return final_width.measure(np.asarray(vv, float), np.asarray(ff), spacing=float(case.grid.spacing),
                               required_mm=case.min_width)

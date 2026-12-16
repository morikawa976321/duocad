"""レベルセット方式の共通部品: 題材の読み込み(任意の細分)、物理的に置けない範囲、採点と同じ強度評価、メッシュ化。

強度評価は lanes/groundstructure/gs/common.py の strength() を細分 factor で一般化したもの。
細格子 = 探索格子 h(2 mm)の factor 分割。採点は factor=3(0.667 mm)で解くので、仕上げはかならず factor=3 で測る。
"""
from __future__ import annotations

import math
import sys
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from scipy import ndimage

ROOT = Path(__file__).resolve().parents[2]
for p in (ROOT, ROOT / "topopt_checks" / "sdf_remodel"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from bench_common import load_problem  # noqa: E402
from duocad.topopt import acceptance, anchor, fem, finalize, final_check, stress, voxelize  # noqa: E402

# ref/score.py の CASES の写し。食い違えば採点側が正。
CASES = {
    "dilution120": ("topopt_idle_dilution_small.json", dict(element_size_mm=2.0, min_width_mm=4.0, load_scale=0.4)),
    "dilution300": ("topopt_idle_dilution_small.json", dict(element_size_mm=2.0, min_width_mm=4.0, load_scale=1.0)),
    "path600": ("topopt_idle_path_small.json", dict(element_size_mm=2.0, min_width_mm=6.0, load_scale=0.2)),
    "path3000": ("topopt_idle_path_small.json", dict(element_size_mm=2.0, min_width_mm=6.0, load_scale=1.0)),
    "hanger90": ("hanger_bar_attachment_200n.json", dict(element_size_mm=3.969, min_width_mm=11.90, load_scale=0.45)),
}
TARGET_SF = 2.0
AMG_CELLS = 120_000


@dataclass
class Case:
    name: str
    prob: object
    factor: int
    grid: voxelize.Grid          # 探索格子(2 mm)
    fine: voxelize.Grid          # 探索格子全体を factor 分割した格子
    keep: np.ndarray             # 保持ソリッドの細格子占有
    domain: np.ndarray           # 材料を置いてよい細格子セル(採点の設計空間 ∧ 物理的に置ける所)
    keep_c: np.ndarray
    min_width: float
    allowable: float
    shift: tuple = (0.0, 0.0, 0.0)  # 細格子の原点の移動量(細格子セルの何個分か)。探索の段だけに使う(仕上げの格子は採点に揃える)

    def centers(self):
        return np.meshgrid(*[self.fine.centers_1d(a) for a in range(3)], indexing="ij")


def refine(a: np.ndarray, factor: int) -> np.ndarray:
    return a.repeat(factor, 0).repeat(factor, 1).repeat(factor, 2)


def physical_exclusion(name: str, X, Y, Z) -> np.ndarray:
    """採点は通すが実物では置けない所(採点の穴を使わないための自主規制)。

    dilution: 固定面はボルト穴(中心 (12,12)、半径 4、z 0..12)。穴は軸方向に貫いて空け、座金・ボルト頭の分
      (半径 8)を穴の上下に空ける。荷重面(B の上面 x60..70, y8..16, z=12)の前 4 mm を空ける。
    path: 固定面は x=0 と x=60 の壁。壁の向こう(x<0, x>60)は全部空ける。
      荷重面(C の下面)の前は空けない: 空けると C の下の角が 270° の入隅になり、丸めは荷重面の前に出るので置けず、
      凸包の出発形でも 29.5 MPa、削ると 40 MPa に張り付いて下がらなかった(path600、1 mm 格子)。
    """
    if not name.startswith(("dilution", "path")):
        return np.zeros(np.shape(X), bool)  # 置けない所はモデルの除外ソリッドが持つ(hanger90)
    if name.startswith("dilution"):
        r = np.hypot(X - 12.0, Y - 12.0)
        ex = r < 4.0
        ex |= (r < 8.0) & ((Z > 12.0) | (Z < 0.0))
        ex |= (X > 60.0) & (X < 70.0) & (Y > 8.0) & (Y < 16.0) & (Z > 12.0) & (Z < 16.0)
        return ex
    # 壁際 3 mm を空ける規則も試したが、空けた境目に入隅ができ 1 mm 格子でも安全率 1.41 に張り付いた(path3000)
    gap = float(__import__("os").environ.get("LS_WALL_GAP", "0"))  # 保持の外を壁から gap mm 以内に置かない
    ex = (X < gap) | (X > 60.0 - gap)
    return ex


def load_case(name: str, factor: int = 3, light: bool = False, shift=(0.0, 0.0, 0.0)) -> Case:
    """light は強度の評価だけに使う(保持・置ける所の細格子を作らない。大きい題材の細かい格子でメモリを食わない)。"""
    model, kw = CASES[name]
    prob = load_problem(model, target_safety_factor=TARGET_SF, **kw)
    space, cond = prob.prepared.space, prob.prepared.conditions
    grid = space.grid
    hf0 = grid.spacing / factor
    fine = voxelize.Grid(origin=tuple(float(o) + float(s_) * hf0 for o, s_ in zip(grid.origin, shift)), spacing=hf0,
                         shape=tuple(int(n) * factor for n in grid.shape))
    if light:
        keep_c = np.asarray(cond.keep_cells, bool) if cond.keep_cells is not None else np.zeros(grid.shape, bool)
        return Case(name, prob, factor, grid, fine, None, None, keep_c,
                    float(prob.resolved.min_width.requested_mm), float(cond.allowable_mpa))
    keep = np.zeros(fine.shape, bool)
    for shape in prob.keep_shapes:
        v, f = finalize.tessellate_body(shape)[:2]
        soup = voxelize.TriangleSoup(positions=np.asarray(v, float), triangles=np.asarray(f),
                                     face_index=np.zeros(len(f), dtype=np.int64))
        keep |= voxelize.occupancy(soup, fine, allow_empty=True)[0]
    keep_c = np.asarray(cond.keep_cells, bool) if cond.keep_cells is not None else np.zeros(grid.shape, bool)
    allowed_c = ndimage.binary_dilation(space.mask | keep_c, iterations=1)
    if any(float(s_) != 0.0 for s_ in shift):
        # 原点をずらした細格子のセル中心で、探索格子(ずらさない)の許可域を引く。shift=0 の refine と一致する
        ctr = [fine.centers_1d(a) for a in range(3)]
        idx = [np.clip(np.floor((ctr[a] - float(grid.origin[a])) / float(grid.spacing)).astype(int), 0, grid.shape[a] - 1)
               for a in range(3)]
        dom = allowed_c[np.ix_(*idx)]
    else:
        dom = refine(allowed_c, factor)
    c = Case(name, prob, factor, grid, fine, keep, dom, keep_c,
             float(prob.resolved.min_width.requested_mm), float(cond.allowable_mpa), tuple(float(s_) for s_ in shift))
    X, Y, Z = c.centers()
    c.domain &= ~physical_exclusion(name, X, Y, Z)
    for shape in prob.exclude_shapes or ():
        # 除外ソリッド(モデルが持つ置けない所)。中心が中に入るセルだけ外す。はみ出した面は採点の finalize が引く
        # (セル単位で膨らませると、粗い格子では厚さ 5 mm のボスの周りが全部消えて保持がつながらなかった)
        v, f = finalize.tessellate_body(shape)[:2]
        soup = voxelize.TriangleSoup(positions=np.asarray(v, float), triangles=np.asarray(f),
                                     face_index=np.zeros(len(f), dtype=np.int64))
        c.domain &= ~voxelize.occupancy(soup, fine, allow_empty=True)[0]
    c.domain |= keep
    return c


def strength(case: Case, material_f: np.ndarray, want_field: bool = True, tilt_deg: float | None = None,
             adjoint: bool = False) -> dict:
    """採点の final_check.inspect の強度部分を、メッシュを経ずに細格子の材料から直接解く。

    戻り値: sf / top / peak と、want_field なら drive(細格子全体、部材域セルの駆動応力 MPa、他は nan)。
    駆動応力 = 露出面があればその面中心 von Mises の最大、なければ要素中心 von Mises。
    """
    F = case.factor
    grid, cond = case.grid, case.prob.prepared.conditions
    idx = np.argwhere(material_f)
    clo = np.clip(idx.min(0) // F - 1, 0, grid.shape)
    chi = np.clip(idx.max(0) // F + 2, 0, grid.shape)
    lo, hi = clo * F, chi * F
    material = material_f[lo[0]:hi[0], lo[1]:hi[1], lo[2]:hi[2]]
    h = float(grid.spacing)
    fine = voxelize.Grid(origin=tuple(float(o) + h * int(i) + float(s_) * h / F for o, i, s_ in zip(grid.origin, clo, case.shift)),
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
    if not acceptance.rigid_body_constrained(material, fixed):
        return dict(sf=None, reason="rigid")
    import fastfem
    # 大きい系(hanger の採点格子)は PARDISO の分解が 4 GB を超えるので、順問題だけなら AMG で解く
    big = int(material.sum()) > AMG_CELLS and not adjoint and not tilt_deg
    try:
        solve = fastfem.solve_material_amg if big else fastfem.solve_material
        model, u, scale, fac = solve(material, fine, fixed, load, youngs_modulus_mpa=cond.youngs_modulus_mpa)
    except Exception as e:  # noqa: BLE001
        return dict(sf=None, reason=f"solve:{e}"[:80])
    faces = stress.exposed_face_von_mises(model, u, material, scale, cells=region)
    vals = faces[np.isfinite(faces)]
    top = final_check.top_area_value(vals, final_check.TOP_AREA_MM2, fine.spacing)
    out = dict(sf=case.allowable / top, top=float(top), peak=float(vals.max()),
               cells=int(material_f.sum()))
    if want_field:
        cell_vm = stress.element_stress(model, u).scaled(scale).von_mises
        fmax = np.nanmax(np.where(np.isfinite(faces), faces, -1.0), axis=-1)
        d = np.where(fmax > 0, fmax, cell_vm)
        d = np.where(region, d, np.nan)
        full = np.full(material_f.shape, np.nan)
        full[lo[0]:hi[0], lo[1]:hi[1], lo[2]:hi[2]] = d
        out["drive"] = full
    if adjoint:
        sens, jp = adjoint_sensitivity(model, u, material, region, scale, fac)
        out["J"] = float(jp)
        full = np.full(material_f.shape, np.nan)
        full[lo[0]:hi[0], lo[1]:hi[1], lo[2]:hi[2]] = np.where(material & ~keep, sens, np.nan)
        out["sens"] = full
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
            m2 = fem.Model(*material.shape, fixed_dofs=fx, load=ld, extra_fixed_dofs=model.fixed, active_mask=material)
            ue = fac.solve(m2.f[None, :])[0]
            for sg in (1.0, -1.0):
                ft = stress.exposed_face_von_mises(model, c * u + sg * sn * ue, material, scale, cells=region)
                worst = ft if worst is None else np.fmax(worst, ft)
        tv = worst[np.isfinite(worst)]
        out["sf_tilt"] = case.allowable / final_check.top_area_value(tv, final_check.TOP_AREA_MM2, fine.spacing)
    fac.free()
    return out


def mesh_from_field(case: Case, field: np.ndarray, material: np.ndarray):
    """細格子のセル中心の値 field(負が内側)から、符号が material と一致する面を切る。

    層をまたぐ契約: 採点はメッシュをセル中心で占有化して解くので、中心の符号を material に揃えないと
    採点の形と自分が解いた形が食い違う。|値| を eps 以上へずらすのは、頂点が格子点のすぐ脇に来た細い三角形が、
    座標の大きい題材(hanger、-260 mm)では float32 で潰れて finalize に落とされたため(1e-3 で落ち、0.05 で通る)。
    """
    from skimage import measure
    eps = 0.05
    Fv = np.where(material, np.minimum(field, -eps), np.maximum(field, eps))
    Fv = np.pad(Fv, 1, constant_values=1.0)
    hf = case.fine.spacing
    v, f, _n, _ = measure.marching_cubes(Fv, level=0.0, spacing=(hf, hf, hf))
    v = v + np.asarray(case.fine.origin) + 0.5 * hf - hf
    f = f.astype(np.int64)
    a, b, c = v[f[:, 0]], v[f[:, 1]], v[f[:, 2]]
    if np.einsum("ij,ij->i", a, np.cross(b, c)).sum() < 0:
        f = f[:, ::-1].copy()
    return v, f


PNORM = float(__import__("os").environ.get("LS_PNORM", "8"))


def adjoint_sensitivity(model, u, material, region, scale, fac) -> np.ndarray:
    """J = 部材域の露出面の面中心 von Mises の p ノルム。各材料セル e について g_e = −dJ/dρ_e(SIMP、ρ=1)を返す。

    g_e > 0 はそのセルが J を下げている(消すと応力が上がる)、g_e < 0 は居るせいで J が上がっている
    (不静定で荷重を引き込んでいる)。露出面の入れ替わり(陽な項)は無視する一次近似。
    """
    from duocad.topopt import fem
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
        dJ = (vm / J) ** (PNORM - 1.0)                      # dJ/dvm
        ge = (dJ[:, None] * dvm) @ DB * sf                   # (n,24)
        np.add.at(g, edof[exposed], ge)
    g[model.fixed] = 0.0
    lam = fac.solve(g[None, :])[0]
    # dK/dρ = penal·(E−emin)·ke(ρ=1)。g_e = −dJ/dρ_e = λ_eᵀ (dK/dρ) u_e
    le = lam[model.edof]
    ke = model.ke
    allu = np.asarray(u, float)[model.edof]
    val = stress.PENAL * (model.E - model.emin) * np.einsum("ij,jk,ik->i", le, ke, allu)
    out = np.zeros(material.size)
    act = material.ravel()
    out[act] = val[act]
    return out.reshape(material.shape), J

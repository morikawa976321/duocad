"""coresdf 3回目: proto_sdf_remodel(芯骨格つき連続 SDF)を、除外・0.5 mm 格子・最小幅つきの採点に通るよう直した版。

proto との違い(すべて引数で外せる。外すと該当部分は proto と同じ):
  true_geom   保持・除外の境を CAD の本物の形からの距離で持つ(proto は粗格子の階段)。
  finish      探索のあとに、採点と同じ強度計算(メッシュ → finalize → 0.667 mm 占有化 → PARDISO)を使って
              芯の割合を二分探索し、安全率 2.0 ちょうどへ詰める。0.5 mm の格子と最小幅も確かめる。
  width_fix   幅不足の中軸点を final_width と同じ判定で拾い、その周りを太らせる。
アブレーション用: element("h8i9"|"h8")、lateral_eps(0 で荷重の円錐なし)、backbone(False で Steiner 骨格なし)、
  monotone(True で芯の更新が削る一方向だけ)。
"""
from __future__ import annotations

import math
import sys
import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import scipy.ndimage as ndi
import scipy.sparse.linalg as spla

ROOT = Path(__file__).resolve().parents[1]
for p in (ROOT / "topopt_checks" / "sdf_remodel", ROOT / "r3", ROOT):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from bench_common import ProblemInstance, orthogonal_axes  # noqa: E402
from h8i9_fem import h8i9_operators  # noqa: E402
from proto_sdf_remodel import (DesignGraph, RemodelCandidate, exact_grid_sdf, faired_core_sdf,  # noqa: E402
                               resolve_core_pinches, sdf_to_world_mesh, smax_poly)
from duocad.topopt import acceptance, anchor, fem, final_check, final_width, finalize, stress  # noqa: E402
from duocad.topopt.material import POISSON_RATIO  # noqa: E402

import geo  # noqa: E402

LOG = lambda *a: print(*a, flush=True)  # noqa: E731


def h8_operators(nu: float = POISSON_RATIO):
    """標準 H8(非適合モードなし)の剛性と、6面中心の応力回復行列。h8i9_operators と同じ形で返す。"""
    ke = fem.element_stiffness(1.0, nu)
    d = fem.elasticity_matrix(1.0, nu)
    pts = [(-1.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, -1.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, -1.0), (0.0, 0.0, 1.0)]

    def db_at(xi, eta, zeta):
        dn = np.empty((8, 3))
        for l in range(8):
            s = fem.NODE_SIGNS[l]
            dn[l, 0] = 0.125 * s[0] * (1.0 + s[1] * eta) * (1.0 + s[2] * zeta)
            dn[l, 1] = 0.125 * (1.0 + s[0] * xi) * s[1] * (1.0 + s[2] * zeta)
            dn[l, 2] = 0.125 * (1.0 + s[0] * xi) * (1.0 + s[1] * eta) * s[2]
        return d @ fem.strain_displacement(dn * 2.0)

    return ke, np.stack([db_at(*p) for p in pts]), db_at(0.0, 0.0, 0.0)


def core_to_phi(core, ctx, *, r_extra=0.0, offset=0.0, boost=None):
    """proto の core_to_sdf_and_mask と同じ作りに、管の半径の足し(r_extra)、場の一様な持ち上げ(offset)、
    局所の持ち上げ(boost: phi に足す配列)を足したもの。戻りは (phi, fem_mask)。"""
    h, r_min = ctx.h, ctx.r_min
    sigma_cells = 0.65
    comp = ((sigma_cells * h) ** 2) / max(2.0 * r_min, h) * 0.45
    r_tube = r_min + comp + r_extra
    phi_struts = faired_core_sdf(core, ctx.design_mask, ctx.phi_design, ctx.essential_mask,
                                 ctx.min_clearance_mm, r_tube, h)
    r_fillet = max(0.85 * h, 0.72 * r_min)
    phi = smax_poly(phi_struts, ctx.phi_keep, r_fillet)
    phi = ndi.gaussian_filter(phi, sigma=sigma_cells)
    if boost is not None:
        phi = phi + boost
    if offset:
        phi = phi + offset
    design_mask, essential_mask, keep_mask = ctx.design_mask, ctx.essential_mask, ctx.keep_mask
    phi = np.where(keep_mask, np.maximum(phi, ctx.phi_keep), np.minimum(phi, ctx.phi_design))
    phi = np.minimum(phi, ctx.phi_cap)

    fem_mask = ((phi >= -0.15 * h) & design_mask) | essential_mask
    lbl, n_comp = ndi.label(fem_mask)
    if n_comp > 1:
        seeds = np.unique(lbl[essential_mask])
        seeds = seeds[seeds > 0]
        valid = np.isin(lbl, seeds)
        dropped = fem_mask & ~valid
        fem_mask = valid
        phi = np.where(dropped, np.minimum(phi, -0.5 * h), phi)
    filled = ndi.binary_fill_holes(fem_mask)
    void_cells = filled & ~fem_mask & design_mask
    if void_cells.any():
        fem_mask |= void_cells
        phi = np.where(void_cells, np.maximum(phi, 0.5 * h), phi)
    phi = np.where(essential_mask, np.maximum(phi, 0.45 * h), phi)
    phi = np.minimum(phi, ctx.phi_cap)

    pos = phi > 0.0
    lbl_p, n_cp = ndi.label(pos)
    if n_cp > 1:
        p_seeds = np.unique(lbl_p[essential_mask])
        p_seeds = p_seeds[p_seeds > 0]
        valid_p = np.isin(lbl_p, p_seeds)
        phi = np.where(pos & ~valid_p, -0.25 * h, phi)
        pos = valid_p
    filled_p = ndi.binary_fill_holes(pos)
    cav_p = filled_p & ~pos & design_mask
    if cav_p.any():
        phi = np.where(cav_p, 0.25 * h, phi)
        fem_mask |= cav_p
    return phi, fem_mask


@dataclass
class Ctx:
    h: float
    r_min: float
    grid: object
    design_mask: np.ndarray
    keep_mask: np.ndarray
    essential_mask: np.ndarray
    phi_design: np.ndarray
    phi_keep: np.ndarray
    phi_cap: np.ndarray
    min_clearance_mm: float
    safe_core: np.ndarray
    safe_non_keep: np.ndarray
    core_domain: np.ndarray
    graph: DesignGraph
    terminal_groups: list


def build_geometry(prob, space, cond, essential_mask, keep_mask, design_mask, h, true_geom, excl_margin):
    """(phi_design, phi_keep, phi_cap)。phi_cap は除外ソリッドの外側への距離 − 余白(除外が無ければ大きな値)で、
    場がこれを超えると、保持の面が除外と接する所で零の等値面が除外の中へ出る(保持側の値が大きいと内挿の零点が外へ寄る)。"""
    grid = space.grid
    phi_keep_vox = exact_grid_sdf(essential_mask, h)
    big = np.full(tuple(grid.shape), 1e3)
    if not true_geom:
        return exact_grid_sdf(design_mask, h), phi_keep_vox, big
    keep_sd = geo.signed_distance_of_shapes(prob.keep_shapes, grid)
    extra = essential_mask & ~keep_mask
    phi_keep = keep_sd if keep_sd is not None else phi_keep_vox
    if extra.any():
        phi_keep = np.maximum(phi_keep, exact_grid_sdf(extra, h))
    ex_sd = geo.signed_distance_of_shapes(prob.exclude_shapes, grid)
    if ex_sd is None:
        return exact_grid_sdf(design_mask, h), phi_keep, big
    obstacle = np.asarray(space.obstacle, bool)
    outer = design_mask | (obstacle & ndi.binary_dilation(design_mask, iterations=1))
    cap = -ex_sd - excl_margin
    phi_design = np.minimum(exact_grid_sdf(outer, h), cap)
    return phi_design, phi_keep, cap


class RealEval:
    """採点と同じ手順で完成形の強度と体積を測る(levelset の judge.py の写しを使う)。"""

    def __init__(self, case_name, grid):
        import judge
        self.judge = judge
        self.name = case_name
        self.grid = grid
        self.n_eval = 0
        self.seconds = 0.0

    def mesh(self, phi):
        return sdf_to_world_mesh(phi, self.grid, taubin_iters=3)

    def __call__(self, phi, factors=(3,), want_width=False):
        """factors が空でなければ強度を測る。factors の 3 は採点の公式格子(小さい題材は 0.667 mm、hanger は空きメモリと
        要素数で決まる分割数と割り増し)、4 は 0.5 mm(hanger は公式と同じ)。結果は sf3 / sf4。"""
        t0 = time.perf_counter()
        j = self.judge
        v, f = self.mesh(phi)
        out = {}
        try:
            v2, f2 = j.finalized(self.name, v, f)
        except Exception as e:  # noqa: BLE001 finalize が拒むメッシュは不合格として扱う
            self.seconds += time.perf_counter() - t0
            return dict(ok=False, reason=f"finalize:{e}"[:120])
        out["ok"] = True
        tri = v2[f2]
        out["vol"] = float(np.einsum("ij,ij->i", tri[:, 0], np.cross(tri[:, 1], tri[:, 2])).sum() / 6.0)
        if factors:
            is_small = self.name != "hanger90"
            if is_small:
                main = (3, 1.0)
            else:
                main = j.score_factor(self.name, v2, out["vol"])
            out["factor"] = main[0]
            out["sf3"] = j.sf_at(self.name, main[0], v2, f2, main[1])
            if 4 in factors:
                out["sf4"] = j.sf_at(self.name, 4, v2, f2, 1.0) if is_small else out["sf3"]
        if want_width:
            c = j.case_at(self.name, 1, light=True)
            out["width"] = final_width.measure(v2, f2, spacing=float(c.grid.spacing), required_mm=c.min_width)
        out["v"], out["f"] = v2, f2
        self.n_eval += 1
        self.seconds += time.perf_counter() - t0
        return out


def run_sdf_remodel(
    prob: ProblemInstance,
    *,
    case_name: str | None = None,
    n_steps: int = 18,
    polish_steps: int = 3,
    lateral_eps: float = 0.15,
    safety_margin: float = 1.15,
    element: str = "h8i9",
    backbone_on: bool = True,
    monotone: bool = False,
    true_geom: bool = True,
    excl_margin: float = 0.15,
    finish: bool = True,
    width_fix: bool = True,
    sf_target667: float = 2.10,
    sf_target05: float = 2.02,
    finish_evals: int = 16,
    width_gate: bool = True,
) -> dict:
    t_start = time.perf_counter()
    space = prob.prepared.space
    cond = prob.prepared.conditions
    grid = space.grid
    h = float(grid.spacing)
    shape = grid.shape
    design_mask = np.asarray(space.mask, dtype=bool)
    keep_mask = (np.asarray(cond.keep_cells, dtype=bool) & design_mask
                 if cond.keep_cells is not None else np.zeros(shape, dtype=bool))

    w_min = float(prob.resolved.min_width.requested_mm)
    r_min = 0.5 * w_min

    all_cond_faces = tuple(cond.fixed_faces) + tuple(cond.load_faces)
    face_node_lists = [anchor.face_node_ids(cond.table, f) for f in all_cond_faces]
    all_anchor_nodes = np.concatenate(face_node_lists) if face_node_lists else np.zeros(0, dtype=np.int64)
    boundary_1layer = stress.boundary_layer_cells(shape, all_anchor_nodes) & design_mask

    essential_mask = keep_mask.copy()
    active_on_keep = acceptance.active_nodes(essential_mask).ravel()
    uncovered = [n for n in all_anchor_nodes if not active_on_keep[n]]
    if uncovered:
        essential_mask |= stress.boundary_layer_cells(shape, np.asarray(uncovered, dtype=np.int64)) & design_mask

    phi_design, phi_keep, phi_cap = build_geometry(prob, space, cond, essential_mask, keep_mask, design_mask, h,
                                                   true_geom, excl_margin)

    min_clearance_mm = max(0.45 * h, r_min - 0.15 * h)
    safe_core = (phi_design >= min_clearance_mm) | essential_mask
    safe_non_keep = safe_core & ~essential_mask
    dist_into_keep = ndi.distance_transform_edt(essential_mask, sampling=h)
    keep_attach_collar = (essential_mask & (dist_into_keep <= max(1.6 * h, 0.65 * r_min))
                          & (phi_design >= min_clearance_mm))
    core_domain = safe_non_keep | keep_attach_collar

    graph = DesignGraph(design_mask)
    terminal_groups = []
    lbl_keep, n_keep_comp = ndi.label(essential_mask)
    for cid in range(1, n_keep_comp + 1):
        ids = graph.grid_to_id[lbl_keep == cid]
        ids = ids[ids >= 0]
        if ids.size > 0:
            terminal_groups.append(ids)
    for fnodes in face_node_lists:
        fcells = stress.boundary_layer_cells(shape, fnodes) & essential_mask
        ids = graph.grid_to_id[fcells]
        ids = ids[ids >= 0]
        if ids.size > 0:
            terminal_groups.append(ids)

    ctx = Ctx(h=h, r_min=r_min, grid=grid, design_mask=design_mask, keep_mask=keep_mask,
              essential_mask=essential_mask, phi_design=phi_design, phi_keep=phi_keep, phi_cap=phi_cap,
              min_clearance_mm=min_clearance_mm, safe_core=safe_core, safe_non_keep=safe_non_keep,
              core_domain=core_domain, graph=graph, terminal_groups=terminal_groups)

    ke_im, db_faces_im, _ = h8i9_operators(1.0) if element == "h8i9" else h8_operators()
    fixed_dofs = cond.table.fixed_dofs(cond.fixed_faces)

    def _make_rhs(forces_seq):
        return sum(cond.table.load_vector([face], forces_seq[idx]) for idx, face in enumerate(cond.load_faces))

    f_nom = _make_rhs(cond.forces)
    basis_rhs = [f_nom]
    if lateral_eps > 0.0:
        f_e1_seq, f_e2_seq = [], []
        for fvec in cond.forces:
            fv = np.asarray(fvec, dtype=float)
            mag = float(np.linalg.norm(fv))
            e1, e2 = orthogonal_axes(fv)
            f_e1_seq.append(tuple(float(x) for x in (mag * e1)))
            f_e2_seq.append(tuple(float(x) for x in (mag * e2)))
        basis_rhs.append(_make_rhs(tuple(f_e1_seq)))
        basis_rhs.append(_make_rhs(tuple(f_e2_seq)))
    rhs_matrix = np.stack(basis_rhs, axis=0)

    cone_angles = [0.25 * math.pi * k for k in range(8)]
    member_exclude = keep_mask | boundary_1layer
    allowable = float(cond.allowable_mpa)
    target_sf = float(prob.resolved.options.target_safety_factor)
    req_sf = target_sf * safety_margin

    psi = np.where(design_mask, 1.0, 0.0)
    candidates: list[RemodelCandidate] = []
    cores: list[np.ndarray] = []
    fem_solves = 0
    struct26 = ndi.generate_binary_structure(3, 3)

    def exposed_face_mask_6(active):
        padded = np.pad(active, 1, mode="constant", constant_values=False)
        return np.stack([~padded[:-2, 1:-1, 1:-1], ~padded[2:, 1:-1, 1:-1], ~padded[1:-1, :-2, 1:-1],
                         ~padded[1:-1, 2:, 1:-1], ~padded[1:-1, 1:-1, :-2], ~padded[1:-1, 1:-1, 2:]], axis=-1)

    def solve_and_update(fem_mask, psi_cur, beta=0.55):
        nonlocal fem_solves
        extra_fixed = anchor.floating_dofs(fem_mask)
        m = fem.Model(shape[0], shape[1], shape[2], fixed_dofs=fixed_dofs, load=rhs_matrix[0],
                      extra_fixed_dofs=extra_fixed, active_mask=fem_mask)
        m.ke = ke_im
        rho = fem_mask.astype(np.float64)
        chosen_solver = "direct" if 0 < int(m.free.size) <= 28_000 else "cg"
        prep = m.prepare(rho, 1.0, solver=chosen_solver)
        if prep.solver == "direct":
            ff_mat = rhs_matrix[:, m.free].T
            u_free_mat = spla.spsolve(prep.kf.tocsc(), ff_mat)
            if u_free_mat.ndim == 1:
                u_free_mat = u_free_mat[:, None]
            u_basis = np.zeros((len(rhs_matrix), m.ndof), dtype=np.float64)
            u_basis[:, m.free] = u_free_mat.T
        else:
            u_basis = prep.solve(rhs_matrix, cg_rtol=1e-7)
        fem_solves += 1

        stress_factor = 1.0 / (h * h)
        active_flat = np.flatnonzero(fem_mask.ravel())
        exp_6 = exposed_face_mask_6(fem_mask).reshape(-1, 6)[active_flat]
        db36 = db_faces_im.reshape(36, 24).T
        t_nom = (u_basis[0][m.edof[active_flat]] @ db36).reshape(-1, 6, 6) * stress_factor
        vm_faces_nom = stress.von_mises(t_nom)
        vm_nom = np.zeros(m.nele, dtype=np.float64)
        vm_nom[active_flat] = vm_faces_nom.max(axis=1)
        vm_nom = vm_nom.reshape(shape)

        vm_faces_env = vm_faces_nom.copy()
        if len(u_basis) == 3:
            t_e1 = (u_basis[1][m.edof[active_flat]] @ db36).reshape(-1, 6, 6) * stress_factor
            t_e2 = (u_basis[2][m.edof[active_flat]] @ db36).reshape(-1, 6, 6) * stress_factor
            for ang in cone_angles:
                t_cone = t_nom + lateral_eps * (math.cos(ang) * t_e1 + math.sin(ang) * t_e2)
                vm_faces_env = np.maximum(vm_faces_env, stress.von_mises(t_cone))
        vm_max_env = np.zeros(m.nele, dtype=np.float64)
        vm_max_env[active_flat] = vm_faces_env.max(axis=1)
        vm_max_env = vm_max_env.reshape(shape)

        mem_reg = fem_mask & ~member_exclude
        if not mem_reg.any():
            mem_reg = fem_mask
        mem_on_act = mem_reg.ravel()[active_flat]
        exp_mem = exp_6[mem_on_act]
        nom_exp_vals = vm_faces_nom[mem_on_act][exp_mem]
        env_exp_vals = vm_faces_env[mem_on_act][exp_mem]
        penalty = final_check.coarse_penalty(h)
        if nom_exp_vals.size > 0:
            s_nom = final_check.top_area_value(nom_exp_vals, final_check.TOP_AREA_MM2, h) * penalty
            s_rob = final_check.top_area_value(env_exp_vals, final_check.TOP_AREA_MM2, h) * penalty
        else:
            s_nom = float(vm_nom[mem_reg].max()) * penalty
            s_rob = float(vm_max_env[mem_reg].max()) * penalty
        est_sf_nom = allowable / max(s_nom, 1e-9)
        est_sf_rob = allowable / max(s_rob, 1e-9)

        mem_cap = float(np.percentile(vm_max_env[mem_reg], 99.5)) * 1.25 if mem_reg.any() else 1.0
        stim_active = np.minimum(vm_max_env, max(mem_cap, 1e-6))
        stim_active = 0.7 * stim_active + 0.3 * np.minimum(vm_nom, max(mem_cap, 1e-6))
        d_to_act, act_idx = ndi.distance_transform_edt(~fem_mask, sampling=h, return_indices=True)
        nearest_stim = stim_active[act_idx[0], act_idx[1], act_idx[2]]
        decay = np.exp(-0.5 * (d_to_act / max(0.80 * r_min, h)) ** 2)
        stim_extended = np.where(fem_mask, stim_active, nearest_stim * decay * 0.85)
        stim_smooth = ndi.gaussian_filter(stim_extended, sigma=max(1.30, 0.75 * r_min / h))
        stim_smooth = np.where(design_mask, stim_smooth, 0.0)
        ref_scale = float(np.percentile(stim_smooth[fem_mask], 90.0)) if fem_mask.any() else 1.0
        stim_norm = stim_smooth / max(ref_scale, 1e-12)
        psi_next = (1.0 - beta) * psi_cur + beta * (stim_norm ** 0.85)
        psi_next = np.where(design_mask, np.maximum(psi_next, 1e-4), 0.0)
        return psi_next, est_sf_nom, est_sf_rob

    def make_core(psi_, c_frac_, prev_core=None):
        """psi と芯の割合から芯(26連結の点群)を作る。proto のループ本体と同じ。"""
        if backbone_on:
            backbone = graph.steiner_backbone(psi_, safe_core, phi_design, h, terminal_groups)
        else:
            backbone = np.zeros(shape, dtype=bool)
        if c_frac_ <= 0.0 or not safe_non_keep.any():
            core = backbone.copy()
        else:
            pool_vals = psi_[safe_non_keep]
            tau = float(np.quantile(pool_vals, max(0.0, min(1.0, 1.0 - c_frac_))))
            raw_core = ((psi_ >= tau) & core_domain) | backbone
            raw_core = (ndi.binary_closing(raw_core, structure=struct26) & (core_domain | backbone)) | backbone
            if prev_core is not None:
                raw_core = raw_core & prev_core
            lbl_c, n_cc = ndi.label(raw_core | essential_mask, structure=struct26)
            if n_cc > 1:
                seed = (backbone | essential_mask) if backbone_on else essential_mask
                bb_lbls = np.unique(lbl_c[seed])
                bb_lbls = bb_lbls[bb_lbls > 0]
                core = np.isin(lbl_c, bb_lbls) & raw_core
            else:
                core = raw_core
            core = resolve_core_pinches(core, backbone, safe_core, r_min, h)
        return core

    def push(step, c_frac_, core, phi, mask, sf_nom, sf_rob):
        vol = float(mask.sum()) * (h ** 3)
        candidates.append(RemodelCandidate(step=step, vol_fraction=float(c_frac_), fem_cells=int(mask.sum()),
                                           fem_volume_mm3=vol, est_nominal_sf=sf_nom, est_robust_sf=sf_rob,
                                           specific_strength=sf_rob / (vol / 1000.0), phi=phi, fem_mask=mask))
        cores.append(core)

    # ---- 探索(proto と同じ 22 解) ----
    c0 = core_domain.copy()
    if backbone_on:
        c0 |= graph.steiner_backbone(psi, safe_core, phi_design, h, terminal_groups)
    phi0, mask0 = core_to_phi(c0, ctx)
    psi, sf_nom0, sf_rob0 = solve_and_update(mask0, psi, beta=0.80)
    push(0, 1.0, c0, phi0, mask0, sf_nom0, sf_rob0)

    effective_req_sf = req_sf if sf_nom0 >= req_sf else 0.90 * sf_nom0
    c_frac = 0.36
    total_iters = n_steps + polish_steps
    prev_core = None
    for step_idx in range(1, total_iters + 1):
        prev_sf = candidates[-1].est_nominal_sf
        if step_idx > 1:
            if prev_sf >= effective_req_sf:
                ratio = min(max(0.70, (effective_req_sf / max(prev_sf, 1e-6)) ** 0.42), 0.92)
                c_frac = max(0.0, c_frac * ratio - 0.0015)
            elif monotone:
                break
            else:
                grow = min(1.30, (effective_req_sf / max(prev_sf, 1e-6)) ** 0.35)
                c_frac = min(0.75, max(c_frac * grow, c_frac + 0.006))
        core = make_core(psi, c_frac, prev_core if monotone and step_idx > 1 else None)
        if monotone:
            prev_core = core
        phi_t, mask_t = core_to_phi(core, ctx)
        beta_t = 0.55 if step_idx <= n_steps else 0.40
        psi, sf_nom, sf_rob = solve_and_update(mask_t, psi, beta_t)
        push(step_idx, c_frac, core, phi_t, mask_t, sf_nom, sf_rob)

    feasible = [c for c in candidates if c.est_nominal_sf >= req_sf]
    selection_mode = "target_sf_met"
    if feasible:
        best = min(feasible, key=lambda c: c.fem_volume_mm3)
    else:
        feasible_raw = [c for c in candidates if c.est_nominal_sf >= target_sf]
        if feasible_raw:
            best = min(feasible_raw, key=lambda c: c.fem_volume_mm3)
            selection_mode = "target_sf_tight"
        else:
            max_sf = max(c.est_nominal_sf for c in candidates)
            near_peak = [c for c in candidates if c.est_nominal_sf >= 0.88 * max_sf]
            best = max(near_peak, key=lambda c: c.specific_strength)
            selection_mode = "pareto_knee_overload_fallback"
    best_phi, best_mask = best.phi, best.fem_mask
    search_seconds = time.perf_counter() - t_start
    extra = dict(search_seconds=round(search_seconds, 1), loop_best_step=best.step)

    # ---- 仕上げ ----
    if finish and case_name:
        t_fin = time.perf_counter()
        ev = RealEval(case_name, grid)
        trace = []
        psi_f = psi
        boost = None

        def realize(c, r_extra=0.0, boost_=None):
            core = make_core(psi_f, c)
            phi, mask = core_to_phi(core, ctx, r_extra=r_extra, boost=boost_)
            return core, phi, mask

        def judge_c(c, tag=""):
            core, phi, mask = realize(c, boost_=boost)
            r = ev(phi, factors=(3,), want_width=False)
            rec = dict(c=round(c, 5), tag=tag, ok=r["ok"], sf3=r.get("sf3"), vol=r.get("vol"))
            trace.append(rec)
            LOG("  finish eval", rec)
            return r, phi, mask, core

        # 出発点: 探索の最良の c
        c_mid = best.vol_fraction
        r, phi_c, mask_c, core_c = judge_c(c_mid, "start")
        sf = r.get("sf3") if r["ok"] else None
        feas = (lambda s: s is not None and s >= sf_target667)
        lo_c, hi_c = None, None  # lo: 不足、hi: 足りる
        if feas(sf):
            hi_c = c_mid
            hi_pack = (r, phi_c, mask_c, core_c)
            c = c_mid
            for _ in range(9):
                c = c * 0.8
                r, phi_c, mask_c, core_c = judge_c(c, "down")
                s = r.get("sf3") if r["ok"] else None
                if feas(s):
                    hi_c, hi_pack = c, (r, phi_c, mask_c, core_c)
                else:
                    lo_c = c
                    break
        else:
            lo_c = c_mid
            c = c_mid
            hi_pack = None
            for _ in range(5):
                c = min(c * 1.3 + 0.004, 0.9)
                r, phi_c, mask_c, core_c = judge_c(c, "up")
                s = r.get("sf3") if r["ok"] else None
                if feas(s):
                    hi_c, hi_pack = c, (r, phi_c, mask_c, core_c)
                    break
                lo_c = c
        used = len(trace)
        while hi_c is not None and lo_c is not None and used < finish_evals and abs(hi_c - lo_c) > 0.0012:
            c = 0.5 * (hi_c + lo_c)
            r, phi_c, mask_c, core_c = judge_c(c, "bisect")
            used += 1
            s = r.get("sf3") if r["ok"] else None
            if feas(s):
                hi_c, hi_pack = c, (r, phi_c, mask_c, core_c)
            else:
                lo_c = c
        if hi_pack is None:
            extra["finish"] = "no_feasible"
        else:
            r, phi_c, mask_c, core_c = hi_pack
            c_fin = hi_c
            # 0.5 mm 格子の安全率と幅を確かめ、足りなければ芯を少し増やして取り直す
            for attempt in range(4):
                if width_fix:
                    phi_w, mask_w, wrec = fix_width(ev, ctx, phi_c, case_name, sf_target05, sf_target667)
                else:
                    phi_w, mask_w, wrec = phi_c, mask_c, []
                rr = ev(phi_w, factors=(3, 4), want_width=True)
                ok = (rr["ok"] and rr["sf3"] is not None and rr["sf4"] is not None
                      and rr["sf3"] >= 2.0 * 1.003 and rr["sf4"] >= sf_target05
                      and (rr["width"]["status"] == "pass" or not width_gate))
                trace.append(dict(final_try=attempt, c=round(c_fin, 5), ok=bool(rr["ok"]), sf3=rr.get("sf3"),
                                  sf4=rr.get("sf4"), vol=rr.get("vol"),
                                  width=None if not rr["ok"] else rr["width"]["status"]))
                LOG("  finish final", trace[-1])
                best_phi, best_mask = phi_w, mask_w
                if ok:
                    break
                c_fin = c_fin * 1.1 + 0.002
                core_c, phi_c, mask_c = realize(c_fin)
            extra["finish"] = dict(c=c_fin, sf3=rr.get("sf3"), sf4=rr.get("sf4"), vol=rr.get("vol"), ok=bool(ok))
            extra["width"] = wrec
        extra["finish_trace"] = trace
        extra["finish_seconds"] = round(time.perf_counter() - t_fin, 1)
        extra["real_evals"] = ev.n_eval
        search_seconds = time.perf_counter() - t_start

    verts_world, faces = sdf_to_world_mesh(best_phi, grid, taubin_iters=3)
    best_out = RemodelCandidate(step=best.step, vol_fraction=best.vol_fraction, fem_cells=int(best_mask.sum()),
                                fem_volume_mm3=float(best_mask.sum()) * h ** 3, est_nominal_sf=best.est_nominal_sf,
                                est_robust_sf=best.est_robust_sf, specific_strength=0.0, phi=best_phi, fem_mask=best_mask)
    return {
        "verts_world": verts_world, "faces": faces, "fem_mask": best_mask, "chosen": best_out,
        "selection_mode": selection_mode, "fem_solves": fem_solves,
        "search_seconds": round(time.perf_counter() - t_start, 2), "extra": extra,
        "trajectory_summary": [
            dict(step=c.step, core_frac=round(c.vol_fraction, 4), fem_vol_mm3=round(c.fem_volume_mm3, 1),
                 est_nom_sf=round(c.est_nominal_sf, 3), est_rob_sf=round(c.est_robust_sf, 3))
            for c in candidates],
    }


def fix_width(ev, ctx, phi, case_name, sf_target05, sf_target667, rounds=3):
    """幅不足の中軸点(採点と同じ final_width の判定)の周りへ、要求の太さの球を足して場を持ち上げる。足したあと、
    また測って、不足が無くなるまで(最大 rounds 回)繰り返す。戻りは (phi, fem_mask, 記録)。"""
    import widthloc
    j = ev.judge
    c = j.case_at(case_name, 1, light=True)
    req = float(c.min_width)
    h = ctx.h
    X, Y, Z = np.meshgrid(*[np.asarray(ctx.grid.origin[a]) + (np.arange(ctx.grid.shape[a]) + 0.5) * h for a in range(3)],
                          indexing="ij")
    cc = np.stack([X.ravel(), Y.ravel(), Z.ravel()], axis=1)
    from scipy.spatial import cKDTree
    rec = []
    pts_all = np.zeros((0, 3))
    cur = phi
    for k in range(rounds + 1):
        r = ev(cur, factors=(), want_width=False)
        if not r["ok"]:
            rec.append(dict(round=k, ok=False))
            break
        wd, ct, hs = widthloc.medial_widths(r["v"], r["f"], c.grid.spacing, req)
        thin = wd < req - hs
        thin_strict = wd < req - 0.5 * hs
        rec.append(dict(round=k, thin=int(thin.sum()), thin_strict=int(thin_strict.sum()),
                        min_width=float(wd.min()) if len(wd) else None, vol=r.get("vol")))
        LOG("  width eval", rec[-1])
        if not thin_strict.any() or k == rounds:
            break
        pts_all = np.vstack([pts_all, ct[thin_strict]])
        d, _ = cKDTree(pts_all).query(cc)
        sphere = (0.5 * req + 0.30 - d).reshape(ctx.grid.shape)
        sphere = np.minimum(sphere, ctx.phi_design)
        cur = np.where(ctx.keep_mask, cur, np.maximum(cur, sphere))
    mask = ((cur >= -0.15 * h) & ctx.design_mask) | ctx.essential_mask
    return cur, mask, rec

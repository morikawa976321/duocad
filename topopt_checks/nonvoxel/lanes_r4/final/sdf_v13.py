"""corec11(sdf_v13、12/21): corec10(sdf_v12)+ 管の場を設計空間の外のマスにも求めてから、ぼかす(core_to_phi)。
proto の faired_core_sdf は設計空間の外を -1e6 のまま返す。それと保持の場の大きい方(保持から遠いほど大きな負の値)をぼかすので、
設計空間の縁では材料が削られ、幅が最小幅ぎりぎりの通り道では消えた(kb11 は骨組みが 2 つに分かれ、ほぼ全部埋めるまでつながらなかった)。
corec9(sdf_v11、12/20): corec8 + 見積もりの合わせ直し(recal)。探索の安全率(1/1 格子)は実測より低く出て(k6 で 2.3 に対し 4.7)、重い所で骨組みが決まっていた。実測との比で目標を直し、軽い量で探索を続け、軽い方の骨組みを仕上げる。
corec8(sdf_v10、12/20): corec7 + 仕上げの最後の局所補強(reinforce)。15° の目標にわずかに届かない軽い形を、応力の高い面の周りだけ太らせて通す。
芯骨格の改良版(傾き込み)。corec7(sdf_v9、12/20): 幅の直しの球を小さく(0.5*req+0.30)始め、同じ所がまた細いと出たときだけ req − w/2 にする。
corec5(sdf_v7、12/20): 細かい格子の試しが落ちた q と通った q で挟まれたら、その間を補間して 2 回まで詰める。
corec4(sdf_v6、12/20): 幅を直す球の半径を細い点ごとに「要求 − 今の厚さの半分」にし(縁で半分切られても届く)、
軽くする一歩で落ちたら合格した量との中点を1回だけ試す。
lanes/coresdf/r3/sdf_v2.py から、
  1) 傾いた荷重(15°まで)でも安全率 2.0  2) 合否を採点と同じ細かさで確かめる  3) 足りなければ量を増やしてやり直し、必ず形を出す
の3点を足したもの。以下は元の説明。

coresdf 3回目: proto_sdf_remodel(芯骨格つき連続 SDF)を、除外・0.5 mm 格子・最小幅つきの採点に通るよう直した版。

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

ROOT = Path(__file__).resolve().parents[1] / "coresdf"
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
import tiltlib  # noqa: E402  wrap.py が先に読み込んでおく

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
    phi_struts = faired_core_sdf(core, np.ones_like(ctx.design_mask), ctx.phi_design, ctx.essential_mask,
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
    """完成形の強度(まっすぐ と 傾き 5/10/15°)・体積・幅を測る。粗い格子(0.75〜1.0 mm)で探し、採点の2格子(0.67・0.5 mm 以下)で確かめる。"""
    def __init__(self, case_name, grid):
        import judge
        self.judge, self.name, self.grid, self.n_eval, self.seconds = judge, case_name, grid, 0, 0.0
        h = float(grid.spacing); self.fine = tuple(sorted({math.ceil(h / .67 - 1e-9), math.ceil(h / .5 - 1e-9)})); self.coarse = max(2, math.ceil(h - 1e-9))   # 探す間は 0.75〜1.0 mm

    def mesh(self, phi): return sdf_to_world_mesh(phi, self.grid, taubin_iters=3)

    def __call__(self, phi, factors=(3,), want_width=False, n_az=8):
        """結果の sf は {分割数: {0: まっすぐ, 5:, 10:, 15: その傾きまでの最悪}}。格子の粗さの割り増しは外して返す。"""
        t0 = time.perf_counter(); j = self.judge; v, f = self.mesh(phi); out = {}
        try: v2, f2 = j.finalized(self.name, v, f)
        except Exception as e:  # noqa: BLE001
            self.seconds += time.perf_counter() - t0
            return dict(ok=False, reason=f"finalize:{e}"[:120])
        tri = v2[f2]; out.update(ok=True, vol=float(np.einsum("ij,ij->i", tri[:, 0], np.cross(tri[:, 1], tri[:, 2])).sum() / 6.0), sf={})
        c = j.case_at(self.name, 1, light=True)
        lo, hi = final_check._crop(c.prob.prepared.space.grid, v2); kmax = max(1, int((final_check.MAX_FINE_ELEMENTS / max(1, int(np.prod(hi - lo)))) ** (1 / 3) + 1e-9))
        for k in factors:
            try:   # 分割数は採点と同じく細格子の要素数 800 万で頭打ち(頭打ちが無いと hanger で 16 GB を超えた)。結果は k の欄に入れる
                r = tiltlib.tilt_report(c.prob, v2, f2, factor=min(k, kmax), n_az=n_az, solver="pardiso"); p = r["penalty"]
                out["sf"][k] = {0: r["nominal"] * p, **{int(a): r["cone"][str(a)] * p for a in (5, 10, 15)}}
            except Exception as e:  # noqa: BLE001
                out.update(ok=False, reason=f"solve:{type(e).__name__}:{e}"[:160])
                if isinstance(e, MemoryError): raise
                break
        if want_width and out["ok"]: out["width"] = final_width.measure(v2, f2, spacing=float(c.grid.spacing), required_mm=c.min_width)
        out["v"], out["f"] = v2, f2; self.n_eval += 1; self.seconds += time.perf_counter() - t0
        return out


RECAL, RECAL_STEPS = 2, 12   # 見積もりの合わせ直しの回数と、1 回の探索の歩数(自分で置いた値)
LACK_MIN = 0.85   # 自分で置いた値。これより足りない形は、局所ではなく全体の量(q)で直す


def eval_hot(ev, phi, alpha, n_az=24):
    """RealEval の細かい格子の評価と同じ値に、目標の応力(許容 / 2)の 0.97 倍を超える面の位置 hot と比 util(傾き alpha までの最悪方向)を付けて返す。"""
    j = ev.judge; v, f = ev.mesh(phi)
    try: v2, f2 = j.finalized(ev.name, v, f)
    except Exception as e: return dict(ok=False, reason=f"finalize:{e}"[:120])  # noqa: BLE001
    tri = v2[f2]; c = j.case_at(ev.name, 1, light=True); out = dict(ok=True, vol=float(np.einsum("ij,ij->i", tri[:, 0], np.cross(tri[:, 1], tri[:, 2])).sum() / 6.0), sf={}); hot, util = [], []
    lo, hi = final_check._crop(c.prob.prepared.space.grid, v2); kmax = max(1, int((final_check.MAX_FINE_ELEMENTS / max(1, int(np.prod(hi - lo)))) ** (1 / 3) + 1e-9))
    for k in ev.fine:
        try:
            s = tiltlib.fine_setup(c.prob, v2, f2, min(k, kmax)); fine, mat, tb, cond = s["fine"], s["material"], s["table"], s["cond"]; f0 = sum(tb.load_vector([x], cond.forces[i]) for i, x in enumerate(cond.load_faces))
            m = fem.Model(*mat.shape, fixed_dofs=tb.fixed_dofs(cond.fixed_faces), load=f0, extra_fixed_dofs=anchor.floating_dofs(mat), active_mask=mat); U, _ = tiltlib.solve3(m, mat, np.stack([f0, *tiltlib.tilted_loads(tb, cond.load_faces, cond.forces)]), "pardiso")
            T, ids = tiltlib.exposed_face_tensors(m, U, mat, s["region"], stress.UnitScale(element_mm=float(fine.spacing), load_n=1.0, youngs_modulus_mpa=float(cond.youngs_modulus_mpa), solved_load=1.0, solved_youngs_modulus=float(m.E)))
        except Exception as e:  # noqa: BLE001
            if isinstance(e, MemoryError): raise
            return dict(ok=False, reason=f"solve:{type(e).__name__}:{e}"[:160])
        al, n = float(cond.allowable_mpa), tiltlib.top_count(fine.spacing); W, meta = tiltlib.cone_weights(15.0, 5.0, n_az); sf = al / tiltlib.top_values(T, W, n); th = np.array([x[0] for x in meta]); out["sf"][k] = {a: float(sf[th <= a + 1e-6].min()) for a in (0, 5, 10, 15)}
        W = W[(th <= alpha + 1e-6) & (sf < 2.06)]   # 足りない方向だけ
        if len(W):
            u = np.zeros(T.shape[1])
            for i in range(0, len(W), 4): u = np.maximum(u, stress.von_mises(np.einsum("kb,bnc->knc", W[i:i + 4], T)).max(axis=0))
            u /= al / 2.0; g = u > 0.97; face = ids[g] % 6; x = np.stack(np.unravel_index(ids[g] // 6, mat.shape), axis=1) + 0.5; x[np.arange(len(x)), face // 2] += np.where(face % 2 == 0, -0.5, 0.5)
            hot.append(np.asarray(fine.origin) + x * float(fine.spacing)); util.append(u[g])
    out["hot"] = np.concatenate(hot) if hot else np.zeros((0, 3)); out["util"] = np.concatenate(util) if util else np.zeros(0)
    out["width"] = final_width.measure(v2, f2, spacing=float(c.grid.spacing), required_mm=c.min_width); ev.n_eval += 1
    return out


def thicken_hot(phi, ctx, pts, util, req):
    """応力が目標を超える面の周りだけ、表面を外へずらす(場は mm の距離)。量は超えた割合から(0.10〜0.60 mm)、2.5 mm まで全量、6 mm で 0。探索格子が 2.5 mm なので、これより狭くすると場に載らない。"""
    from scipy.spatial import cKDTree
    if not len(pts): return phi
    h, sh = ctx.h, phi.shape; amt = np.clip(0.3 * req * (util - 1.0) + 0.10, 0.10, 0.60); c = np.argwhere(np.abs(phi) <= 2.5 * h); x = np.asarray(ctx.grid.origin) + (c + 0.5) * h
    d, i = cKDTree(pts).query(x, k=min(64, len(pts)), distance_upper_bound=6.0); d, i = d.reshape(len(x), -1), i.reshape(len(x), -1); ok = np.isfinite(d)
    a = np.where(ok, np.append(amt, 0.0)[i] * np.clip((6.0 - np.where(ok, d, 6.0)) / 3.5, 0.0, 1.0), 0.0).max(axis=1); out = phi.copy(); t = tuple(c.T); out[t] = np.minimum(phi[t] + a, np.maximum(phi[t], ctx.phi_design[t]))
    return np.where(ctx.keep_mask, phi, out)


def run_sdf_remodel(
    prob: ProblemInstance,
    *,
    case_name: str | None = None,
    n_steps: int = 18,
    polish_steps: int = 3,
    lateral_eps: float = math.tan(math.radians(15.0)),
    alpha0: float = 15.0,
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
        chosen_solver = "direct" if 0 < int(m.free.size) <= 28_000 else ("cg" if m.free.size <= 200_000 else "matrix_free")   # 組み立ては 1 活性セル約 12 KB(hanger120 で 8 GB)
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
        return psi_next, est_sf_rob, est_sf_rob   # 探索の量の調整も、傾き込みの安全率で行う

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
    # 量のつまみ q: 0.9 までは芯の割合、それより上は芯 0.9 のまま管を太らせて全部埋まるまで増やす。
    # 傾きは 15° から始め、全部埋めても届かないときだけ 10→5→0° へ下げる。届かない条件があっても、最後の形は必ず出す。
    t_fin = time.perf_counter(); ev = RealEval(case_name, grid); trace = []; NEED = {0: sf_target667, 5: 2.0, 10: 2.0, 15: 2.0}; QMAX = 1.5
    def realize(q):
        phi, mask = core_to_phi(make_core(psi, min(q, 0.9)), ctx, r_extra=max(0.0, q - 0.9) * 10.0 * h); return phi, mask
    def ratio(sf, al): return min(sf[a] / NEED[a] for a in (0, 5, 10, 15) if a <= al)
    seen, vols = {}, {}
    def coarse(q, tag):
        phi, mask = realize(q); r = ev(phi, factors=(ev.coarse,)); seen[q] = r["sf"].get(ev.coarse) if r["ok"] else None; vols[q] = r.get("vol")
        trace.append(dict(q=round(q, 4), tag=tag, vol=r.get("vol"), sf=seen[q], why=r.get("reason"))); LOG("  粗", trace[-1]); return seen[q]
    up = lambda q: min(q * 1.3 + 0.004, 0.9) if q < 0.9 else min(q + 0.15, QMAX)
    good = lambda s, al, bias=1.0: s is not None and ratio(s, al) >= bias
    alpha = float(alpha0); q = best.vol_fraction; s = coarse(q, "start")
    while not good(s, alpha) and q < QMAX: q = up(q); s = coarse(q, "up")
    if not good(s, alpha):
        ok_al = [a for a in (15, 10, 5, 0) if a <= alpha0 and any(good(x, a) for x in seen.values())]; alpha = ok_al[0] if ok_al else 0
    def settle(al, bias):
        """粗い格子で、傾き al・余裕 bias を満たす一番少ない q。無ければ一番強い q。"""
        hi = min([x for x, r in seen.items() if good(r, al, bias)], default=None)
        if hi is None:
            top = max(seen, default=0.0)
            while top < QMAX:
                top = up(top); r = coarse(top, "more")
                if good(r, al, bias): hi = top; break
            if hi is None: return max((x for x in seen if seen[x]), key=lambda x: ratio(seen[x], al), default=QMAX)
        lo = max([x for x, r in seen.items() if x < hi and not good(r, al, bias)], default=None); n = 0
        while lo is None and n < 9:
            x = hi * 0.8; n += 1
            if good(coarse(x, "down"), al, bias): hi = x
            else: lo = x
        while lo is not None and hi - lo > max(0.0015, 0.03 * hi) and n < 14:
            x = 0.5 * (hi + lo); n += 1
            if good(coarse(x, "half"), al, bias): hi = x
            else: lo = x
        return hi
    plans = []
    def keep_plan(tag, q_):
        if good(seen.get(q_), alpha) and vols.get(q_): plans.append((vols[q_], q_, psi, dict(seen), dict(vols), tag)); LOG("  骨組み", dict(tag=tag, q=round(q_, 4), vol=round(vols[q_]), sf={k: round(x, 2) for k, x in seen[q_].items()}))
    q0 = settle(alpha, 1.0); keep_plan("元の探索", q0)
    for rnd in range(RECAL if plans else 0):
        _, est, _ = solve_and_update(realize(q0)[1], psi, 0.0); cal = 2.0 * ratio(seen[q0], alpha) / max(est, 1e-6); goal = 2.06 / cal; psi_c, c_, sf_, ok_q = psi, q0, est, q0
        for _ in range(RECAL_STEPS):      # 元の探索と同じ量の上げ下げを、合わせ直した目標で続ける
            c_ = max(0.0, c_ * min(max(0.70, (goal / max(sf_, 1e-6)) ** 0.42), 0.92) - 0.0015) if sf_ >= goal else min(0.75, max(c_ * min(1.30, (goal / max(sf_, 1e-6)) ** 0.35), c_ + 0.006))
            psi_c, sf_, _ = solve_and_update(core_to_phi(make_core(psi_c, c_), ctx)[1], psi_c, 0.5)
            if sf_ >= goal: ok_q = c_
        psi = psi_c; seen.clear(); vols.clear(); q0 = ok_q; LOG("  合わせ直し", dict(round=rnd, est=round(est, 3), cal=round(cal, 3), goal=round(goal, 3), q=round(q0, 4)))
        while not good(coarse(q0, "recal"), alpha) and q0 < QMAX: q0 = up(q0)
        if not good(seen[q0], alpha): break
        q0 = settle(alpha, 1.0); keep_plan(f"合わせ直し{rnd + 1}", q0)
    if plans:
        _, _, psi, s_, v_, tag = min(plans, key=lambda p: p[0]); seen.clear(); vols.clear(); seen.update(s_); vols.update(v_); extra.update(plan=tag, plans=[(p[5], round(p[0])) for p in plans]); LOG("  採る骨組み", tag)
    if plans:      # corec10: 骨組みだけ作って止める。幅も採点の格子での安全率も確かめていない。続きは共通の仕上げ(shave2.py、方式名 s2-corec10)
        p_ = min(plans, key=lambda p: p[0]); phi_s, mask_s = realize(p_[1]); verts_world, faces = sdf_to_world_mesh(phi_s, grid, taubin_iters=3)
        extra.update(skeleton=dict(q=p_[1], vol=p_[0], tag=p_[5]), alpha=alpha, finish_trace=trace, finish_seconds=round(time.perf_counter() - t_fin, 1), real_evals=ev.n_eval)
        out_ = RemodelCandidate(step=best.step, vol_fraction=p_[1], fem_cells=int(mask_s.sum()), fem_volume_mm3=float(mask_s.sum()) * h ** 3, est_nominal_sf=best.est_nominal_sf, est_robust_sf=best.est_robust_sf, specific_strength=0.0, phi=phi_s, fem_mask=mask_s)
        return {"verts_world": verts_world, "faces": faces, "fem_mask": mask_s, "chosen": out_, "selection_mode": "skeleton", "fem_solves": fem_solves, "search_seconds": round(time.perf_counter() - t_start, 2), "extra": extra, "trajectory_summary": []}
    bias, last, finals, won, force, n_brk, tries = 1.0, None, [], None, None, 0, []
    for attempt in range(10):
        q = force if force is not None else settle(alpha, bias); force = None
        if won is not None and q >= won: break          # 軽くしようとして、もう変わらない
        if won is None and last is not None and q <= last: q = up(last) if last >= 0.9 else last * 1.05 + 0.002
        phi_q, _ = realize(q); phi_w, mask_w, wrec = fix_width(ev, ctx, phi_q, case_name, 0, 0); rr = ev(phi_w, factors=ev.fine, want_width=True, n_az=24)
        if rr["ok"]:
            r0 = min(x[0] for x in rr["sf"].values()) / 2.01; ra = min((min(x[a] for x in rr["sf"].values()) / 2.0 for a in (5, 10, 15) if a <= alpha), default=9.0); wid = rr["width"]["status"] == "pass"; lack = min(r0, ra)
        else: r0 = ra = lack = 0.0; wid = False
        win = lack >= 1.0 and wid
        trace.append(dict(final=attempt, q=round(q, 4), alpha=alpha, bias=round(bias, 3), ok=rr["ok"], why=rr.get("reason"), vol=rr.get("vol"), sf=rr.get("sf"), width=wid)); LOG("  細", trace[-1])
        finals.append(((win, -(rr.get("vol") or 1e12) if win else 0.0, r0 >= 1.0 and wid, min(r0, 1.0), ra), phi_w, mask_w, trace[-1]))
        tries.append((q, lack, wid, rr.get("vol") or 0.0, win))
        wins = [t for t in tries if t[4]]
        if wins and n_brk < 2:   # 落ちた q と通った q で挟まれたら補間して詰める(粗い格子の刻みで決め直すと r46 は 24.3k の 1.91 から 27.5k の 2.22 へ跳んだ)
            hi = min(wins, key=lambda t: t[0]); fl = [t for t in tries if not t[4] and t[2] and t[0] < hi[0]]
            lo = max(fl, key=lambda t: t[0]) if fl else None
            if lo is not None and hi[3] > 1.03 * lo[3] and hi[1] > lo[1]:
                g = min(0.85, max(0.15, (1.01 - lo[1]) / (hi[1] - lo[1])))
                force, n_brk, won, last = lo[0] + g * (hi[0] - lo[0]), n_brk + 1, hi[0], hi[0]; continue
        if win:                                          # 合格。余りすぎていたら、細かい格子で測った余りの分だけ軽くして1〜2回試す
            if lack <= 1.12 or sum(x[0][0] for x in finals) >= 2 or attempt >= 5: break
            won = last = q; bias *= max(0.7, 1.03 / lack); continue
        if won is not None: break
        last = q
        if q >= QMAX and alpha > 0: alpha = {15: 10, 10: 5, 5: 0}[int(alpha)]; last = None; bias = 1.0; continue
        if q >= QMAX: break
        if lack < 1.0: bias *= min(1.4, max(1.03, 1.02 / max(lack, 0.5)))
    # corec8: 今の答えより 3% 以上軽く、幅が合格で、目標の LACK_MIN 倍以上に届いている形を、軽い順に 2 つまで補強する。k3 は q を刻むだけでは 20.9k の 1.89 と 24.0k の 3.42 の間を埋められなかった
    def verdict(rr):
        if not rr["ok"]: return 0.0, 0.0, False
        return min(x[0] for x in rr["sf"].values()) / 2.01, min((min(x[a] for x in rr["sf"].values()) / 2.0 for a in (5, 10, 15) if a <= alpha), default=9.0), rr["width"]["status"] == "pass"
    vbest = min((x[3]["vol"] for x in finals if x[0][0]), default=float("inf"))
    near = sorted((x for x in finals if not x[0][0] and x[3]["width"] and x[3]["alpha"] == alpha and LACK_MIN <= min(x[0][3], x[0][4]) and x[3]["vol"] < 0.97 * vbest), key=lambda x: x[3]["vol"])
    for _, phi_r, _, rec0 in near[:2]:
        done = False
        for rnd in range(5):
            rr = eval_hot(ev, phi_r, alpha); r0, ra, wid = verdict(rr); lack = min(r0, ra)
            trace.append(dict(reinforce=rnd, q=rec0["q"], alpha=alpha, ok=rr["ok"], why=rr.get("reason"), vol=rr.get("vol"), sf=rr.get("sf"), width=wid, hot=len(rr.get("hot", ())))); LOG("  補強", trace[-1])
            if not rr["ok"] or rr["vol"] >= 0.99 * vbest: break
            if lack >= 1.0 and wid:
                finals.append(((True, -rr["vol"], True, 1.0, ra), phi_r, ((phi_r >= -0.15 * h) & ctx.design_mask) | ctx.essential_mask, dict(trace[-1], final="reinforce"))); done = True; break
            if rnd == 4: break
            phi_r = thicken_hot(phi_r, ctx, rr["hot"], rr["util"], w_min)
            if not wid: phi_r, _, _ = fix_width(ev, ctx, phi_r, case_name, 0, 0)
        if done: break
    key, best_phi, best_mask, chosen = max(finals, key=lambda x: x[0])
    extra.update(finish=dict(chosen, passed=bool(key[0] or key[2])), alpha=chosen["alpha"], finish_trace=trace, finish_seconds=round(time.perf_counter() - t_fin, 1), real_evals=ev.n_eval)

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


def product_thin(v, f, spacing, req):
    """採点(final_width.measure)と同じ標本格子・同じ中軸の判定で、細い中軸点を位置ごとに返す(corec3)。
    corec2 までの widthloc の判定で修理を通った形が、r48・r46 で採点では幅落ちし、q を上げて重くなった(r48 27.5k → 38.1k mm³)。
    final_width.measure_samples の写しで、違いは中軸点の位置を返すことだけ。戻り (点 (k,3) ワールド mm, 細い, 厳しめに細い, 最小幅 mm)。
    細いは採点の許容(標本 1 間隔)どおり、厳しめは半間隔。"""
    import math as _m
    from duocad.topopt import final_width, voxelize
    sg = final_width._sampling_grid(v, spacing, final_width.MAX_SAMPLES)
    soup = voxelize.TriangleSoup(positions=v, triangles=f, face_index=np.zeros(len(f), dtype=np.int64))
    inside = voxelize.occupancy(soup, sg, allow_empty=True)[0]
    h = float(sg.spacing)
    feature = ndi.distance_transform_edt(inside, return_distances=False, return_indices=True)
    cos_limit = _m.cos(_m.radians(final_width.MEDIAL_MIN_ANGLE_DEG))
    widths, centers = [], []
    for axis in range(3):
        lead = [slice(None)] * 3
        tail = [slice(None)] * 3
        lead[axis], tail[axis] = slice(None, -1), slice(1, None)
        both = inside[tuple(lead)] & inside[tuple(tail)]
        if not both.any():
            continue
        pp = np.argwhere(both)
        qq = pp.copy()
        qq[:, axis] += 1
        fp = feature[:, pp[:, 0], pp[:, 1], pp[:, 2]].T.astype(float)
        fq = feature[:, qq[:, 0], qq[:, 1], qq[:, 2]].T.astype(float)
        mid = (pp + qq) / 2.0
        u, w = fp - mid, fq - mid
        nu, nv = np.linalg.norm(u, axis=1), np.linalg.norm(w, axis=1)
        cos = np.einsum("ij,ij->i", u, w) / np.maximum(nu * nv, 1e-12)
        medial = (cos < cos_limit) & (nu + nv - 1.0 > final_width.NOISE_FLOOR_SAMPLES)
        widths.append((nu[medial] + nv[medial] - 1.0) * h)
        centers.append(np.asarray(sg.origin) + (mid[medial] + 0.5) * h)
    width = np.concatenate(widths) if widths else np.zeros(0)
    center = np.concatenate(centers) if centers else np.zeros((0, 3))
    strict = width < req - 0.5 * h
    return center[strict], width[strict] < req - h, np.ones(int(strict.sum()), bool), (float(width.min()) if len(width) else None), width[strict]


def fix_width(ev, ctx, phi, case_name, sf_target05, sf_target667, rounds=5):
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
    pts_all = np.zeros((0, 3)); rad_all = np.zeros(0)
    cur = phi
    for k in range(rounds + 1):
        r = ev(cur, factors=(), want_width=False)
        if not r["ok"]:
            rec.append(dict(round=k, ok=False))
            break
        ct, thin, thin_strict, wmin, wct = product_thin(r["v"], r["f"], float(c.grid.spacing), req)
        rec.append(dict(round=k, thin=int(thin.sum()), thin_strict=int(thin_strict.sum()),
                        min_width=wmin, vol=r.get("vol")))
        if len(pts_all) and thin_strict.any():   # 診断: 細い点がこれまでに足した球の中心からどれだけ離れているか(球の半径 0.5*req+0.30)
            dd, _ = cKDTree(pts_all).query(ct[thin_strict])
            rec[-1].update(ball_d_min=round(float(dd.min()), 2), ball_d_med=round(float(np.median(dd)), 2),
                           near_ball=int((dd < 0.5 * req + 0.30 + 1.5 * float(c.grid.spacing)).sum()))
        LOG("  width eval", rec[-1])
        if not thin_strict.any() or k == rounds:
            break
        again = dd < 2.0 * h if len(pts_all) else np.zeros(int(thin_strict.sum()), bool)   # 前に足した球の中心から 2 セル以内
        pts_all = np.vstack([pts_all, ct[thin_strict]])
        # 片側だけで要求の太さに届く半径(run2c の判定後の球と同じ考え)。中心に置いた 0.5*req の球は、設計空間の縁で半分切られると
        # 「今の厚さの半分 + 0.5*req」にしかならず、r48・r46 では同じ点に球を足し続けて体積が変わらなかった(corec3dbg の記録)
        rad_all = np.concatenate([rad_all, np.where(again, np.maximum(0.5 * req, req - 0.5 * wct[thin_strict]), 0.5 * req) + 0.30])
        tree, kk = cKDTree(pts_all), min(8, len(pts_all))
        sphere = np.empty(len(cc))
        for a in range(0, len(cc), 400_000):
            d, ix = tree.query(cc[a:a + 400_000], k=kk)
            if kk == 1: d, ix = d[:, None], ix[:, None]
            sphere[a:a + 400_000] = (rad_all[ix] - d).max(axis=1)
        sphere = sphere.reshape(ctx.grid.shape)
        sphere = np.minimum(sphere, ctx.phi_design)
        cur = np.where(ctx.keep_mask, cur, np.maximum(cur, sphere))
    mask = ((cur >= -0.15 * h) & ctx.design_mask) | ctx.essential_mask
    return cur, mask, rec

"""荷重の傾き円錐を、今の方式(binary_search の peel)の合否に入れる実行時の差し替え(製品のコードは書き換えない)。

    import cone; cone.install(alpha_deg=15.0, energy="nominal", solver="default")

差し替えるもの(どれも acceptance / final_check のモジュール属性):
  condition_check  公称の荷重のほかに e1・e2 方向の荷重(同じ節点配分)を作って覚える
  safety_check     探索の格子で 3 つの解(公称・e1・e2)を解き、円錐(0°・5°・10°・…・α°)の各方向の
                   「部材域の上位値」(MEMBER_VOLUME_CELLS 個ぶん外した値)を出して、最悪の方向で安全率を決める
  final_check._strength  完成形の細かい格子で同じことをする(表面の面中心の上位 4 mm²)
α = 0 のときは製品の関数をそのまま呼ぶ(時間だけ測る)。
"""
from __future__ import annotations

import math
import time

import numpy as np

import tiltlib as T
from duocad.topopt import acceptance, anchor, fem, final_check, stress

CFG = dict(alpha=0.0, ring_step=5.0, n_az=8, energy="nominal", solver="default", W=None, meta=None)
STASH: dict = {}
STATS = dict(safety_calls=0, safety_seconds=0.0, solve_seconds=0.0, stress_seconds=0.0, final_calls=0, final_seconds=0.0)
_ORIG = {}


def install(alpha_deg: float = 0.0, *, ring_step: float = 5.0, n_az: int = 8, energy: str = "nominal",
            solver: str = "default") -> None:
    """energy: 削る順位に使う要素エネルギー nominal / mean(円錐の平均)/ max(円錐の最大)。
    solver: default(製品の解法選択を右辺 3 本で)/ pardiso(分解を 1 回して後退代入 3 回)。"""
    if not _ORIG:
        _ORIG.update(condition_check=acceptance.condition_check, safety_check=acceptance.safety_check,
                     strength=final_check._strength)
    CFG.update(alpha=float(alpha_deg), ring_step=float(ring_step), n_az=int(n_az), energy=energy, solver=solver)
    CFG["W"], CFG["meta"] = T.cone_weights(float(alpha_deg), ring_step, n_az)
    acceptance.condition_check = _condition_check
    acceptance.safety_check = _safety_check
    final_check._strength = _strength


def reset_stats() -> None:
    for k in STATS:
        STATS[k] = 0 if isinstance(STATS[k], int) else 0.0


def _condition_check(material, table, fixed_faces, load_faces, forces):
    report, fixed, load = _ORIG["condition_check"](material, table, fixed_faces, load_faces, forces)
    if CFG["alpha"] > 0 and report["status"] == "pass":
        l1, l2 = T.tilted_loads(table, tuple(load_faces), forces)
        STASH.update(l1=l1, l2=l2, nominal=load)
    return report, fixed, load


def _pardiso_solve(model, density, rhs):
    return T.pardiso_solve(model, density, rhs)


def _safety_check(material, grid, fixed, load, *, target, allowable_mpa, youngs_modulus_mpa, percentile, solver,
                  fields=None, member_region=None, member_volume_mm3=None, peak_limit_mpa=None):
    t0 = time.perf_counter()
    STATS["safety_calls"] += 1
    try:
        if CFG["alpha"] <= 0:
            return _ORIG["safety_check"](material, grid, fixed, load, target=target, allowable_mpa=allowable_mpa,
                                         youngs_modulus_mpa=youngs_modulus_mpa, percentile=percentile, solver=solver,
                                         fields=fields, member_region=member_region,
                                         member_volume_mm3=member_volume_mm3, peak_limit_mpa=peak_limit_mpa)
        return _cone_safety(material, grid, fixed, load, target, allowable_mpa, youngs_modulus_mpa, percentile,
                            solver, fields, member_region, member_volume_mm3, peak_limit_mpa)
    finally:
        STATS["safety_seconds"] += time.perf_counter() - t0


def _cone_safety(material, grid, fixed, load, target, allowable_mpa, youngs_modulus_mpa, percentile, solver,
                 fields, member_region, member_volume_mm3, peak_limit_mpa):
    if peak_limit_mpa is not None or (fields is not None and "cell_face_max" in fields):
        raise NotImplementedError("ピーク判定は円錐に未対応")
    solve_info = {}
    try:
        if not acceptance.rigid_body_constrained(material, fixed):
            return dict(status="fail", reason="rigid_body_modes", message="剛体運動を拘束できない", solver=None,
                        solver_policy=solver)
        floating = anchor.floating_dofs(material)
        model = fem.Model(*material.shape, fixed_dofs=fixed, load=load, extra_fixed_dofs=floating,
                          active_mask=material)
        density = material.astype(float)
        rhs = np.stack([np.asarray(load, float).ravel(), STASH["l1"], STASH["l2"]])
        ts = time.perf_counter()
        if CFG["solver"] == "pardiso":
            U = _pardiso_solve(model, density, rhs)
            solve_info["solver"] = "pardiso"
        else:
            prepared = model.prepare(density, stress.PENAL, solver=solver)
            solve_info["solver"] = prepared.solver
            U = prepared.solve(rhs, cg_rtol=1e-9)
        STATS["solve_seconds"] += time.perf_counter() - ts
        tt = time.perf_counter()
        scale = stress.UnitScale(grid.spacing, 1.0, youngs_modulus_mpa, solved_load=1.0)
        # 要素中心の応力(stress.element_stress と同じ)。母集団は部材域 ∧ 材料(空なら材料全体)
        dense = material.ravel()
        pop = dense & np.asarray(member_region, bool).ravel() if member_region is not None else dense
        if not pop.any():
            pop = dense
        idx = np.flatnonzero(pop)
        db = fem.elasticity_matrix(model.E, model.nu) @ stress.strain_displacement_center()
        Tb = np.stack([U[b][model.edof[idx]] @ db.T for b in range(3)]) * scale.stress_factor
        W = CFG["W"]
        vm = stress.von_mises(np.einsum("kb,bnc->knc", W, Tb))
        if not np.isfinite(vm).all():
            raise ValueError("母集団の von Mises 応力に非有限値がある")
        cell_mm3 = scale.element_mm ** 3
        allowed = int(math.floor(float(member_volume_mm3) / cell_mm3 + 1e-9))
        if allowed >= idx.size:
            rep = vm.max(axis=1)
        else:
            rep = -np.partition(-vm, allowed, axis=1)[:, allowed]
        worst = int(np.argmax(rep))
        sf = float(allowable_mpa) / float(rep[worst])
        STASH["last"] = dict(rep_nominal=float(rep[0]), rep_worst=float(rep[worst]), worst=CFG["meta"][worst].tolist())
        if not math.isfinite(sf):
            raise RuntimeError("安全率が非有限")
        if fields is not None:
            cells = np.flatnonzero(material.ravel())
            fields["element_energy"] = _energy(model, U, cells, material.shape)
        STATS["stress_seconds"] += time.perf_counter() - tt
        return dict(status="pass" if sf >= target else "fail", safety_factor=sf, target_safety_factor=target,
                    representative_mpa=float(rep[worst]), allowable_mpa=allowable_mpa,
                    youngs_modulus_mpa=youngs_modulus_mpa, material_max_mpa=float(vm.max()), percentile=percentile,
                    representative_rule="member_volume_cone", member_volume_mm3=member_volume_mm3,
                    representative_population_cells=int(idx.size), max_displacement_mm=0.0, relative_residual=0.0,
                    residual_tolerance=fem.SOLVE_RESIDUAL_TOL, solver=solve_info.get("solver", solver),
                    solver_policy=solver, evaluated_material_cells=int(material.sum()),
                    density_rule="binary, active elements only", cone_alpha_deg=CFG["alpha"],
                    nominal_safety_factor=float(allowable_mpa) / float(rep[0]))
    except Exception as error:  # noqa: BLE001  製品と同じく「測れなかった」として返す
        return dict(status="unknown", reason="evaluation_error", error=f"{type(error).__name__}: {error}",
                    solver=solve_info.get("solver"), solver_policy=solver)


def _energy(model, U, cells, shape):
    ue = [U[b][model.edof[cells]] for b in range(3)]
    ke = model.ke
    mode = CFG["energy"]
    g = lambda a, b: np.einsum("ij,jk,ik->i", ue[a], ke, ue[b])  # noqa: E731
    if mode == "nominal":
        e = g(0, 0)
    else:
        W = CFG["W"]
        if mode == "mean":
            M = W.T @ W / len(W)
            e = sum(M[a, b] * g(a, b) for a in range(3) for b in range(3) if abs(M[a, b]) > 1e-12)
        elif mode == "max":
            gram = {(a, b): g(a, b) for a in range(3) for b in range(a, 3)}
            per = np.zeros((len(W), cells.size))
            for k, w in enumerate(W):
                per[k] = sum((1.0 if a == b else 2.0) * w[a] * w[b] * gram[(a, b)] for a in range(3) for b in range(a, 3))
            e = per.max(axis=0)
        else:
            raise ValueError(mode)
    out = np.zeros(int(np.prod(shape)))
    out[cells] = e
    return out.reshape(shape)


def _strength(material, region, keep, layer, fine, fixed, load, conditions, target, solver=None) -> dict:
    t0 = time.perf_counter()
    STATS["final_calls"] += 1
    try:
        if CFG["alpha"] <= 0:
            return _ORIG["strength"](material, region, keep, layer, fine, fixed, load, conditions, target, solver=solver)
        return _cone_strength(material, region, keep, layer, fine, fixed, load, conditions, target, solver)
    finally:
        STATS["final_seconds"] += time.perf_counter() - t0


def _cone_strength(material, region, keep, layer, fine, fixed, load, conditions, target, solver):
    solver = conditions.solver if solver is None else solver
    if not acceptance.rigid_body_constrained(material, fixed):
        return dict(status="unknown", reason="rigid_body_modes", message="剛体運動を拘束できない", safety_factor=None)
    floating = anchor.floating_dofs(material)
    model = fem.Model(*material.shape, fixed_dofs=fixed, load=load, extra_fixed_dofs=floating, active_mask=material)
    rhs = np.stack([np.asarray(load, float).ravel(), STASH["l1"], STASH["l2"]])
    if CFG["solver"] == "pardiso":
        U = _pardiso_solve(model, material.astype(float), rhs)
        used = "pardiso"
    else:
        prepared = model.prepare(material.astype(float), stress.PENAL, solver=solver)
        U = prepared.solve(rhs, cg_rtol=1e-9)
        used = prepared.solver
    scale = stress.UnitScale(fine.spacing, 1.0, conditions.youngs_modulus_mpa, solved_load=1.0)
    Tf, _ = T.exposed_face_tensors(model, U, material, region, scale)
    if Tf.shape[1] == 0:
        return dict(status="unknown", reason="no_member_surface", safety_factor=None)
    W = CFG["W"]
    count = T.top_count(fine.spacing)
    vals = T.top_values(Tf, W, count)
    penalty = final_check.coarse_penalty(fine.spacing)
    worst = int(np.argmax(vals))
    judged = float(vals[worst]) * penalty
    sf = stress.safety_factor(judged, conditions.allowable_mpa)
    nominal_peak = float(stress.von_mises(Tf[0]).max())
    return dict(status="pass" if sf >= target else "fail", safety_factor=float(sf), top_area_mpa=float(vals[worst]),
                judged_mpa=judged, rule="member_surface_top_area_cone", allowable_mpa=float(conditions.allowable_mpa),
                target_safety_factor=float(target), spacing_mm=float(fine.spacing),
                measure_spacing_mm=final_check.MEASURE_SPACING_MM, top_area_mm2=final_check.TOP_AREA_MM2,
                coarse_penalty=penalty, material_cells=int(material.sum()), member_cells=int(region.sum()),
                peak_mpa=nominal_peak, peak_position_mm=None, keep_peak_mpa=None, boundary_layer_peak_mpa=None,
                relative_residual=0.0, solver=used, cone_alpha_deg=CFG["alpha"],
                cone_worst_deg=CFG["meta"][worst].tolist(), nominal_safety_factor=float(
                    conditions.allowable_mpa / (float(vals[0]) * penalty)))

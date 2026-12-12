"""Isolated experimental benchmark & independent referee harness in scratch.

Does NOT modify any repository files or models/.
"""
from __future__ import annotations

import copy
import json
import math
import shutil
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
if str(REPO_ROOT / "topopt_checks") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "topopt_checks"))

from duocad import kernel, optimize_pipeline, optimize_run
from duocad.session import Session
from duocad.topopt import acceptance, anchor, final_check, finalize, mesh, stress, voxelize


class NullEvents:
    def report(self, event: dict) -> None:
        pass

    def snapshot(self, name: str, **values) -> None:
        pass

    def final_mesh(self, raw, smooth, faces, grid, *, final_vertices, final_faces) -> None:
        pass

    def result(self, doc, result: dict) -> dict:
        return result


@dataclass
class ProblemInstance:
    name: str
    doc: object
    resolved: optimize_pipeline.ResolvedRun
    prepared: optimize_pipeline.PreparedSearch
    keep_shapes: list
    exclude_shapes: list
    temp_root: Path

    def cleanup(self) -> None:
        shutil.rmtree(self.temp_root, ignore_errors=True)


def load_problem(
    model_filename: str,
    *,
    element_size_mm: float | None = None,
    min_width_mm: float | None = None,
    target_safety_factor: float = 2.0,
    load_scale: float = 1.0,
) -> ProblemInstance:
    temp_root = Path(tempfile.mkdtemp(prefix="duocad-exp-"))
    models_dir = temp_root / "models"
    exports_dir = temp_root / "export"
    models_dir.mkdir(parents=True, exist_ok=True)
    exports_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(REPO_ROOT / "models" / model_filename, models_dir / model_filename)

    session = Session(kernel.DEFAULT_DEVIATION, models_dir=models_dir, exports_dir=exports_dir)
    session.open_document(model_filename)
    doc = session.document

    if abs(load_scale - 1.0) > 1e-12:
        for item in doc.optimize.loads:
            item["magnitude"] = float(item["magnitude"]) * float(load_scale)

    opts = optimize_run.OptimizeOptions(
        target_safety_factor=float(target_safety_factor),
        element_size_mm=element_size_mm,
        min_width_mm=min_width_mm,
    )
    events = NullEvents()
    resolved = optimize_pipeline.resolve_conditions(doc, opts, events)
    pump = optimize_run._ProgressPump(None, None)
    dbg = optimize_run._DebugSink(None, None)
    prepared = optimize_pipeline.prepare_search(
        doc, resolved, pump=pump, dbg=dbg, events=events, started=time.perf_counter()
    )
    if isinstance(prepared, dict):
        shutil.rmtree(temp_root, ignore_errors=True)
        raise RuntimeError(f"prepare_search returned early state: {prepared}")

    keep_shapes = [shape for _, shape in prepared.conditions.preserves]
    exclude_shapes = [shape for _, shape in prepared.conditions.excludes]
    return ProblemInstance(
        name=model_filename,
        doc=doc,
        resolved=resolved,
        prepared=prepared,
        keep_shapes=keep_shapes,
        exclude_shapes=exclude_shapes,
        temp_root=temp_root,
    )


def orthogonal_axes(vec: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    v = np.asarray(vec, dtype=float)
    n = float(np.linalg.norm(v))
    if n <= 0:
        return np.array([1.0, 0.0, 0.0]), np.array([0.0, 1.0, 0.0])
    u = v / n
    ref = np.array([1.0, 0.0, 0.0]) if abs(u[0]) < 0.8 else np.array([0.0, 1.0, 0.0])
    e1 = np.cross(u, ref)
    e1 /= np.linalg.norm(e1)
    e2 = np.cross(u, e1)
    e2 /= np.linalg.norm(e2)
    return e1, e2


def evaluate_off_axis_sf(
    final_vertices: np.ndarray,
    final_faces: np.ndarray,
    prob: ProblemInstance,
    mask_hint: np.ndarray,
    *,
    tilt_deg: float = 15.0,
    eval_spacing_mm: float | None = None,
) -> dict:
    """Evaluate nominal and 4 off-axis (tilted by `tilt_deg` preserving magnitude) safety factors
    on a unified fine evaluation grid to measure true break-resistance ('こわれにくさ').
    """
    grid = prob.prepared.space.grid
    cond = prob.prepared.conditions
    soup = voxelize.TriangleSoup(
        positions=np.asarray(final_vertices, dtype=float),
        triangles=np.asarray(final_faces),
        face_index=np.zeros(len(final_faces), dtype=np.int64),
    )
    lo, hi = final_check._crop(grid, np.asarray(final_vertices, dtype=float))
    h = float(grid.spacing)
    target_h = eval_spacing_mm if eval_spacing_mm is not None else max(0.67, h / 2.0)
    factor = max(1, min(3, int(round(h / target_h))))
    while int(np.prod(hi - lo)) * (factor**3) > 450_000 and factor > 1:
        factor -= 1

    fine = voxelize.Grid(
        origin=tuple(float(o) + h * int(i) for o, i in zip(grid.origin, lo)),
        spacing=h / factor,
        shape=tuple(int(n) * factor for n in hi - lo),
    )
    material = voxelize.occupancy(soup, fine, allow_empty=True)[0]
    table = anchor.build_anchors(
        prob.prepared.space.soup, fine, allowed_nodes=acceptance.active_nodes(material)
    )

    nodes = [
        anchor.face_node_ids(cond.table, f)
        for f in tuple(cond.fixed_faces) + tuple(cond.load_faces)
    ]
    layer_coarse = stress.boundary_layer_cells(
        grid.shape, np.concatenate(nodes) if nodes else np.zeros(0, np.int64)
    )
    layer = final_check._refine_cells(layer_coarse, lo, hi, factor)
    keep = (
        np.zeros(material.shape, dtype=bool)
        if cond.keep_cells is None
        else final_check._refine_cells(cond.keep_cells, lo, hi, factor)
    )
    region = material & ~layer & ~keep

    # Build 3 linear-superposition basis RHS vectors: [nominal, unit_e1, unit_e2]
    f_nom = sum(table.load_vector([face], cond.forces[idx]) for idx, face in enumerate(cond.load_faces))
    f_e1_seq = []
    f_e2_seq = []
    for fvec in cond.forces:
        fv = np.asarray(fvec, dtype=float)
        mag = float(np.linalg.norm(fv))
        e1, e2 = orthogonal_axes(fv)
        f_e1_seq.append(tuple(float(x) for x in (mag * e1)))
        f_e2_seq.append(tuple(float(x) for x in (mag * e2)))
    f_e1 = sum(table.load_vector([face], f_e1_seq[idx]) for idx, face in enumerate(cond.load_faces))
    f_e2 = sum(table.load_vector([face], f_e2_seq[idx]) for idx, face in enumerate(cond.load_faces))
    rhs = np.stack([f_nom, f_e1, f_e2], axis=0)

    fixed_dofs = table.fixed_dofs(cond.fixed_faces)
    extra_fixed = anchor.floating_dofs(material)

    model = stress.fem.Model(
        fine.shape[0],
        fine.shape[1],
        fine.shape[2],
        fixed_dofs=fixed_dofs,
        load=rhs[0],
        extra_fixed_dofs=extra_fixed,
        active_mask=material,
    )
    rho = material.astype(float)
    prepared_sys = model.prepare(rho, stress.PENAL, solver="auto")
    if prepared_sys.solver == "direct":
        import scipy.sparse.linalg as spla
        u_free_mat = spla.spsolve(prepared_sys.kf.tocsc(), rhs[:, model.free].T)
        if u_free_mat.ndim == 1:
            u_free_mat = u_free_mat[:, None]
        u_basis = np.zeros((3, model.ndof), dtype=float)
        u_basis[:, model.free] = u_free_mat.T
    else:
        u_basis = prepared_sys.solve(rhs, cg_rtol=1e-8)

    theta = math.radians(tilt_deg)
    c_th, s_th = math.cos(theta), math.sin(theta)
    case_combos = [
        ("nominal", u_basis[0]),
        (f"tilt_{tilt_deg:g}deg_+e1", c_th * u_basis[0] + s_th * u_basis[1]),
        (f"tilt_{tilt_deg:g}deg_-e1", c_th * u_basis[0] - s_th * u_basis[1]),
        (f"tilt_{tilt_deg:g}deg_+e2", c_th * u_basis[0] + s_th * u_basis[2]),
        (f"tilt_{tilt_deg:g}deg_-e2", c_th * u_basis[0] - s_th * u_basis[2]),
    ]

    scale = stress.UnitScale(
        element_mm=float(fine.spacing),
        load_n=1.0,
        youngs_modulus_mpa=float(cond.youngs_modulus_mpa),
        solved_load=1.0,
        solved_youngs_modulus=float(model.E),
    )
    penalty = final_check.coarse_penalty(fine.spacing)

    sfs = {}
    for cname, disp in case_combos:
        faces_vm = stress.exposed_face_von_mises(model, disp, material, scale, cells=region)
        valid = faces_vm[np.isfinite(faces_vm)]
        if valid.size == 0:
            sfs[cname] = None
        else:
            top_a = final_check.top_area_value(valid, final_check.TOP_AREA_MM2, fine.spacing)
            sfs[cname] = float(stress.safety_factor(top_a * penalty, cond.allowable_mpa))

    tilted_vals = [v for k, v in sfs.items() if k != "nominal" and v is not None]
    return {
        "eval_spacing_mm": float(fine.spacing),
        "factor": factor,
        "cases_sf": sfs,
        "nominal_sf": sfs.get("nominal"),
        "worst_tilted_sf": min(tilted_vals) if tilted_vals else None,
    }


def evaluate_surface_mesh(
    verts_world: np.ndarray,
    faces: np.ndarray,
    prob: ProblemInstance,
    mask_hint: np.ndarray,
) -> dict:
    """Run full official duocad referee: finalize -> final_check -> off-axis robustness."""
    t0 = time.perf_counter()
    final_v, final_f = finalize.finalize(
        np.asarray(verts_world, dtype=np.float64),
        np.asarray(faces, dtype=np.int64),
        prob.keep_shapes,
        prob.exclude_shapes,
    )
    t_fin = time.perf_counter() - t0

    f_checks = finalize.final_mesh_checks(final_v, final_f)
    vol_mm3 = float(f_checks["volume_mm3"])

    t1 = time.perf_counter()
    min_w_dict = {
        "requested_mm": float(prob.resolved.min_width.requested_mm),
        "spacing_mm": float(prob.resolved.min_width.spacing_mm),
        "cells": int(prob.resolved.min_width.cells),
        "guaranteed_mm": float(prob.resolved.min_width.guaranteed_mm),
        "source": prob.resolved.min_width.source,
    }
    checked = final_check.inspect(
        final_v,
        final_f,
        grid=prob.prepared.space.grid,
        conditions=prob.prepared.conditions,
        mask=mask_hint,
        min_width=min_w_dict,
        target_safety_factor=float(prob.resolved.options.target_safety_factor),
        keep_cells=prob.prepared.conditions.keep_cells,
        anchor_soup=prob.prepared.space.soup,
    )
    t_chk = time.perf_counter() - t1

    t2 = time.perf_counter()
    off_axis = evaluate_off_axis_sf(final_v, final_f, prob, mask_hint)
    t_off = time.perf_counter() - t2

    sf_official = checked.get("safety_factor")
    sf_worst_15 = off_axis.get("worst_tilted_sf")
    neck_events = (checked.get("neck") or {}).get("events") or []
    suspects = [e for e in neck_events if e.get("verdict") == "suspect"]

    # Preserve-only volume for added-material efficiency
    return {
        "final_mesh_failed": f_checks["failed"],
        "volume_mm3": vol_mm3,
        "triangles": int(len(final_f)),
        "official_final_sf": sf_official,
        "official_top_area_mpa": (checked.get("safety") or {}).get("top_area_mpa"),
        "official_peak_mpa": (checked.get("safety") or {}).get("peak_mpa"),
        "official_keep_peak_mpa": (checked.get("safety") or {}).get("keep_peak_mpa"),
        "official_refine": (checked.get("safety") or {}).get("refine"),
        "off_axis_15deg": off_axis,
        "specific_strength_nom_per_cm3": (
            float(sf_official) / (vol_mm3 / 1000.0) if sf_official and vol_mm3 > 0 else None
        ),
        "specific_strength_robust_per_cm3": (
            float(sf_worst_15) / (vol_mm3 / 1000.0) if sf_worst_15 and vol_mm3 > 0 else None
        ),
        "neck_suspect_count": len(suspects),
        "neck_suspects": suspects,
        "referee_seconds": {
            "finalize": round(t_fin, 2),
            "final_check": round(t_chk, 2),
            "off_axis": round(t_off, 2),
        },
    }

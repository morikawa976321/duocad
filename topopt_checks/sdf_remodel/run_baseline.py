"""Measure the current frozen duocad topopt implementation on the unified referee."""
from __future__ import annotations

import json
import shutil
import sys
import tempfile
import time
from pathlib import Path
import numpy as np

SCRATCH_DIR = Path(__file__).resolve().parent
if str(SCRATCH_DIR) not in sys.path:
    sys.path.insert(0, str(SCRATCH_DIR))

from bench_common import NullEvents, REPO_ROOT, evaluate_surface_mesh, load_problem
from render_mesh_views import render_4views
from duocad import kernel, optimize_pipeline, optimize_run
from duocad.session import Session

RESULTS_DIR = SCRATCH_DIR / "results"
FIGURES_DIR = REPO_ROOT / "docs" / "topopt_sdf_remodel" / "figures"


def run_frozen_baseline(
    model_filename: str,
    *,
    element_size_mm: float | None = None,
    min_width_mm: float | None = None,
    target_safety_factor: float = 2.0,
    load_scale: float = 1.0,
    render_tag: str | None = None,
) -> dict:
    temp_root = Path(tempfile.mkdtemp(prefix="duocad-base-"))
    try:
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
        t0 = time.perf_counter()
        result = optimize_pipeline.execute(doc, opts, events=NullEvents())
        wall_sec = time.perf_counter() - t0

        out = {
            "method": "frozen_baseline",
            "model": model_filename,
            "load_scale": load_scale,
            "state": result["state"],
            "termination": result.get("termination"),
            "evaluations": result.get("evaluations"),
            "wall_seconds": round(wall_sec, 2),
            "material_mm3_voxel": result.get("material_mm3"),
            "search_sf": result.get("safety_factor"),
            "final_sf_reported": result.get("final_safety_factor"),
            "backtrack": result.get("backtrack"),
            "warning": result.get("warning"),
        }
        if result["state"] == "done" and result.get("body_id"):
            mesh_body = doc.get_body(result["body_id"]).mesh
            verts = np.asarray(mesh_body.positions, dtype=np.float64).reshape(-1, 3)
            faces = np.asarray(mesh_body.indices, dtype=np.int64).reshape(-1, 3)
            if render_tag:
                render_4views(
                    verts,
                    faces,
                    FIGURES_DIR / f"render_base_{render_tag}.png",
                    title=f"Frozen Baseline: {render_tag}",
                )
            prob = load_problem(
                model_filename,
                element_size_mm=element_size_mm,
                min_width_mm=min_width_mm,
                target_safety_factor=target_safety_factor,
                load_scale=load_scale,
            )
            try:
                from duocad.topopt import voxelize
                soup = voxelize.TriangleSoup(
                    positions=verts,
                    triangles=faces,
                    face_index=np.zeros(len(faces), dtype=np.int64),
                )
                occ_mask = voxelize.occupancy(soup, prob.prepared.space.grid, allow_empty=True)[0]
                from bench_common import evaluate_off_axis_sf
                off = evaluate_off_axis_sf(verts, faces, prob, occ_mask)
                from duocad.topopt import finalize
                fc = finalize.final_mesh_checks(verts, faces)
                vol = float(fc["volume_mm3"])
                sf_nom = result.get("final_safety_factor")
                sf_rob = off.get("worst_tilted_sf")
                neck_events = ((result.get("final_check") or {}).get("neck") or {}).get("events") or []
                suspects = [e for e in neck_events if e.get("verdict") == "suspect"]
                out.update(
                    {
                        "volume_mm3": vol,
                        "triangles": int(len(faces)),
                        "official_final_sf": sf_nom,
                        "off_axis_15deg": off,
                        "specific_strength_nom_per_cm3": (
                            float(sf_nom) / (vol / 1000.0) if sf_nom and vol > 0 else None
                        ),
                        "specific_strength_robust_per_cm3": (
                            float(sf_rob) / (vol / 1000.0) if sf_rob and vol > 0 else None
                        ),
                        "neck_suspect_count": len(suspects),
                    }
                )
            finally:
                prob.cleanup()
        return out
    finally:
        shutil.rmtree(temp_root, ignore_errors=True)


if __name__ == "__main__":
    cases = [
        ("topopt_idle_dilution_small.json", dict(element_size_mm=2.0, min_width_mm=4.0, load_scale=0.4, render_tag="dilution_120N")),
        ("topopt_idle_dilution_small.json", dict(element_size_mm=2.0, min_width_mm=4.0, load_scale=1.0, render_tag="dilution_300N")),
        ("topopt_idle_path_small.json", dict(element_size_mm=2.0, min_width_mm=6.0, load_scale=0.2, render_tag="path_600N")),
        ("topopt_idle_path_small.json", dict(element_size_mm=2.0, min_width_mm=6.0, load_scale=1.0, render_tag="path_3000N")),
    ]
    results = []
    for model, kw in cases:
        print(f"Running baseline: {model} {kw} ...", flush=True)
        res = run_frozen_baseline(model, **kw)
        print(json.dumps(res, ensure_ascii=False), flush=True)
        results.append(res)
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    (RESULTS_DIR / "baseline_small.json").write_text(
        json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8"
    )

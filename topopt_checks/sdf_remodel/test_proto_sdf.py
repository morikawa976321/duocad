"""Run Prototype B (Core-Backbone Smooth SDF + Bi-Directional Stress Remodeling) on dilution & path."""
from __future__ import annotations

import json
import sys
from pathlib import Path

SCRATCH_DIR = Path(__file__).resolve().parent
if str(SCRATCH_DIR) not in sys.path:
    sys.path.insert(0, str(SCRATCH_DIR))

from bench_common import evaluate_surface_mesh, load_problem
from proto_sdf_remodel import run_sdf_remodel


def run_case(model_name: str, **kw) -> dict:
    prob = load_problem(model_name, **kw)
    try:
        out = run_sdf_remodel(prob)
        ref = evaluate_surface_mesh(out["verts_world"], out["faces"], prob, out["fem_mask"])
        summary = {
            "method": "proto_sdf_remodel",
            "model": model_name,
            "params": kw,
            "selection_mode": out["selection_mode"],
            "fem_solves": out["fem_solves"],
            "search_seconds": out["search_seconds"],
            "chosen_step": out["chosen"].step,
            "chosen_core_frac": round(out["chosen"].vol_fraction, 4),
            "est_nom_sf": round(out["chosen"].est_nominal_sf, 3),
            "est_rob_sf": round(out["chosen"].est_robust_sf, 3),
            **ref,
        }
        return summary
    finally:
        prob.cleanup()


if __name__ == "__main__":
    cases = [
        ("topopt_idle_dilution_small.json", dict(element_size_mm=2.0, min_width_mm=4.0, load_scale=0.4)),  # 120N
        ("topopt_idle_dilution_small.json", dict(element_size_mm=2.0, min_width_mm=4.0, load_scale=1.0)),  # 300N
        ("topopt_idle_path_small.json", dict(element_size_mm=2.0, min_width_mm=6.0, load_scale=0.2)),      # 600N
        ("topopt_idle_path_small.json", dict(element_size_mm=2.0, min_width_mm=6.0, load_scale=1.0)),      # 3000N
    ]
    results = []
    for m, kw in cases:
        print(f"=== Running proto_sdf_remodel: {m} {kw} ===", flush=True)
        res = run_case(m, **kw)
        print(json.dumps(res, ensure_ascii=False, indent=2), flush=True)
        results.append(res)
    results_dir = SCRATCH_DIR / "results"
    results_dir.mkdir(parents=True, exist_ok=True)
    (results_dir / "proto_sdf_small.json").write_text(
        json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8"
    )

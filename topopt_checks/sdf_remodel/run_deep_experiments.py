"""Deep experiments on Hanger (4 preserve + 8 exclude bodies), Grid-Shift Stability, and Overload Resilience."""
from __future__ import annotations

import json
import sys
from pathlib import Path
import numpy as np

SCRATCH_DIR = Path(__file__).resolve().parent
if str(SCRATCH_DIR) not in sys.path:
    sys.path.insert(0, str(SCRATCH_DIR))

from bench_common import evaluate_surface_mesh, load_problem
from proto_sdf_remodel import run_sdf_remodel
from render_mesh_views import render_4views
from run_baseline import run_frozen_baseline
from duocad.topopt import finalize

REPO_ROOT = SCRATCH_DIR.parents[1]
RESULTS_DIR = SCRATCH_DIR / "results"
FIGURES_DIR = REPO_ROOT / "docs" / "topopt_sdf_remodel" / "figures"


def run_hanger_comparison() -> list[dict]:
    cases = [
        # TOPOPT_CONVERGENCE.md 1st run: 90N, h=3.97, w=11.91 (m=3)
        ("hanger_90N_h3.97_w11.9", dict(element_size_mm=3.969, min_width_mm=11.90, load_scale=90.0 / 200.0), True),
        # TOPOPT_CONVERGENCE.md 2nd run (thin-joint culprit!): 150N, h=3.286, w=13.14 (m=4)
        ("hanger_150N_h3.29_w13.1", dict(element_size_mm=3.286, min_width_mm=13.14, load_scale=150.0 / 200.0), True),
        # Standard medium-fine hanger: 180N, h=2.729, w=10.91 (m=4)
        ("hanger_180N_h2.73_w10.9", dict(element_size_mm=2.729, min_width_mm=10.91, load_scale=180.0 / 200.0), False),
        # Overload test (1000N, where frozen baseline fails final_unsafe / empty result!):
        ("hanger_1000N_overload", dict(element_size_mm=3.286, min_width_mm=9.85, load_scale=1000.0 / 200.0), True),
    ]
    rows = []
    for tag, kw, also_run_baseline in cases:
        print(f"=== Running proto_sdf_remodel on {tag} ===", flush=True)
        prob = load_problem("hanger_bar_attachment_200n.json", **kw)
        try:
            out = run_sdf_remodel(prob)
            final_v, final_f = finalize.finalize(
                out["verts_world"], out["faces"], prob.keep_shapes, prob.exclude_shapes
            )
            render_4views(
                final_v,
                final_f,
                FIGURES_DIR / f"render_sdf_{tag}.png",
                title=f"Core-SDF Remodel: {tag}",
            )
            ref = evaluate_surface_mesh(out["verts_world"], out["faces"], prob, out["fem_mask"])
            row = {
                "tag": tag,
                "method": "proto_sdf_remodel",
                "params": kw,
                "search_seconds": out["search_seconds"],
                "fem_solves": out["fem_solves"],
                "selection_mode": out["selection_mode"],
                **ref,
            }
            print(json.dumps({k: v for k, v in row.items() if k != "neck_suspects"}, ensure_ascii=False, indent=2), flush=True)
            rows.append(row)
        except Exception as exc:
            import traceback
            traceback.print_exc()
            rows.append({"tag": tag, "method": "proto_sdf_remodel", "error": f"{type(exc).__name__}: {exc}"})
        finally:
            prob.cleanup()

        if also_run_baseline:
            print(f"=== Running frozen_baseline on {tag} ===", flush=True)
            try:
                base_row = run_frozen_baseline("hanger_bar_attachment_200n.json", render_tag=tag, **kw)
                base_row["tag"] = tag
                print(json.dumps(base_row, ensure_ascii=False, indent=2), flush=True)
                rows.append(base_row)
            except Exception as exc:
                import traceback
                traceback.print_exc()
                rows.append({"tag": tag, "method": "frozen_baseline", "error": f"{type(exc).__name__}: {exc}"})
    return rows


def run_origin_shift_stability() -> list[dict]:
    """Shift voxel grid origin by (-0.5*h, -0.5*h, -0.5*h) relative to CAD geometry
    (where frozen `peel` varied by -50.8% to +48%!) to verify discretization-phase stability.
    """
    from duocad.topopt import design_space as ds
    from duocad.topopt import voxelize as vx
    orig_grid_for_frame = ds.grid_for_frame

    results = []
    for model_name, kw in [
        ("topopt_idle_dilution_small.json", dict(element_size_mm=2.0, min_width_mm=4.0, load_scale=1.0)),
        ("topopt_idle_path_small.json", dict(element_size_mm=2.0, min_width_mm=6.0, load_scale=1.0)),
    ]:
        pair = {"model": model_name, "params": kw, "runs": {}}
        for shift_label, shift_frac in [("origin_0.0", 0.0), ("origin_0.5h", 0.5)]:
            def shifted_grid_for_frame(box_lo, box_hi, **gkw):
                g = orig_grid_for_frame(box_lo, box_hi, **gkw)
                if shift_frac == 0.0:
                    return g
                h = float(g.spacing)
                return vx.Grid(
                    origin=tuple(float(o) - shift_frac * h for o in g.origin),
                    spacing=h,
                    shape=tuple(int(n) + 2 for n in g.shape),
                )

            ds.grid_for_frame = shifted_grid_for_frame
            prob = None
            try:
                prob = load_problem(model_name, **kw)
                out = run_sdf_remodel(prob)
                if shift_frac == 0.0:
                    fv, ff = finalize.finalize(
                        out["verts_world"], out["faces"], prob.keep_shapes, prob.exclude_shapes
                    )
                    short_tag = "dilution_300N" if "dilution" in model_name else "path_3000N"
                    render_4views(
                        fv,
                        ff,
                        FIGURES_DIR / f"render_sdf_{short_tag}.png",
                        title=f"Core-SDF Remodel: {short_tag}",
                    )
                ref = evaluate_surface_mesh(out["verts_world"], out["faces"], prob, out["fem_mask"])
                pair["runs"][shift_label] = {
                    "volume_mm3": ref["volume_mm3"],
                    "official_final_sf": ref["official_final_sf"],
                    "worst_tilted_sf": ref["off_axis_15deg"]["worst_tilted_sf"],
                    "neck_suspect_count": ref["neck_suspect_count"],
                }
            finally:
                ds.grid_for_frame = orig_grid_for_frame
                if prob is not None:
                    prob.cleanup()

        v0 = pair["runs"]["origin_0.0"]["volume_mm3"]
        v1 = pair["runs"]["origin_0.5h"]["volume_mm3"]
        pair["volume_change_pct"] = round(100.0 * (v1 - v0) / v0, 2)
        print("Origin shift stability:", json.dumps(pair, ensure_ascii=False, indent=2), flush=True)
        results.append(pair)
    return results


if __name__ == "__main__":
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    shift_rows = run_origin_shift_stability()
    (RESULTS_DIR / "origin_shift_stability.json").write_text(
        json.dumps(shift_rows, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    hanger_rows = run_hanger_comparison()
    (RESULTS_DIR / "hanger_comparison.json").write_text(
        json.dumps(hanger_rows, ensure_ascii=False, indent=2), encoding="utf-8"
    )

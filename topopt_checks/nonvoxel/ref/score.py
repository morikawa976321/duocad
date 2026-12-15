"""公式の採点。担当はこのファイルを読んで走らせてよいが、書き換えない。順位は親がこのファイルで付け直す。

使い方:  <python> score.py <case> <mesh.npz> [--json out.json]
提出物:  npz の vertices (N,3) float [mm、題材の座標系] と faces (M,3) int(外向き)。
case  :  dilution120 / dilution300 / path600 / path3000

finalize(保持を足し、除外を引く)を掛けた後のメッシュを採点する。保持は提出物に含めなくても足される。
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np
from scipy import ndimage

REPO = Path(__file__).resolve().parents[3]  # このリポジトリの根
for p in (REPO, REPO / "topopt_checks" / "sdf_remodel"):
    sys.path.insert(0, str(p))

from bench_common import evaluate_off_axis_sf, load_problem  # noqa: E402
from duocad.topopt import final_check, final_width, finalize, voxelize  # noqa: E402

CASES = {
    "dilution120": ("topopt_idle_dilution_small.json", dict(element_size_mm=2.0, min_width_mm=4.0, load_scale=0.4)),
    "dilution300": ("topopt_idle_dilution_small.json", dict(element_size_mm=2.0, min_width_mm=4.0, load_scale=1.0)),
    "path600": ("topopt_idle_path_small.json", dict(element_size_mm=2.0, min_width_mm=6.0, load_scale=0.2)),
    "path3000": ("topopt_idle_path_small.json", dict(element_size_mm=2.0, min_width_mm=6.0, load_scale=1.0)),
}
TARGET_SF = 2.0


def load_case(case: str):
    model, kw = CASES[case]
    return load_problem(model, target_safety_factor=TARGET_SF, **kw)


def score(case: str, vertices, faces) -> dict:
    t0 = time.perf_counter()
    prob = load_case(case)
    out: dict = {"case": case, "valid": False, "reasons": []}
    try:
        cond, space = prob.prepared.conditions, prob.prepared.space
        grid = space.grid
        v, f = finalize.finalize(np.asarray(vertices, float), np.asarray(faces, np.int64),
                                 prob.keep_shapes, prob.exclude_shapes)
        v, f = np.asarray(v, float), np.asarray(f, np.int64)
        mesh_checks = finalize.final_mesh_checks(v, f)
        out.update(volume_mm3=mesh_checks["volume_mm3"], triangles=int(len(f)), cavities=mesh_checks["cavities"])
        out["reasons"] += [f"mesh:{k}" for k in mesh_checks["failed"]]
        if mesh_checks["cavities"]:
            out["reasons"].append("cavities")

        soup = voxelize.TriangleSoup(positions=v, triangles=f, face_index=np.zeros(len(f), dtype=np.int64))
        mask = voxelize.occupancy(soup, grid, allow_empty=True)[0]
        # 設計空間(探索格子のマスク)を 1 要素ぶん広げた外に中心があるセル。平滑化の膨らみは許す
        allowed = space.mask if cond.keep_cells is None else space.mask | cond.keep_cells
        allowed = ndimage.binary_dilation(allowed, iterations=1)
        out["outside_design_space_cells"] = int((mask & ~allowed).sum())
        if out["outside_design_space_cells"]:
            out["reasons"].append("outside_design_space")

        mw = prob.resolved.min_width
        checked = final_check.inspect(
            v, f, grid=grid, conditions=cond, mask=mask,
            min_width=dict(requested_mm=float(mw.requested_mm), spacing_mm=float(mw.spacing_mm), cells=int(mw.cells),
                           guaranteed_mm=float(mw.guaranteed_mm), source=mw.source),
            target_safety_factor=TARGET_SF, keep_cells=cond.keep_cells, anchor_soup=space.soup)
        safety = checked.get("safety") or {}
        sf = checked.get("safety_factor")
        # spacing_mm は実際に解いた格子。空きメモリが足りないと粗くなるので、比べる前にそろっていることを見る
        out.update(safety_factor=sf, top_area_mpa=safety.get("top_area_mpa"), peak_mpa=safety.get("peak_mpa"),
                   spacing_mm=safety.get("spacing_mm"))
        if (checked.get("conditions") or {}).get("status") != "pass":
            out["reasons"].append("conditions")
        if sf is None:
            out["reasons"].append("sf_unmeasured")
        elif sf < TARGET_SF:
            out["reasons"].append("sf_below_target")

        off = evaluate_off_axis_sf(v, f, prob, mask)
        out["sf_tilt15_worst"] = off.get("worst_tilted_sf")

        width = final_width.measure(v, f, spacing=grid.spacing, required_mm=float(mw.requested_mm))
        out.update(min_width_requested_mm=float(mw.requested_mm), min_width_mm=width["min_width_mm"],
                   width_status=width["status"], thin_points=width["thin_points"],
                   medial_points=width["medial_points"])
        events = (checked.get("neck") or {}).get("events") or []
        out["neck_suspects"] = sum(1 for e in events if e.get("verdict") == "suspect")
    except Exception as error:  # 採点できない提出は失格として理由を残す
        out["reasons"].append(f"error:{type(error).__name__}: {error}"[:300])
    finally:
        prob.cleanup()
    out["valid"] = not out["reasons"]
    out["referee_seconds"] = round(time.perf_counter() - t0, 1)
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("case", choices=sorted(CASES))
    ap.add_argument("mesh")
    ap.add_argument("--json")
    args = ap.parse_args()
    data = np.load(args.mesh)
    result = score(args.case, data["vertices"], data["faces"])
    text = json.dumps(result, ensure_ascii=False, indent=2, default=float)
    print(text)
    if args.json:
        Path(args.json).write_text(text, encoding="utf-8")


if __name__ == "__main__":
    main()

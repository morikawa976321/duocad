"""完成形の表面の上位 4 mm² の面の位置と、1セル幅のつなぎ目(静的診断の「つながらない組」・完成形検査の くびれ事象)の位置の関係。

    python r3/neckpeak.py --case dilution120 --ko A --tag base_dil120 [--radius 3,6]
完成形検査と同じ占有化・同じ測り方(0.667 mm)で解き、
 - 上位面(面中心 von Mises が上位 4 mm² の閾値以上)の最近のつなぎ目までの距離、
 - つなぎ目から半径 r の中の面を除いた安全率(つなぎ目が安全率を決めているなら、除くと大きく動く)
を出す。つなぎ目 = 静的診断の disconnected_cells(探索格子のセル、実寸の中心へ直す)+ くびれ事象の位置(実寸)。
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import common  # noqa: E402
import numpy as np  # noqa: E402
import shape_eval  # noqa: E402

OUT = HERE / "out"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--case", required=True)
    ap.add_argument("--ko", default=None)
    ap.add_argument("--tag", required=True)
    ap.add_argument("--radius", default="3,6")
    args = ap.parse_args()
    from duocad.topopt import acceptance, anchor, final_check, stress, voxelize

    run = json.loads((OUT / f"{args.tag}.json").read_text(encoding="utf-8"))
    mesh = np.load(OUT / f"{args.tag}.npz")
    v, f = np.asarray(mesh["vertices"], float), np.asarray(mesh["faces"])
    doc, prepared, ctx, temp = shape_eval.setup(args.case, args.ko)
    try:
        grid, cond = ctx.grid, ctx.conditions
        h = float(grid.spacing)
        soup = voxelize.TriangleSoup(positions=v, triangles=f, face_index=np.zeros(len(f), dtype=np.int64))
        lo, hi = final_check._crop(grid, v)
        factor, method, fine, material, _ = final_check._occupy(soup, grid, lo, hi, 0, final_check._available_memory_bytes())
        table = anchor.build_anchors(ctx.anchor_soup, fine, allowed_nodes=acceptance.active_nodes(material))
        report, fixed, load = acceptance.condition_check(material, table, cond.fixed_faces, cond.load_faces, cond.forces)
        nodes = [anchor.face_node_ids(cond.table, fc) for fc in tuple(cond.fixed_faces) + tuple(cond.load_faces)]
        layer = final_check._refine_cells(stress.boundary_layer_cells(grid.shape, np.concatenate(nodes)), lo, hi, factor)
        keep = (np.zeros(material.shape, bool) if cond.keep_cells is None
                else final_check._refine_cells(cond.keep_cells, lo, hi, factor))
        region = material & ~layer & ~keep
        model, density, u, scale, relative = acceptance.solve_material(
            material, fine, fixed, load, youngs_modulus_mpa=cond.youngs_modulus_mpa, solver="auto")
        faces = stress.exposed_face_von_mises(model, u, material, scale, cells=region)
        flat = np.flatnonzero(np.isfinite(faces.ravel()))
        vals = faces.ravel()[flat]
        top = final_check.top_area_value(vals, final_check.TOP_AREA_MM2, fine.spacing)
        allowable = float(cond.allowable_mpa)
        cell = np.array(np.unravel_index(flat // 6, material.shape)).T
        face = flat % 6
        centers = np.asarray(fine.origin) + (cell + 0.5) * float(fine.spacing)
        axis = face // 2
        centers[np.arange(len(centers)), axis] += np.where(face % 2 == 0, -0.5, 0.5) * float(fine.spacing)

        necks = []
        static = (run.get("static_necks") or {}).get("result") or {}
        for c in static.get("disconnected_cells") or []:
            necks.append(np.asarray(grid.origin) + (np.asarray(c, float) + 0.5) * h)
        static_count = len(necks)
        for e in ((run.get("neck") or []) if isinstance(run.get("neck"), list) else []):
            if e.get("position_mm"):
                necks.append(np.asarray(e["position_mm"], float))
        necks = np.asarray(necks) if necks else np.zeros((0, 3))
        result = dict(tag=args.tag, case=args.case, sf=allowable / top, top_area_mpa=top, peak_mpa=float(vals.max()),
                      spacing_mm=float(fine.spacing), static_disconnected_cells=static_count,
                      static_pairs_without_common_cube=static.get("pairs_without_common_cube"),
                      neck_events=len(necks) - static_count)
        top_idx = vals >= top
        result["top_faces"] = int(top_idx.sum())
        if len(necks):
            dist = np.linalg.norm(centers[:, None, :] - necks[None, :, :], axis=-1).min(axis=1)
            result["top_faces_min_dist_mm"] = float(dist[top_idx].min())
            result["top_faces_median_dist_mm"] = float(np.median(dist[top_idx]))
            result["peak_dist_mm"] = float(dist[np.argmax(vals)])
            for r in [float(x) for x in args.radius.split(",")]:
                keepf = dist > r
                t = final_check.top_area_value(vals[keepf], final_check.TOP_AREA_MM2, fine.spacing)
                result[f"sf_without_faces_within_{r:g}mm"] = allowable / t
                result[f"faces_within_{r:g}mm_of_necks_share"] = float((~keepf).mean())
        (OUT / f"neckpeak_{args.tag}.json").write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
        print(json.dumps(result, ensure_ascii=False), flush=True)
    finally:
        shutil.rmtree(temp, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())

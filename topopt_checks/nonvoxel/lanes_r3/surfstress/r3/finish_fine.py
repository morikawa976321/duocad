"""探索の後の仕上げ: 完成形検査が測る細かい格子(0.667 mm)の材料マスクから出発し、表面の応力の順位の低い所から数%ずつ削る。

出発の形は、探索の最終形を製品どおりに完成化(`complete.complete`: 空隙埋め・平滑メッシュ・保持/除外の足し引き)したメッシュを、
完成形検査と同じ占有化で細かい格子に載せたもの。この形の安全率は完成形検査の値と一致する(平滑化の効きを失わない)。
削るのは細かい格子のセルで、最小幅の規則は細かい格子の m×k セルで保つ(PeelWalk)。候補は階段のまま解き、完成形検査と同じ
上位 4 mm² の値で安全率を出す(平滑メッシュを作り直さない)。削り終えたら marching cubes + Taubin でメッシュ化し、保持・除外の
集合演算にかけて score2 で採点する。

    python r3/finish_fine.py --case dilution120 --ko A --rec r3/out/base_dil120_accepted.npz --tag fin_dil120
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import time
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
    ap.add_argument("--rec", required=True)
    ap.add_argument("--index", type=int, default=-1, help="記録した合格形の添字(-1 は最後)")
    ap.add_argument("--margin", type=float, default=1.06,
                    help="安全率がこの倍率 × 目標を下回る削りは採らない(0.5 mm 格子の値が 0.667 mm より最大 5%% 低い題材があるため)")
    ap.add_argument("--step", type=float, default=0.03, help="1回に削る割合の上限(材料セル数に対して)")
    ap.add_argument("--rank", default="energy", choices=["energy", "surf"])
    ap.add_argument("--max-solves", type=int, default=40)
    ap.add_argument("--factor", type=float, default=2.4, help="記録した探索の SEARCH_TARGET_FACTOR(空隙埋めの後の6条件の目標に効く)")
    ap.add_argument("--no-min-width", action="store_true", help="最小幅の規則を使わずに削る(応力だけが止める上限を見る)")
    ap.add_argument("--tag", required=True)
    ap.add_argument("--no-score", action="store_true")
    args = ap.parse_args()
    OUT.mkdir(exist_ok=True)

    from duocad.topopt import acceptance, anchor, binary_search, complete, final_check, thin_voids, voxelize
    from duocad.topopt import mesh as topo_mesh
    from duocad.topopt import stress as topo_stress
    from duocad.topopt.finalize import finalize

    masks, sfs, vols, evs, secs = common.load_accepted(Path(args.rec))
    index = args.index if args.index >= 0 else len(masks) + args.index
    doc, prepared, ctx, temp = shape_eval.setup(args.case, args.ko, args.factor)
    t_all = time.perf_counter()
    log = dict(tag=args.tag, case=args.case, margin=args.margin, step=args.step, rank=args.rank, index=index,
               search_sf=float(sfs[index]), search_mm3=float(vols[index]))
    try:
        done = complete.complete(masks[index], float(sfs[index]), float(vols[index]), ctx)
        if done.fill_failure is not None:
            raise SystemExit("空隙埋めの形が6条件に落ちた: " + done.fill_failure)
        log["product_final_sf"] = float(done.final_safety_factor)
        log["filled_cells"] = int(done.fill["cells"])
        grid, cond = ctx.grid, ctx.conditions
        v = np.asarray(done.final_vertices, float)
        soup = voxelize.TriangleSoup(positions=v, triangles=np.asarray(done.final_faces),
                                     face_index=np.zeros(len(done.final_faces), dtype=np.int64))
        lo, hi = final_check._crop(grid, v)
        k, method, fine, material, _ = final_check._occupy(soup, grid, lo, hi, int(done.mask.sum()),
                                                           final_check._available_memory_bytes())
        if k is None:
            raise SystemExit("完成形が細かい格子に載らない")
        log["k"], log["spacing_mm"] = int(k), float(fine.spacing)
        keep = (np.zeros(material.shape, bool) if cond.keep_cells is None
                else final_check._refine_cells(cond.keep_cells, lo, hi, k))
        space_fine = final_check._refine_cells(ctx.space_mask, lo, hi, k)
        nodes = [anchor.face_node_ids(cond.table, f) for f in tuple(cond.fixed_faces) + tuple(cond.load_faces)]
        layer = final_check._refine_cells(topo_stress.boundary_layer_cells(grid.shape, np.concatenate(nodes)), lo, hi, k)
        table = anchor.build_anchors(ctx.anchor_soup, fine, allowed_nodes=acceptance.active_nodes(material))
        anchor_ids = np.unique(np.concatenate([anchor.face_node_ids(table, f) for f in
                                               tuple(cond.fixed_faces) + tuple(cond.load_faces)]))
        m_fine = 1 if args.no_min_width else int(ctx.min_width["cells"]) * k
        target = float(ctx.target_safety_factor) * float(args.margin)
        allowable = float(cond.allowable_mpa)
        log["target_used"], log["min_width_cells_fine"] = target, m_fine
        penalty = final_check.coarse_penalty(fine.spacing)

        def evaluate(mat):
            report, fixed, load = acceptance.condition_check(mat, table, cond.fixed_faces, cond.load_faces, cond.forces)
            if report["status"] != "pass":
                return None
            model, density, u, scale, relative = acceptance.solve_material(
                mat, fine, fixed, load, youngs_modulus_mpa=cond.youngs_modulus_mpa, solver="auto")
            faces = topo_stress.exposed_face_von_mises(model, u, mat, scale, cells=mat & ~layer & ~keep)
            vals = faces[np.isfinite(faces)]
            top = final_check.top_area_value(vals, final_check.TOP_AREA_MM2, fine.spacing)
            if args.rank == "energy":
                field = np.zeros(mat.shape)
                cells = np.flatnonzero(mat)
                field.ravel()[cells] = model.element_energy(u, cells)
            else:
                allf = topo_stress.exposed_face_von_mises(model, u, mat, scale, all_faces=True)
                field = np.nan_to_num(np.nanmax(np.where(np.isfinite(allf), allf, -np.inf), axis=-1), nan=0.0,
                                      neginf=0.0, posinf=0.0)
                field = np.where(mat, field, 0.0)
            return dict(sf=allowable / (top * penalty), energy=field, peak=float(vals.max()))

        t0 = time.perf_counter()
        cur = evaluate(material)
        log["start_sf"] = float(cur["sf"])
        log["start_cells"] = int(material.sum())
        history, multiplier, solves, walk = [], 1.0, 1, None
        order = binary_search.ranked_cells(material, cur["energy"])
        while solves < args.max_solves and multiplier > 1.0 / 64:
            requested = max(1, int(args.step * multiplier * int(material.sum())))
            if walk is None:
                walk = binary_search.PeelWalk(material, anchor_ids, min_width_cells=m_fine, exempt=keep, protected=keep)
            cand, peeled = walk.take(order, requested)
            if peeled.picked == 0:
                history.append(dict(event="no_removable", multiplier=multiplier))
                break
            solves += 1
            res = evaluate(cand)
            ok = res is not None and res["sf"] >= target
            history.append(dict(requested=requested, picked=int(peeled.picked), removed=int(material.sum() - cand.sum()),
                                sf=None if res is None else float(res["sf"]), ok=bool(ok), multiplier=multiplier,
                                t=round(time.perf_counter() - t0, 1)))
            print(history[-1], flush=True)
            if ok:
                material, cur, walk = cand, res, None
                order = binary_search.ranked_cells(material, cur["energy"])
                multiplier = min(1.0, multiplier * 2.0)
            else:
                multiplier /= 2.0
        log.update(history=history, fine_seconds=round(time.perf_counter() - t0, 1), end_sf=float(cur["sf"]),
                   end_cells=int(material.sum()), solves=solves)
        log["start_mm3"] = log["start_cells"] * fine.element_volume
        log["end_mm3_cells"] = log["end_cells"] * fine.element_volume

        material2, fill = thin_voids.fill_tubes(material, space_fine | keep)
        log["fine_filled_cells"] = int(fill["cells"])
        surface = topo_mesh.build_surface_from_mask(material2)
        world = np.asarray(fine.origin, float) + np.asarray(surface.verts_smooth) * float(fine.spacing)
        final_vertices, final_faces = finalize(np.asarray(world).reshape(-1, 3), surface.faces, ctx.keep_shapes,
                                               ctx.exclude_shapes)
        mesh_path = OUT / f"{args.tag}.npz"
        np.savez_compressed(mesh_path, vertices=np.asarray(final_vertices, float), faces=np.asarray(final_faces, np.int64))
        log["total_seconds"] = round(time.perf_counter() - t_all, 1)
        (OUT / f"{args.tag}.json").write_text(json.dumps(log, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
        print(json.dumps({k: log[k] for k in ("product_final_sf", "start_sf", "end_sf", "start_mm3", "end_mm3_cells", "solves")},
                         default=float), flush=True)
    finally:
        shutil.rmtree(temp, ignore_errors=True)
    if not args.no_score:
        score_out = OUT / f"{args.tag}_score2.json"
        cmd = [sys.executable, str(common.LAB / "ref" / "score2.py"), args.case, str(mesh_path), "--json", str(score_out)]
        proc = subprocess.run(cmd, cwd=str(common.LANE), capture_output=True, text=True, encoding="utf-8", errors="replace")
        print("score2 exit", proc.returncode, flush=True)
        if proc.returncode == 0 and score_out.exists():
            s = json.loads(score_out.read_text(encoding="utf-8"))
            print(json.dumps({k: s.get(k) for k in ("valid", "reasons", "volume_mm3", "safety_factor", "safety_factor_fine",
                                                    "spacing_mm", "min_width_mm", "keepout_mm3")}, default=float), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())

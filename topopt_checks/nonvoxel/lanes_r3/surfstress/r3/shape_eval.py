"""記録した合格形(探索の途中の形・完成形)を1つずつ測る。

  truth  : 製品の完成化(空隙埋め → メッシュ → 保持・除外 → 完成形検査 0.667 mm)と、同じメッシュの 0.5 mm 検査(score2 の細かい格子)
  search : 探索の格子(2 mm)で測り方 M の安全率(今の方式 h8c-q1 を含む)
  fine   : 同じマスクを k 分割した格子(1 mm)で測り方 M の安全率

    python r3/shape_eval.py --case dilution120 --ko A --rec r3/out/base_dil120_accepted.npz --pick 0,5,10 --out r3/out/eval_dil120.jsonl
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import common  # noqa: E402
import numpy as np  # noqa: E402
import surfmeasure  # noqa: E402

SEARCH_MEASURES = ["h8c-q1", "h8c-q0", "h8c-q2", "h8f-q0", "h8f-q1", "h8f-q2", "h8f-q4", "h8f-t8", "h8f-t16",
                   "i9c-q1", "i9f-q0", "i9f-q1", "i9f-q2", "i9f-q4", "i9f-t8", "i9f-t16"]
FINE_MEASURES = ["h8c-q8", "h8c-q1", "h8f-t4", "h8f-t8", "h8f-q8", "h8f-q0", "i9c-q8", "i9f-t4", "i9f-t8", "i9f-q8", "i9f-q0"]


def setup(case: str, ko, factor: float = 2.4):
    import time as _t
    from duocad import optimize_finish, optimize_pipeline
    from duocad import optimize_run as adapter
    from duocad.optimize_plan import CompletionInputs

    doc, opts, temp = common.open_problem(case, ko, search_target_factor=factor)
    events = common.NullEvents()
    pump = adapter._ProgressPump(None, None)
    dbg = adapter._DebugSink(None, None)
    resolved = optimize_pipeline.resolve_conditions(doc, opts, events)
    prepared = optimize_pipeline.prepare_search(doc, resolved, pump=pump, dbg=dbg, events=events, started=_t.perf_counter())
    bundle = resolved.bundle
    space = prepared.space
    inputs = CompletionInputs(
        space_mask=space.mask, grid=space.grid, conditions=prepared.conditions, min_width=resolved.min_width,
        target_safety_factor=float(resolved.options.target_safety_factor),
        search_target_safety_factor=float(resolved.search_target),
        keep_shapes=tuple(doc.get_body(bid).shape for bid in bundle.keep_body_ids),
        exclude_shapes=tuple(doc.get_body(bid).shape for bid in bundle.exclude_body_ids),
        anchor_soup=space.soup, search_status="feasible", search_termination=None)
    ctx = optimize_finish.completion_context(inputs, pump)
    return doc, prepared, ctx, temp


def truth(mask, sf, vol, ctx):
    """製品の完成化と、0.667 / 0.5 mm の完成形検査。"""
    from duocad.topopt import complete, final_check

    done = complete.complete(mask, sf, vol, ctx)
    out = dict(fill_failure=done.fill_failure, filled_cells=int(done.fill["cells"]),
               material_mm3_after_fill=float(done.material_mm3), search_sf_after_fill=float(done.safety_factor))
    if done.fill_failure is not None:
        return out
    s = (done.checked or {}).get("safety") or {}
    out.update(sf667=done.final_safety_factor, status667=s.get("status"), top_area_mpa=s.get("top_area_mpa"),
               peak_mpa=s.get("peak_mpa"), spacing667=s.get("spacing_mm"), coarse_penalty=s.get("coarse_penalty"),
               peak_position=s.get("peak_position_mm"), keep_peak_mpa=s.get("keep_peak_mpa"),
               layer_peak_mpa=s.get("boundary_layer_peak_mpa"),
               neck_suspects=sum(1 for e in ((done.checked or {}).get("neck") or {}).get("events", [])
                                 if e.get("verdict") == "suspect"),
               neck_events=[dict(kind=e.get("kind"), verdict=e.get("verdict"), diameter_mm=e.get("diameter_mm"),
                                 position_mm=e.get("position_mm"))
                            for e in ((done.checked or {}).get("neck") or {}).get("events", [])])
    old = final_check.MEASURE_SPACING_MM
    final_check.MEASURE_SPACING_MM = 0.5
    try:
        checked = final_check.inspect(done.final_vertices, done.final_faces, grid=ctx.grid, conditions=ctx.conditions,
                                      mask=done.mask, min_width=ctx.min_width,
                                      target_safety_factor=ctx.target_safety_factor, keep_cells=ctx.conditions.keep_cells,
                                      anchor_soup=ctx.anchor_soup)
    finally:
        final_check.MEASURE_SPACING_MM = old
    s5 = (checked or {}).get("safety") or {}
    out.update(sf500=checked.get("safety_factor"), spacing500=s5.get("spacing_mm"), top_area_mpa500=s5.get("top_area_mpa"),
               peak_mpa500=s5.get("peak_mpa"))
    return out


def measure_grid(material, grid, ctx, specs, region, fixed, load):
    """格子 `grid` の材料 `material` を解いて、測り方 `specs` ごとの安全率 [許容 ÷ 代表応力] を返す。"""
    from duocad.topopt import acceptance

    allowable = float(ctx.conditions.allowable_mpa)
    res = {}
    solved = {}
    for name in specs:
        spec = surfmeasure.parse(name)
        elem = spec["elem"]
        if elem not in solved:
            if elem == "i9":
                from h8i9_fem import h8i9_operators
                from duocad.topopt import fem
                original = fem.element_stiffness
                ke = h8i9_operators()[0]
                fem.element_stiffness = lambda E=1.0, nu=fem.POISSON_RATIO: ke
                try:
                    solved[elem] = acceptance.solve_material(material, grid, fixed, load,
                                                             youngs_modulus_mpa=ctx.conditions.youngs_modulus_mpa,
                                                             solver="auto")
                finally:
                    fem.element_stiffness = original
            else:
                solved[elem] = acceptance.solve_material(material, grid, fixed, load,
                                                         youngs_modulus_mpa=ctx.conditions.youngs_modulus_mpa,
                                                         solver="auto")
        model, density, u, scale, _ = solved[elem]
        try:
            rep = surfmeasure.representative(spec, model, u, material, scale, region, float(grid.spacing))
            res[name] = allowable / rep
        except Exception as error:
            res[name] = None
    return res


def search_grid_measures(mask, ctx, specs):
    from duocad.topopt import acceptance

    cond = ctx.conditions
    material = np.asarray(mask, dtype=bool)
    report, fixed, load = acceptance.condition_check(material, cond.table, cond.fixed_faces, cond.load_faces, cond.forces)
    region = acceptance.member_region(material, cond.table, cond.fixed_faces, cond.load_faces, cond.keep_cells)
    return measure_grid(material, ctx.grid, ctx, specs, region, fixed, load)


def fine_grid_measures(mask, ctx, specs, factor: int):
    """探索の形を factor 分割した格子(階段のまま)で測る。範囲は材料の外接箱 + 1 要素。"""
    from duocad.topopt import acceptance, anchor, final_check, stress, voxelize

    grid = ctx.grid
    mask = np.asarray(mask, dtype=bool)
    idx = np.argwhere(mask)
    lo = np.clip(idx.min(axis=0) - 1, 0, None)
    hi = np.minimum(idx.max(axis=0) + 2, np.asarray(mask.shape))
    h = float(grid.spacing)
    fine = voxelize.Grid(origin=tuple(float(o) + h * int(i) for o, i in zip(grid.origin, lo)), spacing=h / factor,
                         shape=tuple(int(n) * factor for n in hi - lo))
    material = final_check._refine_cells(mask, lo, hi, factor)
    cond = ctx.conditions
    table = anchor.build_anchors(ctx.anchor_soup, fine, allowed_nodes=acceptance.active_nodes(material))
    report, fixed, load = acceptance.condition_check(material, table, cond.fixed_faces, cond.load_faces, cond.forces)
    if report["status"] != "pass":
        return {n: None for n in specs}
    nodes = [anchor.face_node_ids(cond.table, f) for f in tuple(cond.fixed_faces) + tuple(cond.load_faces)]
    layer_coarse = stress.boundary_layer_cells(grid.shape, np.concatenate(nodes) if nodes else np.zeros(0, np.int64))
    layer = final_check._refine_cells(layer_coarse, lo, hi, factor)
    keep = (np.zeros(material.shape, dtype=bool) if cond.keep_cells is None
            else final_check._refine_cells(cond.keep_cells, lo, hi, factor))
    region = material & ~layer & ~keep
    # 完成形検査と同じく、保持のセルと拘束・荷重面の1層は代表応力の母集団に入れない
    from types import SimpleNamespace
    sub = SimpleNamespace(conditions=cond)
    return measure_grid(material, fine, sub, specs, region, fixed, load)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--case", required=True)
    ap.add_argument("--ko", default=None)
    ap.add_argument("--rec", required=True)
    ap.add_argument("--pick", required=True, help="合格形の添字(カンマ区切り。-1 は最後)")
    ap.add_argument("--out", required=True)
    ap.add_argument("--skip-truth", action="store_true")
    ap.add_argument("--skip-fine", action="store_true")
    args = ap.parse_args()
    masks, sf, vol, evaluation, seconds = common.load_accepted(Path(args.rec))
    picks = [int(v) for v in args.pick.split(",")]
    picks = [p if p >= 0 else len(masks) + p for p in picks]
    out_path = Path(args.out)
    done_ids = set()
    if out_path.exists():
        for line in out_path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                done_ids.add(json.loads(line)["index"])
    doc, prepared, ctx, temp = setup(args.case, args.ko)
    try:
        for p in picks:
            if p in done_ids:
                continue
            t0 = time.perf_counter()
            row = dict(case=args.case, ko=args.ko, index=p, n_accepted=len(masks), evaluation=int(evaluation[p]),
                       search_sf_recorded=float(sf[p]), material_mm3=float(vol[p]), cells=int(masks[p].sum()))
            try:
                from duocad.topopt import min_width as mw_rules, neck as neck_rules
                m_cells = int(ctx.min_width["cells"])
                if m_cells > 1:
                    keep_cells = ctx.conditions.keep_cells
                    core = mw_rules.CoreConnectivity(m_cells, None if keep_cells is None else np.asarray(keep_cells, bool))
                    sn = neck_rules.static_necks(masks[p], core)
                    row["static_necks"] = {k: (v if not isinstance(v, list) else len(v)) for k, v in sn.items()}
                row["search"] = search_grid_measures(masks[p], ctx, SEARCH_MEASURES)
                if not args.skip_fine:
                    row["fine2"] = fine_grid_measures(masks[p], ctx, FINE_MEASURES, 2)
                if not args.skip_truth:
                    t = truth(masks[p], float(sf[p]), float(vol[p]), ctx)
                    row["truth"] = t
            except Exception as error:
                row["error"] = f"{type(error).__name__}: {error}"
            row["seconds"] = round(time.perf_counter() - t0, 1)
            with out_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(row, ensure_ascii=False, default=float) + "\n")
            print(args.case, p, row.get("error") or "ok", row["seconds"], flush=True)
    finally:
        import shutil
        shutil.rmtree(temp, ignore_errors=True)


if __name__ == "__main__":
    main()

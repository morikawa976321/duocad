"""設計空間いっぱい(全材料)の形を、探索せずに作って保存する。path3000 が本当に作れないのかの切り分け用。

使い方: .venv/Scripts/python.exe r3/full_material.py <case> <ruleset|none> <tag> [--hand A]
出力: r3/out/full/<tag>_<case>.npz と .json(設計空間の要素数・探索の格子での全材料の検査結果)
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
import tempfile
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "r3"))
sys.path.insert(0, "<lab>/ref")
from run_e2e import CASES, NullEvents  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("case")
    ap.add_argument("rules")
    ap.add_argument("tag")
    ap.add_argument("--hand")
    ap.add_argument("--margin", type=float, help="設計空間の余白の比率(既定 0.20)。derive をこの値で呼ぶ")
    args = ap.parse_args()
    from duocad import kernel, optimize_pipeline, optimize_run
    from duocad.session import Session
    from duocad.topopt import finalize, mesh as topo_mesh
    from r3_rules import parse_rules

    if args.margin is not None:
        import functools
        from duocad.topopt import design_space as _ds
        _ds.derive = functools.partial(_ds.derive, margin_ratio=args.margin)
    model, kw = CASES[args.case]
    out_dir = ROOT / "r3" / "out" / "full"
    out_dir.mkdir(parents=True, exist_ok=True)
    temp = Path(tempfile.mkdtemp(prefix="duocad-ko-full-"))
    try:
        (temp / "models").mkdir()
        (temp / "export").mkdir()
        shutil.copy2(ROOT / "models" / model, temp / "models" / model)
        if args.hand:
            import keepout as ref_keepout
            ref_keepout.add_excludes(temp / "models" / model, args.case, args.hand)
        session = Session(kernel.DEFAULT_DEVIATION, models_dir=temp / "models", exports_dir=temp / "export")
        session.open_document(model)
        doc = session.document
        for item in doc.optimize.loads:
            item["magnitude"] = float(item["magnitude"]) * kw["load_scale"]
        opts = optimize_run.OptimizeOptions(target_safety_factor=2.0, element_size_mm=kw["element_size_mm"],
                                            min_width_mm=kw["min_width_mm"],
                                            auto_keepout=None if args.rules == "none" else parse_rules(args.rules))
        ev = NullEvents()
        resolved = optimize_pipeline.resolve_conditions(doc, opts, ev)
        pump = optimize_run._ProgressPump(None, None)
        dbg = optimize_run._DebugSink(None, None)
        prepared = optimize_pipeline.prepare_search(doc, resolved, pump=pump, dbg=dbg, events=ev, started=time.perf_counter())
        if isinstance(prepared, dict):
            raise SystemExit(f"prepare_search: {prepared.get('state')}")
        space = prepared.space
        mask = np.asarray(space.mask, bool)
        surface = topo_mesh.build_surface_from_mask(mask)
        positions = np.asarray(optimize_run._mesh_to_world(surface.verts_smooth, space.grid)).reshape(-1, 3)
        keep_shapes = [s for _, s in prepared.conditions.preserves]
        excl_shapes = [s for _, s in prepared.conditions.excludes]
        v, f = finalize.finalize(positions, surface.faces, keep_shapes, excl_shapes)
        np.savez_compressed(out_dir / f"{args.tag}_{args.case}.npz", vertices=np.asarray(v, float), faces=np.asarray(f, np.int64))
        info = dict(case=args.case, rules=args.rules, tag=args.tag, design_elements=int(mask.sum()),
                    spacing=float(space.grid.spacing), excludes=len(excl_shapes), margin=args.margin)
        # 探索の格子での全材料の検査(探索が最初にやるのと同じ)
        from duocad.topopt import acceptance
        report = acceptance.inspect(mask, mask, space.grid, **prepared.conditions.inspect_kwargs())
        safety = report["checks"]["safety"]
        info["search_grid_safety"] = safety.get("safety_factor")
        info["search_grid_status"] = report["status"]
        info["failed_checks"] = [k for k, c in report["checks"].items() if c["status"] != "pass"]
        info["search_target"] = float(resolved.search_target)
        (out_dir / f"{args.tag}_{args.case}.json").write_text(json.dumps(info, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
        print(json.dumps(info, ensure_ascii=False, default=float), flush=True)
    finally:
        shutil.rmtree(temp, ignore_errors=True)


if __name__ == "__main__":
    main()

"""coresdf 3回目の実行口。除外つきの題材で proto_sdf_remodel(または r3/sdf_v2)を解いて形を npz に書く。

使い方: <python> r3/run_sdf.py <case> --out r3/out/<名前>.npz [--shift dx dy dz] [--opt key=value ...] [--module proto|v2]
case: dilution120 / dilution300 / path600 / path3000 / hanger90
--shift: 格子原点を h の倍数で動かす(例 0.5 0.5 0.5 で半セル)。
--opt: run_sdf_remodel の keyword(n_steps, polish_steps, lateral_eps, safety_margin など)。
"""
from __future__ import annotations

import argparse
import importlib
import json
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "topopt_checks" / "sdf_remodel"))
sys.path.insert(0, str(ROOT / "r3"))
sys.path.insert(0, str(ROOT))

CASES = {
    "dilution120": ("topopt_idle_dilution_small__koA_dilution120.json", dict(element_size_mm=2.0, min_width_mm=4.0, load_scale=0.4)),
    "dilution300": ("topopt_idle_dilution_small__koA_dilution300.json", dict(element_size_mm=2.0, min_width_mm=4.0, load_scale=1.0)),
    "path600": ("topopt_idle_path_small__koA_path600.json", dict(element_size_mm=2.0, min_width_mm=6.0, load_scale=0.2)),
    "path3000": ("topopt_idle_path_small__koA_path3000.json", dict(element_size_mm=2.0, min_width_mm=6.0, load_scale=1.0)),
    "hanger90": ("hanger_bar_attachment_200n.json", dict(element_size_mm=3.969, min_width_mm=11.90, load_scale=0.45)),
}


def parse_opt(items):
    out = {}
    for it in items or []:
        k, v = it.split("=", 1)
        try:
            out[k] = json.loads(v)
        except json.JSONDecodeError:
            out[k] = v
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("case", choices=sorted(CASES))
    ap.add_argument("--out", required=True)
    ap.add_argument("--shift", type=float, default=0.0, help="格子原点を -shift*h だけ動かす(0.5 で半セル)")
    ap.add_argument("--opt", nargs="*")
    ap.add_argument("--module", default="proto")
    args = ap.parse_args()

    from bench_common import load_problem

    model, kw = CASES[args.case]
    if args.shift:
        from duocad.topopt import design_space as ds
        from duocad.topopt import voxelize as vx
        orig = ds.grid_for_frame

        def shifted(box_lo, box_hi, **gkw):
            g = orig(box_lo, box_hi, **gkw)
            h = float(g.spacing)
            return vx.Grid(origin=tuple(float(o) - args.shift * h for o in g.origin), spacing=h,
                           shape=tuple(int(n) + 2 for n in g.shape))
        ds.grid_for_frame = shifted
    t0 = time.perf_counter()
    prob = load_problem(model, target_safety_factor=2.0, **kw)
    try:
        mod = importlib.import_module("proto_sdf_remodel" if args.module == "proto" else args.module)
        opts = parse_opt(args.opt)
        if args.module != "proto":
            opts.setdefault("case_name", args.case)
        t1 = time.perf_counter()
        out = mod.run_sdf_remodel(prob, **opts)
        seconds = time.perf_counter() - t1
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        np.savez_compressed(args.out, vertices=out["verts_world"], faces=out["faces"])
        info = dict(case=args.case, module=args.module, opts=opts, search_seconds=round(seconds, 1),
                    prep_seconds=round(t1 - t0, 1), fem_solves=out["fem_solves"],
                    selection_mode=out["selection_mode"], chosen_step=out["chosen"].step,
                    est_nom_sf=out["chosen"].est_nominal_sf, est_rob_sf=out["chosen"].est_robust_sf,
                    fem_volume_mm3=out["chosen"].fem_volume_mm3, extra=out.get("extra"),
                    trajectory=out["trajectory_summary"])
        Path(args.out).with_suffix(".run.json").write_text(json.dumps(info, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
        print(json.dumps({k: v for k, v in info.items() if k != "trajectory"}, ensure_ascii=False, default=float), flush=True)
    finally:
        prob.cleanup()


if __name__ == "__main__":
    main()

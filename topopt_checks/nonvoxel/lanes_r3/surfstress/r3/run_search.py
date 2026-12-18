"""製品の経路(探索 → 完成形検査 → さかのぼり)を1条件回し、結果・合格形・メッシュを r3/out/ に残し、score2 で採点する。

    python r3/run_search.py --case dilution120 --ko A --tag base_dil120_f24 [--factor 2.4] [--measure ctr]
        [--rank energy] [--max-evals N] [--no-score]

--measure / --rank は r3/surfmeasure.py の install に渡る(ctr・energy が今の方式)。
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import common  # noqa: E402
import numpy as np  # noqa: E402

OUT = HERE / "out"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--case", required=True, choices=sorted(common.CASES))
    ap.add_argument("--ko", default=None, choices=[None, "A"])
    ap.add_argument("--tag", required=True)
    ap.add_argument("--factor", type=float, default=2.4)
    ap.add_argument("--measure", default="ctr")
    ap.add_argument("--rank", default="energy")
    ap.add_argument("--max-evals", type=int, default=None)
    ap.add_argument("--no-score", action="store_true")
    ap.add_argument("--origin-shift", type=float, default=0.0, help="格子の原点を要素サイズのこの割合だけずらす(雑音の見積もり)")
    args = ap.parse_args()
    OUT.mkdir(exist_ok=True)

    import surfmeasure
    surfmeasure.install(args.measure, args.rank)
    if args.origin_shift:
        surfmeasure.install_origin_shift(args.origin_shift)

    from duocad import optimize_pipeline

    doc, opts, temp = common.open_problem(args.case, args.ko, search_target_factor=args.factor,
                                          max_evaluations=args.max_evals)
    rec = common.Recorder()
    rec.install()
    t0 = time.perf_counter()
    try:
        result = optimize_pipeline.execute(doc, opts, events=common.NullEvents())
        seconds = time.perf_counter() - t0
        summary = dict(tag=args.tag, case=args.case, ko=args.ko, factor=args.factor, measure=args.measure,
                       rank=args.rank, max_evals=args.max_evals, state=result.get("state"),
                       total_seconds=round(seconds, 1), evaluations=result.get("evaluations"),
                       termination=result.get("termination"), search_safety_factor=result.get("search_safety_factor"),
                       final_safety_factor=result.get("final_safety_factor"),
                       material_mm3=result.get("material_mm3"), warning=result.get("warning"),
                       backtrack=result.get("backtrack"), finished_step=result.get("finished_step"),
                       steps=result.get("steps"))
        # 探索そのものの秒(find_best_feasible の中)
        if rec.accepted:
            summary["search_seconds"] = round(rec.accepted[-1][2], 1)
        if rec.events:
            summary["search_seconds_total"] = round(rec.events[-1]["t"], 1)
        summary["n_accepted"] = len(rec.accepted)
        sr = rec.result
        if sr is not None:
            red = (sr.diagnostics or {}).get("reduction") or {}
            summary["stop_reason"] = red.get("stop_reason")
            summary["fem_solves"] = red.get("fem_solves")
            summary["static_necks"] = red.get("static_necks")
            summary["search_best_mm3"] = None if sr.best_feasible is None else sr.best_feasible.material_mm3
            summary["search_best_sf"] = None if sr.best_feasible is None else sr.best_feasible.safety_factor
        fc = result.get("final_check") or {}
        summary["final_check"] = {k: v for k, v in (fc.get("safety") or {}).items()
                                  if not isinstance(v, (list, dict))}
        summary["neck"] = (fc.get("neck") or {}).get("events")
        rec.save(OUT / f"{args.tag}_accepted.npz")
        mesh_path = None
        if result.get("state") == "done":
            mesh = doc.get_body(result["body_id"]).mesh
            vertices = np.asarray(mesh.positions, float).reshape(-1, 3)
            faces = np.asarray(mesh.indices, np.int64).reshape(-1, 3)
            mesh_path = OUT / f"{args.tag}.npz"
            np.savez_compressed(mesh_path, vertices=vertices, faces=faces)
        (OUT / f"{args.tag}.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1, default=float),
                                              encoding="utf-8")
        print(json.dumps({k: summary[k] for k in ("tag", "state", "material_mm3", "final_safety_factor",
                                                  "evaluations", "search_seconds", "total_seconds", "n_accepted")},
                         ensure_ascii=False, default=float), flush=True)
    finally:
        import shutil
        shutil.rmtree(temp, ignore_errors=True)
    if mesh_path is not None and not args.no_score:
        score_out = OUT / f"{args.tag}_score2.json"
        cmd = [sys.executable, str(common.LAB / "ref" / "score2.py"), args.case, str(mesh_path), "--json", str(score_out)]
        proc = subprocess.run(cmd, cwd=str(common.LANE), capture_output=True, text=True, encoding="utf-8", errors="replace")
        print("score2 exit", proc.returncode, flush=True)
        if proc.returncode != 0:
            print(proc.stderr[-1500:], flush=True)
        elif score_out.exists():
            s = json.loads(score_out.read_text(encoding="utf-8"))
            print(json.dumps({k: s.get(k) for k in ("valid", "reasons", "volume_mm3", "safety_factor",
                                                    "safety_factor_fine", "spacing_mm", "spacing_fine_mm",
                                                    "min_width_mm", "keepout_mm3", "sf_tilt15_worst")},
                             ensure_ascii=False, default=float), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())

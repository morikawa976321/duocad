"""自動の除外で探索を回して形を保存する(採点は ref/score2.py を別に走らせる)。

使い方: .venv/Scripts/python.exe r3/run_e2e.py <case> <ruleset> <tag> [--factor F] [--hand A|B] [--max-eval N]
  case: dilution120 / dilution300 / path600 / path3000(ref/score.py の CASES と同じ。荷重倍率・要素サイズ・最小幅)
  ruleset: eval_zones.py の S0/S1/S2(+L4/+LI/+NL)。"none" なら自動の除外なし
  --hand A|B: 手置きの除外(ref/keepout.py の tier)も足す(自動の除外との併用の確認用。既定なし)
  --factor: search_target_factor(既定は製品の値)
出力: r3/out/e2e/<tag>_<case>.npz と .json(探索の秒・評価回数・警告)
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
REF = Path("<lab>/ref")
sys.path.insert(0, str(REF))

CASES = {
    "dilution120": ("topopt_idle_dilution_small.json", dict(element_size_mm=2.0, min_width_mm=4.0, load_scale=0.4)),
    "dilution300": ("topopt_idle_dilution_small.json", dict(element_size_mm=2.0, min_width_mm=4.0, load_scale=1.0)),
    "path600": ("topopt_idle_path_small.json", dict(element_size_mm=2.0, min_width_mm=6.0, load_scale=0.2)),
    "path3000": ("topopt_idle_path_small.json", dict(element_size_mm=2.0, min_width_mm=6.0, load_scale=1.0)),
    "hanger90": ("hanger_bar_attachment_200n.json", dict(element_size_mm=3.969, min_width_mm=11.90, load_scale=0.45)),
}


class NullEvents:
    def report(self, event): pass
    def snapshot(self, name, **values): pass
    def final_mesh(self, raw, smooth, faces, grid, *, final_vertices, final_faces): pass
    def result(self, doc, result): return result


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("case")
    ap.add_argument("rules")
    ap.add_argument("tag")
    ap.add_argument("--factor", type=float)
    ap.add_argument("--load-scale", type=float, help="ref/score.py の CASES の荷重倍率を置き換える")
    ap.add_argument("--hand")
    ap.add_argument("--max-eval", type=int)
    ap.add_argument("--mode", default="exclude", choices=("exclude", "warn"))
    ap.add_argument("--no-hand-exclude", action="store_true", help="モデルが持つ手置きの除外ソリッドを外す(自動の域だけで回す)")
    args = ap.parse_args()
    from duocad import kernel, optimize_pipeline, optimize_run
    from duocad.session import Session
    from r3_rules import parse_rules

    model, kw = CASES[args.case]
    if args.load_scale is not None:
        kw = dict(kw, load_scale=args.load_scale)
    out_dir = ROOT / "r3" / "out" / "e2e"
    out_dir.mkdir(parents=True, exist_ok=True)
    temp = Path(tempfile.mkdtemp(prefix="duocad-ko-e2e-"))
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
        if args.no_hand_exclude:
            doc.optimize.exclude_bodies = []
        for item in doc.optimize.loads:
            item["magnitude"] = float(item["magnitude"]) * kw["load_scale"]
        extra = {}
        if args.factor is not None:
            extra["search_target_factor"] = args.factor
        if args.max_eval is not None:
            extra["max_evaluations"] = args.max_eval
        opts = optimize_run.OptimizeOptions(target_safety_factor=2.0, element_size_mm=kw["element_size_mm"],
                                            min_width_mm=kw["min_width_mm"],
                                            auto_keepout=None if args.rules == "none" else parse_rules(args.rules),
                                            auto_keepout_mode=args.mode, **extra)
        t0 = time.perf_counter()
        result = optimize_pipeline.execute(doc, opts, events=NullEvents())
        seconds = time.perf_counter() - t0
        info = dict(case=args.case, rules=args.rules, tag=args.tag, state=result["state"], search_seconds=round(seconds, 1),
                    evaluations=result.get("evaluations"), warning=result.get("warning"),
                    safety_factor_search=result.get("safety_factor"), search_safety_factor=result.get("search_safety_factor"),
                    material_mm3=result.get("material_mm3"), final_safety_factor=result.get("final_safety_factor"),
                    full_material_limit_load=result.get("full_material_limit_load"), termination=result.get("termination"),
                    design_elements=result.get("design_elements"))
        if result["state"] == "done":
            mesh = doc.get_body(result["body_id"]).mesh
            vertices = np.asarray(mesh.positions, float).reshape(-1, 3)
            faces = np.asarray(mesh.indices, np.int64).reshape(-1, 3)
            np.savez_compressed(out_dir / f"{args.tag}_{args.case}.npz", vertices=vertices, faces=faces)
        from memutil import peak_gb
        info["peak_gb"] = peak_gb()
        (out_dir / f"{args.tag}_{args.case}.json").write_text(json.dumps(info, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
        print(json.dumps(info, ensure_ascii=False, default=float)[:1500], flush=True)
    finally:
        shutil.rmtree(temp, ignore_errors=True)


if __name__ == "__main__":
    main()

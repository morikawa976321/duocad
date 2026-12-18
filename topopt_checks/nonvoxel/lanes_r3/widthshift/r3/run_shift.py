"""今の方式(除外 tier A つき)を、格子の原点をずらして1本回す。keepout.run_baseline の写しで、出力先と原点だけ違う。

使い方: python r3/run_shift.py <case> <dx> <dy> <dz> <tag>     dx,dy,dz は mm。出力は r3/out/shift/<case>_<tag>.{npz,json}
npz には完成メッシュ(vertices, faces)と、探索の最終マスク(mask, origin, spacing)を入れる。
"""
from __future__ import annotations

import json
import shutil
import sys
import tempfile
import time
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import shiftlib  # noqa: E402

referee = shiftlib.import_ref()
import score2  # noqa: E402,F401  (hanger90 を CASES に足す)
import keepout  # noqa: E402
from bench_common import NullEvents  # noqa: E402
from duocad import kernel, optimize_pipeline, optimize_run  # noqa: E402
from duocad.session import Session  # noqa: E402


def main() -> None:
    case, dx, dy, dz, tag = sys.argv[1], float(sys.argv[2]), float(sys.argv[3]), float(sys.argv[4]), sys.argv[5]
    tier = "A"
    out_dir = HERE / "out" / "shift"
    out_dir.mkdir(parents=True, exist_ok=True)
    model, kw = referee.CASES[case]
    saved = {}
    orig_rho = optimize_run._DebugSink.rho

    def grab(self, stage, grid, rho):
        if stage == "final":
            saved["mask"] = np.asarray(rho, bool).copy()
            saved["grid"] = (tuple(float(o) for o in grid.origin), float(grid.spacing))

    optimize_run._DebugSink.rho = grab
    temp = Path(tempfile.mkdtemp(prefix="duocad-shift-"))
    try:
        (temp / "models").mkdir()
        (temp / "export").mkdir()
        shutil.copy2(referee.REPO / "models" / model, temp / "models" / model)
        session = Session(kernel.DEFAULT_DEVIATION, models_dir=temp / "models", exports_dir=temp / "export")
        hanger = case.startswith("hanger")
        if not hanger:                     # hanger90 のモデルは除外ソリッドを自分で持っている
            keepout.add_excludes(temp / "models" / model, case, tier)
        session.open_document(model)
        doc = session.document
        if not hanger:
            assert len(doc.optimize.exclude_bodies) == len(keepout.zones(case, tier))
        for item in doc.optimize.loads:
            item["magnitude"] = float(item["magnitude"]) * kw["load_scale"]
        opts = optimize_run.OptimizeOptions(target_safety_factor=referee.TARGET_SF,
                                            element_size_mm=kw["element_size_mm"], min_width_mm=kw["min_width_mm"])
        t0 = time.perf_counter()
        with shiftlib.shifted_grid(dx, dy, dz):
            result = optimize_pipeline.execute(doc, opts, events=NullEvents(), debug=lambda e: None, debug_kinds=("rho",))
        seconds = time.perf_counter() - t0
        meta = dict(case=case, tag=tag, shift_mm=[dx, dy, dz], state=result["state"], search_seconds=round(seconds, 1),
                    evaluations=result.get("evaluations"), warning=result.get("warning"),
                    termination=result.get("termination"), material_mm3=result.get("material_mm3"),
                    search_sf=result.get("search_safety_factor"), final_sf=result.get("final_safety_factor"),
                    peak_mb=round(shiftlib.peak_mb()), backtrack=result.get("backtrack"))
        if result["state"] != "done":
            (out_dir / f"{case}_{tag}.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
            print("NOT DONE", meta, flush=True)
            return
        mesh = doc.get_body(result["body_id"]).mesh
        vertices = np.asarray(mesh.positions, float).reshape(-1, 3)
        faces = np.asarray(mesh.indices, np.int64).reshape(-1, 3)
        extra = {}
        if "mask" in saved:
            extra = dict(mask=saved["mask"], mask_origin=np.array(saved["grid"][0]), mask_spacing=saved["grid"][1])
        np.savez_compressed(out_dir / f"{case}_{tag}.npz", vertices=vertices, faces=faces, **extra)
        (out_dir / f"{case}_{tag}.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
        print("OK", json.dumps(meta, ensure_ascii=False, default=float), flush=True)
    finally:
        optimize_run._DebugSink.rho = orig_rho
        shutil.rmtree(temp, ignore_errors=True)


if __name__ == "__main__":
    main()

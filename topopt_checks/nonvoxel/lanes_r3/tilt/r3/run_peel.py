"""今の方式(peel)を、除外つき(tier A)・荷重の傾き円錐つきで回して形を作る。

    <python> r3/run_peel.py <case> --alpha 15 [--target 2.0] [--stf 2.4] [--energy nominal|mean|max]
                              [--solver default|pardiso] [--tag NAME]

出力: r3/out/<tag>.npz(形)と <tag>.json(探索の結果と時間)。alpha 0 は製品そのまま(時間の計測つき)。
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

import tiltlib as T

sys.path.insert(0, str(T.LAB / "ref"))
import keepout  # noqa: E402  (add_excludes と zones だけ使う)

import cone  # noqa: E402
from duocad import kernel, optimize_pipeline, optimize_run  # noqa: E402
from duocad.session import Session  # noqa: E402

OUT = T.LANE / "r3" / "out"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("case")
    ap.add_argument("--tier", default="A")
    ap.add_argument("--alpha", type=float, default=0.0)
    ap.add_argument("--target", type=float, default=2.0)
    ap.add_argument("--stf", type=float, default=optimize_run.SEARCH_TARGET_FACTOR)
    ap.add_argument("--energy", default="nominal")
    ap.add_argument("--solver", default="default")
    ap.add_argument("--n-az", type=int, default=8)
    ap.add_argument("--min-width", type=float, default=None, help="最小幅 mm(既定は題材の値)")
    ap.add_argument("--lateral", nargs="*", default=[], help="横向きの荷重を足す。x:0.268 は +x 方向に公称の 0.268 倍")
    ap.add_argument("--tag")
    a = ap.parse_args()
    tag = a.tag or f"p_{a.case}_a{a.alpha:g}_t{a.target:g}"
    OUT.mkdir(parents=True, exist_ok=True)
    kw = dict(T.KW[a.case])
    model = T.MODELS["dilution" if a.case.startswith("dilution") else "path"] + ".json"
    cone.install(a.alpha, energy=a.energy, solver=a.solver, n_az=a.n_az)
    temp = Path(tempfile.mkdtemp(prefix="duocad-tilt-"))
    try:
        (temp / "models").mkdir()
        (temp / "export").mkdir()
        shutil.copy2(T.LANE / "models" / model, temp / "models" / model)
        keepout.add_excludes(temp / "models" / model, a.case, a.tier)
        session = Session(kernel.DEFAULT_DEVIATION, models_dir=temp / "models", exports_dir=temp / "export")
        session.open_document(model)
        doc = session.document
        assert len(doc.optimize.exclude_bodies) == len(keepout.zones(a.case, a.tier))
        for item in doc.optimize.loads:
            item["magnitude"] = float(item["magnitude"]) * kw["load_scale"]
        for spec in a.lateral:
            axis, ratio = spec.split(":")
            base = dict(doc.optimize.loads[0])
            vec = {"x": [1.0, 0.0, 0.0], "y": [0.0, 1.0, 0.0], "-x": [-1.0, 0.0, 0.0], "-y": [0.0, -1.0, 0.0]}[axis]
            doc.optimize.loads.append(dict(base, magnitude=float(base["magnitude"]) * float(ratio), vector=vec))
        opts = optimize_run.OptimizeOptions(target_safety_factor=a.target, element_size_mm=kw["element_size_mm"],
                                            min_width_mm=a.min_width or kw["min_width_mm"],
                                            search_target_factor=a.stf)
        t0 = time.perf_counter()
        result = optimize_pipeline.execute(doc, opts, events=T.NullEvents())
        seconds = time.perf_counter() - t0
        info = dict(case=a.case, tag=tag, alpha=a.alpha, target=a.target, stf=a.stf, energy=a.energy, solver=a.solver,
                    min_width=a.min_width, lateral=a.lateral,
                    state=result["state"], seconds=round(seconds, 1), evaluations=result.get("evaluations"),
                    termination=result.get("termination"), warning=result.get("warning"),
                    search_safety_factor=result.get("search_safety_factor"),
                    final_safety_factor=result.get("final_safety_factor"), material_mm3=result.get("material_mm3"),
                    backtrack=result.get("backtrack"), peak_mem_gb=round(T.peak_mem_gb(), 2), stats={k: round(float(v), 2) for k, v in cone.STATS.items()})
        if result["state"] == "done":
            mesh = doc.get_body(result["body_id"]).mesh
            np.savez_compressed(OUT / f"{tag}.npz", vertices=np.asarray(mesh.positions, float).reshape(-1, 3),
                                faces=np.asarray(mesh.indices, np.int64).reshape(-1, 3))
        (OUT / f"{tag}.json").write_text(json.dumps(info, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
        print(json.dumps({k: v for k, v in info.items() if k != "backtrack"}, ensure_ascii=False, default=float))
    finally:
        shutil.rmtree(temp, ignore_errors=True)


if __name__ == "__main__":
    main()

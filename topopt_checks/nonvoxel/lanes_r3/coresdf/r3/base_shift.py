"""今の方式(peel)を、除外つき(tier A)で、格子原点をずらして解く。ref/keepout.py の run_baseline の写し(出力先と原点のずらしだけ違う)。

使い方: <python> r3/base_shift.py <case> <shift> <出力.npz>
ref/repo の duocad(凍結版)を使う。ref/ には書かない。採点は rs.py <tag> <case> --score-only で。
"""
from __future__ import annotations

import shutil
import sys
import tempfile
import time
from pathlib import Path

import numpy as np

LAB = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(LAB / "ref"))
import keepout  # noqa: E402  (score を通して ref/repo を sys.path の先頭に入れる)
import score as referee  # noqa: E402

from bench_common import NullEvents  # noqa: E402
from duocad import kernel, optimize_pipeline, optimize_run  # noqa: E402
from duocad.session import Session  # noqa: E402
from duocad.topopt import design_space as ds  # noqa: E402
from duocad.topopt import voxelize as vx  # noqa: E402


def main() -> None:
    case, shift, out = sys.argv[1], float(sys.argv[2]), Path(sys.argv[3])
    orig = ds.grid_for_frame

    def shifted(box_lo, box_hi, **gkw):
        g = orig(box_lo, box_hi, **gkw)
        h = float(g.spacing)
        return vx.Grid(origin=tuple(float(o) - shift * h for o in g.origin), spacing=h,
                       shape=tuple(int(n) + 2 for n in g.shape))
    if shift:
        ds.grid_for_frame = shifted

    model, kw = referee.CASES[case]
    temp = Path(tempfile.mkdtemp(prefix="duocad-koshift-"))
    try:
        (temp / "models").mkdir()
        (temp / "export").mkdir()
        shutil.copy2(referee.REPO / "models" / model, temp / "models" / model)
        session = Session(kernel.DEFAULT_DEVIATION, models_dir=temp / "models", exports_dir=temp / "export")
        keepout.add_excludes(temp / "models" / model, case, "A")
        session.open_document(model)
        doc = session.document
        for item in doc.optimize.loads:
            item["magnitude"] = float(item["magnitude"]) * kw["load_scale"]
        opts = optimize_run.OptimizeOptions(target_safety_factor=referee.TARGET_SF,
                                            element_size_mm=kw["element_size_mm"], min_width_mm=kw["min_width_mm"])
        t0 = time.perf_counter()
        result = optimize_pipeline.execute(doc, opts, events=NullEvents())
        seconds = time.perf_counter() - t0
        if result["state"] != "done":
            raise SystemExit(f"state={result['state']}: {result.get('warning')}")
        mesh = doc.get_body(result["body_id"]).mesh
        vertices = np.asarray(mesh.positions, float).reshape(-1, 3)
        faces = np.asarray(mesh.indices, np.int64).reshape(-1, 3)
        out.parent.mkdir(parents=True, exist_ok=True)
        np.savez_compressed(out, vertices=vertices, faces=faces)
        print(f"{case} shift {shift}: search {seconds:.0f} s evaluations {result.get('evaluations')} -> {out}", flush=True)
    finally:
        shutil.rmtree(temp, ignore_errors=True)


if __name__ == "__main__":
    main()

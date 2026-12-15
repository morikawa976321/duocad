"""今の方式(凍結中のボクセル削除)を1条件回し、メッシュと公式の採点を baseline/ に残す。"""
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
import score as referee  # noqa: E402
from bench_common import NullEvents  # noqa: E402
from duocad import kernel, optimize_pipeline, optimize_run  # noqa: E402
from duocad.session import Session  # noqa: E402

case = sys.argv[1]
model, kw = referee.CASES[case]
out_dir = HERE / "baseline"
out_dir.mkdir(exist_ok=True)
temp = Path(tempfile.mkdtemp(prefix="duocad-base-"))
try:
    (temp / "models").mkdir()
    (temp / "export").mkdir()
    shutil.copy2(referee.REPO / "models" / model, temp / "models" / model)
    session = Session(kernel.DEFAULT_DEVIATION, models_dir=temp / "models", exports_dir=temp / "export")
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
    body = doc.get_body(result["body_id"]).mesh
    vertices = np.asarray(body.positions, float).reshape(-1, 3)
    faces = np.asarray(body.indices, np.int64).reshape(-1, 3)
    np.savez_compressed(out_dir / f"{case}.npz", vertices=vertices, faces=faces)
    scored = referee.score(case, vertices, faces)
    scored["search_seconds"] = round(seconds, 1)
    scored["evaluations"] = result.get("evaluations")
    text = json.dumps(scored, ensure_ascii=False, indent=2, default=float)
    (out_dir / f"{case}.json").write_text(text, encoding="utf-8")
    print(text)
finally:
    shutil.rmtree(temp, ignore_errors=True)

"""逆の組み合わせ: レベルセットの形(メッシュ)を 2 mm 格子で占有化して設計空間に絞り、今の方式(除外つき・tier A)の削りを掛ける。

    .venv/Scripts/python.exe r3/peel_from.py <case> <mesh.npz> <dilate_cells,...> <出力の接頭辞>

ref/keepout.py の run_baseline と同じ手順(同じモデル・除外・荷重倍率・オプション)で、探索の設計空間 space.mask だけを
「レベルセットの形の 2 mm 占有を dilate_cells 膨らませたもの」に絞る。ref/ には書かない(出力は out.npz と同名の .json)。
"""
from __future__ import annotations

import json
import shutil
import sys
import tempfile
import time
from pathlib import Path

import numpy as np
from scipy import ndimage

LAB = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(LAB / "ref"))
import keepout  # noqa: E402
import score as referee  # noqa: E402  (ref/repo の duocad を sys.path の先頭に入れる。baseline_keepout と同じ実装)

from bench_common import NullEvents  # noqa: E402
from duocad import kernel, optimize_pipeline, optimize_run  # noqa: E402
from duocad.session import Session  # noqa: E402
from duocad.topopt import voxelize  # noqa: E402


ACTIVE: dict = {}


def run_one(case: str, ls_v, ls_f, dil: int, out: Path, mesh: str) -> None:
    tier = "A"
    model, kw = referee.CASES[case]
    temp = Path(tempfile.mkdtemp(prefix="duocad-peelfrom-"))
    try:
        (temp / "models").mkdir()
        (temp / "export").mkdir()
        shutil.copy2(referee.REPO / "models" / model, temp / "models" / model)
        session = Session(kernel.DEFAULT_DEVIATION, models_dir=temp / "models", exports_dir=temp / "export")
        keepout.add_excludes(temp / "models" / model, case, tier)
        session.open_document(model)
        doc = session.document
        for item in doc.optimize.loads:
            item["magnitude"] = float(item["magnitude"]) * kw["load_scale"]
        opts = optimize_run.OptimizeOptions(target_safety_factor=referee.TARGET_SF,
                                            element_size_mm=kw["element_size_mm"], min_width_mm=kw["min_width_mm"])
        ACTIVE.clear()
        ACTIVE.update(ls_v=ls_v, ls_f=ls_f, dil=dil, info={})
        t0 = time.perf_counter()
        result = optimize_pipeline.execute(doc, opts, events=NullEvents())
        seconds = time.perf_counter() - t0
        rec = dict(case=case, mesh=str(mesh), dilate=dil, seconds=round(seconds, 1), state=result["state"],
                   evaluations=result.get("evaluations"), warning=result.get("warning"), **ACTIVE["info"])
        if result["state"] == "done":
            m = doc.get_body(result["body_id"]).mesh
            v = np.asarray(m.positions, float).reshape(-1, 3)
            f = np.asarray(m.indices, np.int64).reshape(-1, 3)
            np.savez_compressed(out, vertices=v, faces=f)
        out.with_suffix(".peel.json").write_text(json.dumps(rec, ensure_ascii=False, indent=1, default=float),
                                                 encoding="utf-8")
        print(rec, flush=True)
    finally:
        shutil.rmtree(temp, ignore_errors=True)


def main() -> None:
    """peel_from.py <case> <mesh.npz> <dilate_cells,...> <出力の接頭辞>: 膨らませ幅ごとに <接頭辞>_d<幅>.npz を書く。"""
    case, mesh, dils, prefix = sys.argv[1], sys.argv[2], [int(x) for x in sys.argv[3].split(",")], sys.argv[4]
    d = np.load(mesh)
    ls_v, ls_f = np.asarray(d["vertices"], float), np.asarray(d["faces"], np.int64)
    orig_search = optimize_pipeline.search

    def search(doc_, prepared, **kws):
        space = prepared.space
        soup = voxelize.TriangleSoup(positions=ACTIVE["ls_v"], triangles=ACTIVE["ls_f"],
                                     face_index=np.zeros(len(ACTIVE["ls_f"]), dtype=np.int64))
        occ = voxelize.occupancy(soup, space.grid, allow_empty=True)[0]
        if ACTIVE["dil"]:
            occ = ndimage.binary_dilation(occ, iterations=ACTIVE["dil"])
        new = np.asarray(space.mask, bool) & occ
        ACTIVE["info"].update(space_cells=int(np.asarray(space.mask).sum()), restricted_cells=int(new.sum()))
        space.mask = new
        return orig_search(doc_, prepared, **kws)

    optimize_pipeline.search = search
    for dil in dils:
        run_one(case, ls_v, ls_f, dil, Path(f"{prefix}_d{dil}.npz"), mesh)


if __name__ == "__main__":
    main()

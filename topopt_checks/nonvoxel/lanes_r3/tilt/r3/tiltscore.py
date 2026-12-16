"""形(npz)の傾き円錐の安全率を測る。

    <python> r3/tiltscore.py <case> <形.npz> --json <出力.json> [--factors 3 2] [--tier A]

factor 3 は採点の公式の格子(0.667 mm、割り増し 1.0)。factor 2 は bench_common.evaluate_off_axis_sf が使う
1.0 mm の格子(割り増し (1.0/0.667)^0.42 = 1.186)。どちらも 0°・5°・10°・15° のリングの最悪(24 方位)を出す。
"""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import numpy as np

import tiltlib as T


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("case")
    ap.add_argument("mesh")
    ap.add_argument("--json")
    ap.add_argument("--tier", default="none", help="none は ref/score2.py と同じ(除外ソリッドを引かない)")
    ap.add_argument("--factors", type=int, nargs="+", default=[3, 2])
    ap.add_argument("--n-az", type=int, default=24)
    ap.add_argument("--solver", default="auto")
    a = ap.parse_args()
    d = np.load(a.mesh)
    prob = T.load_case(a.case, a.tier)
    out = {"case": a.case, "mesh": a.mesh}
    try:
        t0 = time.perf_counter()
        v, f = T.finalize.finalize(np.asarray(d["vertices"], float), np.asarray(d["faces"], np.int64),
                                   prob.keep_shapes, prob.exclude_shapes)
        out["volume_mm3"] = float(T.finalize.final_mesh_checks(v, f)["volume_mm3"])
        for fac in a.factors:
            t1 = time.perf_counter()
            out[f"factor{fac}"] = T.tilt_report(prob, v, f, factor=fac, n_az=a.n_az, solver=a.solver)
            out[f"factor{fac}"]["seconds"] = round(time.perf_counter() - t1, 1)
            out[f"factor{fac}"]["peak_mem_gb"] = round(T.peak_mem_gb(), 2)
        out["seconds"] = round(time.perf_counter() - t0, 1)
    finally:
        prob.cleanup()
    text = json.dumps(out, ensure_ascii=False, indent=1, default=float)
    print(text)
    if a.json:
        Path(a.json).write_text(text, encoding="utf-8")


if __name__ == "__main__":
    main()

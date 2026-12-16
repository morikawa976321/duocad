"""完成形 dil120_L2 で α(空の側の剛性)とペナルティ κ を振る(Q1、h=1)。  python real_sens.py"""
import json
import time
from pathlib import Path

import cc
import score_cc

OUT = Path(__file__).resolve().parent / "out"
d = score_cc.load_case(OUT / "case_dil120_L2.npz")
rows = []
for alpha, kappa in ((1e-6, 1e3), (1e-4, 1e3), (1e-8, 1e3), (1e-10, 1e3), (1e-6, 1e2), (1e-6, 1e4)):
    t0 = time.perf_counter()
    model, info = score_cc.solve_case(d, h=1.0, p=1, n=16, alpha=alpha, kappa=kappa)
    rd = score_cc.reading(model, d, d["vertices"], d["faces"])
    info.update(reading=rd, seconds=round(time.perf_counter() - t0, 1), peak_mb=cc.peak_mb())
    rows.append(info)
    print(alpha, kappa, {k: round(rd[k]["sf"], 3) for k in ("S", "T", "d0.4", "X")}, info["residual"], info["compliance"], flush=True)
(OUT / "real_sens_dil120_L2.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1, default=float), encoding="utf-8")

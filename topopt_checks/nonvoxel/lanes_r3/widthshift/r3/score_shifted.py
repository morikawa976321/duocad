"""score2 を、採点の格子の原点をずらして実行する(形は動かさない)。

使い方: python r3/score_shifted.py <case> <形.npz> <出力.json> [dx dy dz]
ずらしは design_space.grid_for_frame を差し替えるので、finalize の後の占有化・FEM・15°・最小幅の測り直しがすべて同じ格子で走る。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import shiftlib  # noqa: E402

shiftlib.import_ref()
import score2  # noqa: E402


def main() -> None:
    case, npz, out = sys.argv[1], sys.argv[2], sys.argv[3]
    d = [float(x) for x in sys.argv[4:7]] or [0.0, 0.0, 0.0]
    while len(d) < 3:
        d.append(0.0)
    data = np.load(npz)
    with shiftlib.shifted_grid(*d):
        r = score2.score2(case, data["vertices"], data["faces"])
    r["scoring_shift_mm"] = d
    r["peak_mb"] = round(shiftlib.peak_mb())
    Path(out).write_text(json.dumps(r, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
    print(json.dumps({k: r.get(k) for k in ("case", "valid", "reasons", "volume_mm3", "safety_factor", "safety_factor_fine",
                                             "sf_tilt15_worst", "min_width_mm", "spacing_mm", "peak_mb")}, default=float), flush=True)


if __name__ == "__main__":
    main()

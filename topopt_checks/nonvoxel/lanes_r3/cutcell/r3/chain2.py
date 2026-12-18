"""格子の原点ずらしの揺れ: 切断セル(Q1 h=1)とボクセル(0.667 mm)を、同じ7通りのずらしで 3 形について解く。"""
from pathlib import Path

import real_all
import vox_shift

OUT = Path(__file__).resolve().parent / "out"
SHAPES = ["dil120_A", "dil120_L2", "path600_L2"]
real_all.run("q1h1", SHAPES, real_all.SHIFTS)
for s in SHAPES:
    try:
        vox_shift.run(OUT / f"case_{s}.npz", OUT / f"vox_shift_{s}.json")
    except Exception as error:  # noqa: BLE001
        print("vox_shift 失敗", s, repr(error)[:300], flush=True)

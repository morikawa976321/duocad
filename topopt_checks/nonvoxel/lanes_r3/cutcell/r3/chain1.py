"""完成形 8 つを、ゴースト罰則 γ を振って解く(1本の仕事にまとめる)。"""
import real_all

real_all.run("q2h2g4")
real_all.run("q1h1g3")
real_all.run("q1h1g0")
real_all.run("q2h2g3")

import subprocess
import sys
from pathlib import Path

subprocess.run([sys.executable, "bench_all.py", "gamma"], cwd=Path(__file__).resolve().parent)

# 格子の原点ずらしの揺れ: 切断セル(Q1 h=1 γ=1e-3 と Q2 h=2 γ=1e-4)とボクセル(0.667 mm)を、同じ 7 通りのずらしで解く
import vox_shift

JITTER_SHAPES = ["dil120_A", "dil120_L2", "path600_L2"]
OUT = Path(__file__).resolve().parent / "out"
real_all.run("q1h1g3", JITTER_SHAPES, real_all.SHIFTS)
for shape in JITTER_SHAPES:
    try:
        vox_shift.run(OUT / f"case_{shape}.npz", OUT / f"vox_shift_{shape}.json")
    except Exception as error:  # noqa: BLE001
        print("vox_shift 失敗", shape, repr(error)[:300], flush=True)
real_all.run("q2h2g4", JITTER_SHAPES, real_all.SHIFTS)

"""Q2 h=2 の完成形(γ=1e-4、1e-3)、原点ずらしの揺れ、ベンチの γ の試し。"""
import subprocess
import sys
from pathlib import Path

import real_all

SHAPES = ["dil120_A", "dil120_L2", "path600_L2"]
real_all.run("q2h2g4")
real_all.run("q2h2g4", SHAPES, real_all.SHIFTS)
real_all.run("q2h2g3")
subprocess.run([sys.executable, "bench_all.py", "gamma"], cwd=Path(__file__).resolve().parent)

"""感度(α・κ)、条件数、細かい格子(Q1 h=0.667)、ベンチの揺れ。"""
import subprocess
import sys
from pathlib import Path

import real_all

HERE = Path(__file__).resolve().parent
PY = sys.executable
for cmd in ([PY, "real_sens.py"], [PY, "cond_study.py", "2", "1"], [PY, "bench_all.py", "cant_sens"], [PY, "bench_all.py", "hole_sens"]):
    subprocess.run(cmd, cwd=HERE)
real_all.run("q1h067")

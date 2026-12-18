"""順番待ちの仕事 cutcell-q1a(1 スレッド・1.2 GB)。条件数と α・κ の効き(原因の数字)→ Q1 h=1 の完成形 8 つ(γ=1e-3 と 0)。
原点ずらしと Q2 の完成形は cutcell-loops の枠の中(vox_shift.extras)で済んでいる。"""
import subprocess
import sys
from pathlib import Path

import real_all

HERE = Path(__file__).resolve().parent
OUT = HERE / "out"
for cmd, name in (([sys.executable, "cond_study.py", "2", "1"], "cond_study_h2p1.jsonl"),
                  ([sys.executable, "real_sens.py"], "real_sens_dil120_L2.log")):
    with open(OUT / name, "w", encoding="utf-8") as fh:
        subprocess.run(cmd, cwd=HERE, stdout=fh, stderr=subprocess.STDOUT)
real_all.run("q1h1g3")
real_all.run("q1h1g0")

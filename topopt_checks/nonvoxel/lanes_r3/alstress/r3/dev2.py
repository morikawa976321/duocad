"""仕上げ+score2 の経路確認(今の方式の完成形をぼかした場)→ 二重フィルタの 2 段 AL(faces)で dilution120。"""
import subprocess, sys, time
from pathlib import Path
HERE = Path(__file__).resolve().parent
py = sys.executable
def run(cmd, label):
    t = time.time(); print(f"##### {label}", flush=True)
    r = subprocess.run(cmd, cwd=str(HERE))
    print(f"##### {label} exit={r.returncode} {time.time()-t:.0f}s", flush=True)
run([py, str(HERE / "finish_test.py"), "dilution120"], "finish test")
run([py, str(HERE / "alstage.py"), "dilution120", "d120_dual_f", "--filter", "dual", "--s2-dil", "3", "--finish-each"], "dual faces 2-stage")

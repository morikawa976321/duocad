"""開発用 1(faces): dilution120 を冷開始と暖機出発で、2 段(2 mm → 1 mm)で解き、各段の後に仕上げと score2。"""
import subprocess, sys, time
from pathlib import Path
HERE = Path(__file__).resolve().parent
LAB = HERE.parents[2]
py = sys.executable
def run(cmd, label):
    t = time.time(); print(f"##### {label}", flush=True)
    r = subprocess.run(cmd, cwd=str(HERE))
    print(f"##### {label} exit={r.returncode} {time.time()-t:.0f}s", flush=True)
run([py, str(HERE / "alstage.py"), "dilution120", "d120_a", "--finish-each"], "A cold 2-stage")
run([py, str(HERE / "alstage.py"), "dilution120", "d120_w", "--finish-each", "--init", str(LAB / "ref" / "baseline_keepout" / "A_dilution120.npz"),
     "--beta0", "4", "--s1-iters", "24", "--beta-every", "8"], "W warm 2-stage")

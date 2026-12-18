"""dilution120 の方式の調べ: S2(保存した S1 から)→ 応力の上限の較正(c_lim 0.7)→ 応力の測る位置(center)→ 緩和 q の違い(1.0 / 0.3)。後ろ 4 つは S1 のみ。"""
import subprocess, sys, time
from pathlib import Path
HERE = Path(__file__).resolve().parent
py = sys.executable
def run(cmd, label):
    t = time.time(); print(f"##### {label}", flush=True)
    r = subprocess.run(cmd, cwd=str(HERE))
    print(f"##### {label} exit={r.returncode} {time.time()-t:.0f}s", flush=True)
base = [py, str(HERE / "alstage.py"), "dilution120"]
run(base + ["d120_g", "--filter", "dual", "--s2-dil", "3", "--finish-each", "--from-s1", str(HERE / "out" / "d120_dual_f_s1_al.npz")], "S2 from saved S1")
run(base + ["d120_cl70", "--filter", "dual", "--c-lim", "0.70", "--no-s2", "--finish-each"], "c_lim=0.70 S1 only")
run(base + ["d120_w", "--filter", "dual", "--no-s2", "--finish-each", "--init", str(HERE.parents[2] / "ref" / "baseline_keepout" / "A_dilution120.npz"),
            "--beta0", "4", "--s1-iters", "30"], "warm start from the current method S1 only")
run(base + ["d120_c", "--filter", "dual", "--pts", "center", "--no-s2", "--finish-each"], "center S1 only")
run(base + ["d120_q1", "--filter", "dual", "--q", "1.0", "--no-s2", "--finish-each"], "q=1.0 S1 only")
run(base + ["d120_q3", "--filter", "dual", "--q", "0.3", "--no-s2", "--finish-each"], "q=0.3 S1 only")

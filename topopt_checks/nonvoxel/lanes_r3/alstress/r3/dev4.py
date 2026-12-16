"""d120_c(測る位置 center)の仕上げを下限の再試行つきで作り直し、続けて dilution300 と path600 を S1 のみ q=1.0 で。"""
import subprocess, sys, time
from pathlib import Path
HERE = Path(__file__).resolve().parent
py = sys.executable
def run(cmd, label):
    t = time.time(); print(f"##### {label}", flush=True)
    r = subprocess.run(cmd, cwd=str(HERE))
    print(f"##### {label} exit={r.returncode} {time.time()-t:.0f}s", flush=True)
def base(case, tag, *more):
    return [py, str(HERE / "alstage.py"), case, tag, "--filter", "dual", "--no-s2", "--finish-each", *more]
with open(HERE / "out" / "fd_d120.log", "w", encoding="utf-8") as f:
    t = time.time(); print("##### 感度の有限差分", flush=True)
    r = subprocess.run([py, str(HERE / "fdcheck.py"), "dilution120", "1", "faces", "8", "dual"], cwd=str(HERE), stdout=f, stderr=subprocess.STDOUT)
    print(f"##### fd exit={r.returncode} {time.time()-t:.0f}s", flush=True)
if (HERE / "out" / "d120_c_s1_al.npz").exists():
    run([py, str(HERE / "alfinish.py"), "dilution120", str(HERE / "out" / "d120_c_s1_al.npz"), "d120_c2_s1"], "d120 center の仕上げ(下限の再試行つき)")
run(base("dilution300", "d300_q1", "--q", "1.0"), "d300 S1 q=1.0")
run(base("path600", "p600_q1", "--q", "1.0"), "p600 S1 q=1.0")

# 追加の命令: r3/tasks/dev4/*.json(引数の配列)を名前順に実行し、済んだら .done に改名する
tasks = HERE / "tasks" / "dev4"
for tf in sorted(tasks.glob("*.json")) if tasks.exists() else []:
    import json
    run([py, *json.loads(tf.read_text(encoding="utf-8"))], tf.stem)
    tf.rename(tf.with_suffix(".done"))

"""path3000(今の方式に解が無い)を S1 のみ q=1.0 で。"""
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
run(base("path3000", "p3000_q1", "--q", "1.0"), "p3000 S1 q=1.0")

tasks = HERE / "tasks" / "dev5"
for tf in sorted(tasks.glob("*.json")) if tasks.exists() else []:
    import json
    run([py, *json.loads(tf.read_text(encoding="utf-8"))], tf.stem)
    tf.rename(tf.with_suffix(".done"))

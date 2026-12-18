"""tasks/<名前>/*.json(引数の配列)を名前順に 1 本ずつ実行し、済んだら .done に改名する。空になっても <待ち秒> の間は新しい命令を待つ。

    python worker.py <名前> [待ち秒]
"""
import json
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
d = HERE / "tasks" / sys.argv[1]
deadline = time.time() + (float(sys.argv[2]) if len(sys.argv) > 2 else 0.0)
while True:
    pend = sorted(d.glob("*.json"))
    if not pend:
        if time.time() > deadline:
            break
        time.sleep(15)
        continue
    tf = pend[0]
    args = json.loads(tf.read_text(encoding="utf-8"))
    t = time.time()
    print("#####", tf.stem, flush=True)
    r = subprocess.run([sys.executable, *args], cwd=str(HERE))
    print("#####", tf.stem, "exit", r.returncode, f"{time.time() - t:.0f}s", flush=True)
    tf.rename(tf.with_suffix(".done"))
    deadline = max(deadline, time.time() + 1.0)

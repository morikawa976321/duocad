"""rs.py の呼び出しを順に走らせる(順番待ちの回数を減らすため)。1行 = rs.py の引数。--wl 付きの行は完成後に widthloc も走らせる。
行のファイルは1本終わるごとに読み直す(走っている間に行を足せる)。同じ行は2回走らせない。

使い方: <python> r3/batch.py <行のファイル>   行の例: v2a dilution120 --module sdf_v2 --opt finish=true
"""
import shlex
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PY = str(ROOT / ".venv" / "Scripts" / "python.exe")
done = set()
while True:
    todo = [ln.strip() for ln in Path(sys.argv[1]).read_text(encoding="utf-8").splitlines()
            if ln.strip() and not ln.strip().startswith("#") and ln.strip() not in done]
    if not todo:
        break
    line = todo[0]
    done.add(line)
    parts = shlex.split(line)
    wl = "--wl" in parts
    parts = [p for p in parts if p != "--wl"]
    t0 = time.perf_counter()
    print("== ", line, flush=True)
    r = subprocess.run([PY, str(ROOT / "r3" / "rs.py"), *parts], cwd=ROOT)
    print("== done", round(time.perf_counter() - t0), "s exit", r.returncode, flush=True)
    if wl and r.returncode == 0:
        tag, case = parts[0], parts[1]
        subprocess.run([PY, str(ROOT / "r3" / "widthloc.py"), case, str(ROOT / "r3" / "out" / f"{tag}_{case}.npz")], cwd=ROOT)

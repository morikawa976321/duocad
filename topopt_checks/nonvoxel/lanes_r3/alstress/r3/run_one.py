"""AL(alopt) → 仕上げ(alfinish)→ score2 を 1 本のジョブで続けて走らせる。

    python run_one.py <case> <tag> [alopt の引数...] [--no-finish]
"""
import subprocess, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
case, tag = sys.argv[1], sys.argv[2]
rest = sys.argv[3:]
finish = "--no-finish" not in rest
rest = [a for a in rest if a != "--no-finish"]
py = sys.executable
(HERE / "out").mkdir(exist_ok=True)
r = subprocess.run([py, str(HERE / "alopt.py"), case, "--out", str(HERE / "out" / tag)] + rest)
if r.returncode:
    sys.exit(r.returncode)
if finish:
    sys.exit(subprocess.run([py, str(HERE / "alfinish.py"), case, str(HERE / "out" / f"{tag}.npz"), tag]).returncode)

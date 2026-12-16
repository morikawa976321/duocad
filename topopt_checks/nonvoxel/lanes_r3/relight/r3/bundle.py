"""コマンドを1行1つのファイルから順に、別プロセスで走らせる(途中で落ちても次へ進む)。 <python> bundle.py <cmds.txt>
各行は python に渡す引数(先頭の python は付けない)。"""
import subprocess, sys, time
from pathlib import Path
for line in Path(sys.argv[1]).read_text(encoding="utf-8").splitlines():
    line = line.strip()
    if not line or line.startswith("#"):
        continue
    t0 = time.time()
    print("==", line, flush=True)
    r = subprocess.run([sys.executable] + line.split(), cwd=Path(__file__).resolve().parents[1])
    print(f"== exit {r.returncode} {time.time() - t0:.0f}s", flush=True)

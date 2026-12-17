"""順番に one.py を流す。使い方: python queue1.py <一覧.txt> <担当番号> <担当数>"""
import subprocess, sys
from pathlib import Path
H = Path(__file__).resolve().parent; rows = [l.split() for l in Path(sys.argv[1]).read_text(encoding="utf-8").splitlines() if l.strip()]; C = H / "claims"; C.mkdir(exist_ok=True)
for r in rows:
    try: (C / r[2]).touch(exist_ok=False)
    except FileExistsError: continue
    print("==", *r, flush=True); subprocess.run([sys.executable, str(H / "one.py"), *r])

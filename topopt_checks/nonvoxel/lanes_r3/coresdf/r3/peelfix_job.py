"""peel の完成形(除外つき)に peelfix を掛けて score2 で採点する。3 題材を順に。"""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LAB = ROOT.parents[1]
PY = str(ROOT / ".venv" / "Scripts" / "python.exe")
for case in sys.argv[1:] or ["dilution120", "dilution300", "path600"]:
    out = ROOT / "r3" / "out" / f"pf_{case}.npz"
    print("==", case, flush=True)
    r = subprocess.run([PY, str(ROOT / "r3" / "peelfix.py"), case, str(LAB / "ref" / "baseline_keepout" / f"A_{case}.npz"), str(out)], cwd=ROOT)
    if r.returncode:
        continue
    subprocess.run([PY, str(LAB / "ref" / "score2.py"), case, str(out), "--json", str(out.with_suffix(".score.json"))],
                   cwd=ROOT, stdout=subprocess.DEVNULL)
    print("== scored", case, flush=True)

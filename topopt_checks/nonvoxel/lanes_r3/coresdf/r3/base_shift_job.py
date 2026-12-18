"""peel を除外つきで、格子原点をずらして解き、score2 で採点する。dilution120 と path600。"""
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PY = str(ROOT / ".venv" / "Scripts" / "python.exe")
for case, shift in (("path600", 0.25), ("path600", 0.5), ("dilution120", 0.25), ("dilution120", 0.45)):
    tag = f"pe{int(round(shift * 100))}"
    out = ROOT / "r3" / "out" / f"{tag}_{case}.npz"
    print("==", case, shift, flush=True)
    r = subprocess.run([PY, str(ROOT / "r3" / "base_shift.py"), case, str(shift), str(out)], cwd=ROOT)
    print("== exit", r.returncode, flush=True)
    if r.returncode == 0:
        subprocess.run([PY, str(ROOT / "r3" / "rs.py"), tag, case, "--score-only"], cwd=ROOT)

"""課題 1: 今の方式(除外つき、LAB/ref/baseline_keepout/A_*.npz)の形を、0.667 mm と 1.0 mm + 割り増しで 0°・5°・10°・15° で測る。"""
import subprocess
from pathlib import Path

LANE = Path(__file__).resolve().parents[1]
LAB = LANE.parents[1]
PY = str(LANE / ".venv" / "Scripts" / "python.exe")
for case in ("path600", "dilution300", "dilution120"):
    out = LANE / "r3" / "out" / f"t1_{case}.json"
    if case == "dilution120" and out.exists():
        continue
    subprocess.run([PY, "r3/tiltscore.py", case, str(LAB / "ref" / "baseline_keepout" / f"A_{case}.npz"),
                    "--factors", "3", "2", "--solver", "pardiso", "--json", str(out)], cwd=str(LANE))

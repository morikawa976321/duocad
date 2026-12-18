import subprocess
from pathlib import Path

LANE = Path(__file__).resolve().parents[1]
LAB = LANE.parents[1]
PY = str(LANE / ".venv" / "Scripts" / "python.exe")
for case in ("dilution120", "path600", "dilution300"):
    subprocess.run([PY, "r3/bench_eval.py", case, str(LAB / "ref" / "baseline_keepout" / f"A_{case}.npz"),
                    "--json", str(LANE / "r3" / "out" / f"bench_eval_{case}.json")], cwd=str(LANE))

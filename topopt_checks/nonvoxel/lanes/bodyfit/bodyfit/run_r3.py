"""再開分(REPORT2.md 9章): levelset の2回目の提出と今の方式(baseline_keepout/A)を、作り直した面・点法の基準で解く。
1本ずつ順に(1本 10GB まで)。  .venv/Scripts/python.exe -m bodyfit.run_r3"""
import subprocess
from pathlib import Path

LAB = Path(__import__("pathlib").Path(__file__).resolve().parents[3].as_posix())
HERE = Path(__file__).resolve().parent.parent
PY = str(HERE / ".venv" / "Scripts" / "python.exe")
JOBS = [(f"{tag}_{c}", c, npz) for c in ("dilution120", "dilution300", "path600")
        for tag, npz in (("levelset2", LAB / "lanes" / "levelset" / "submissions2" / f"{c}.npz"),
                         ("keepoutA", LAB / "ref" / "baseline_keepout" / f"A_{c}.npz"))]

if __name__ == "__main__":
    (HERE / "results_r3").mkdir(exist_ok=True)
    for name, case, npz in JOBS:
        dst = HERE / "results_r3" / f"{name}.json"
        if dst.exists():
            continue
        with open(HERE / "logs" / f"r3_{name}.log", "w", encoding="utf-8") as fh:
            p = subprocess.run([PY, "-u", "-m", "bodyfit.verify", case, str(npz), "--remesh", "1.0", "--strict",
                                "--levels", "1.0,0.5", "--json", str(dst)], cwd=HERE, stdout=fh, stderr=subprocess.STDOUT)
        print(name, "exit", p.returncode, flush=True)

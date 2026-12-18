"""v2c の所要時間を、FEM を CPU で解き 3 スレッドで測る(今の方式の「3 コア」と並べるため)。採点はしない。形と run.json を tcpu3_<題材> に書く。"""
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PY = str(ROOT / ".venv" / "Scripts" / "python.exe")
for case, opts in (("hanger90", ["finish_evals=6", "width_fix=false", "width_gate=false"]), ("dilution300", []),
                   ("dilution120", []), ("path600", [])):
    cmd = [PY, str(ROOT / "r3" / "rs.py"), "tcpu3", case, "--module", "sdf_v2", "--cpu", "--no-score"]
    if opts:
        cmd += ["--opt", *opts]
    print("==", case, flush=True)
    r = subprocess.run(cmd, cwd=ROOT)
    print("== exit", r.returncode, flush=True)

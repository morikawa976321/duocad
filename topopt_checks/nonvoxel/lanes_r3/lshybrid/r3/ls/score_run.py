"""score2 を呼び、最大メモリを標準出力へ書く(job.py の --mem を決めるため)。 score_run.py <case> <mesh.npz> <out.json>"""
import runpy
import sys
from pathlib import Path

import psutil

LAB = Path(__file__).resolve().parents[4]
case, mesh, out = sys.argv[1:4]
sys.path.insert(0, str(LAB / "ref"))
sys.argv = ["score2.py", case, mesh, "--json", out]
try:
    runpy.run_path(str(LAB / "ref" / "score2.py"), run_name="__main__")
finally:
    print("peak_wset_gb", round(psutil.Process().memory_info().peak_wset / 2**30, 2), flush=True)

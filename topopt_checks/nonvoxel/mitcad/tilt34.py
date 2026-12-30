import runpy, sys
from pathlib import Path
LAB = Path(__import__("os").environ["DUOCAD_LAB"]); sys.path.insert(0, str(LAB / "lanes/final")); import cases4, fixmem
case, npz, out = sys.argv[1:4]; p = LAB / "lanes/tilt/r3"; sys.path.insert(0, str(p)); import tiltlib as T; cases4.register_tilt(T); fixmem.install()
sys.argv = ["tiltscore.py", case, npz, "--factors", "3", "4", "--solver", "pardiso", "--json", out]; runpy.run_path(str(p / "tiltscore.py"), run_name="__main__")

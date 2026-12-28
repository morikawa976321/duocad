"""削る方式の簡単な版(試作 peels.py)を、新しい題材を登録してから走らせる。python peels_wrap.py <case> <npz> [peels.py の引数]"""
import runpy, sys
from pathlib import Path
HERE = Path(__file__).resolve().parent; LAB = HERE.parents[1]; sys.path.insert(0, str(HERE)); import cases4, fixmem
case, npz = sys.argv[1:3]; rest = sys.argv[3:]
p = LAB / "lanes/tilt/r3/ls"; sys.path.insert(0, str(p)); import core; fixmem.install()
for k, v in cases4.NEW.items(): core.CASES[k] = (v["model"], v["kw"])
import searchonly; searchonly.install(); sys.argv = ["peels.py", case, "--out", npz, *rest]; runpy.run_path(str(p / ({"pS-": "peels_v1.py", "pA-": "peels_v1.py", "pC-": "peels_v3.py", "pD-": "peels_v4.py", "pE-": "peels_v5.py", "pF-": "peels_v6.py", "pG-": "peels_v7.py", "pH-": "peels_v8.py", "pI-": "peels_v9.py"}.get(Path(npz).stem[:3], "peels.py"))), run_name="__main__")   # 第1版のタグは写しで回す

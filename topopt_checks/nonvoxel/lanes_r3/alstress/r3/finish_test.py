"""仕上げ(Finisher)と score2 の経路を、今の方式の完成形をぼかした場で確かめる。"""
import subprocess, sys
from pathlib import Path
import numpy as np
from scipy import ndimage
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import judge
LAB = HERE.parents[2]
case = sys.argv[1] if len(sys.argv) > 1 else "dilution120"
z = np.load(LAB / "ref" / "baseline_keepout" / f"A_{case}.npz")
occ = judge.occupy(case, 1, z["vertices"], z["faces"]).astype(float)
xt = ndimage.gaussian_filter(occ, 0.5)
out = HERE / "out"
out.mkdir(exist_ok=True)
np.savez(out / f"base_blur_{case}_al.npz", xt_full=xt.astype(np.float32), factor=1)
sys.exit(subprocess.run([sys.executable, str(HERE / "alfinish.py"), case, str(out / f"base_blur_{case}_al.npz"), f"base_blur_{case}"]).returncode)

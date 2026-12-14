"""保存した psi3 とオフセットから材料を作り直してメッシュだけ書き直す: remesh.py <case> <off>"""
import sys, numpy as np
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import core, lsopt
name, off = sys.argv[1], float(sys.argv[2])
c3 = core.load_case(name, 3)
psi3 = np.load(lsopt.OUT / f"{name}_psi3.npy")
mat, ok = lsopt.core_project(c3, psi3 - off)
r = core.strength(c3, mat, want_field=False)
print("connected", ok, "vol", mat.sum() * c3.fine.spacing ** 3, "sf", r.get("sf"))
np.save(lsopt.OUT / f"{name}_mat3.npy", mat)
lsopt.write_mesh(c3, mat)

"""型の初期値(または json の v)で形を作り、連結・体積を出してメッシュを out/show_<model>.npz に書く(FEM なし)。"""
import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from scipy import ndimage
import common as C, frame as F
from models import MODELS
m, name = MODELS[sys.argv[1]], sys.argv[2]
case = C.load_case(name); sp = F.Space(case)
v = {s[0]: s[3] for s in m.spec(case.min_width)}
if len(sys.argv) > 3:
    v.update(json.loads(Path(sys.argv[3]).read_text(encoding="utf-8"))["v"])
phi = m.field(sp, v, case.min_width); mat = sp.material(phi)
print("components", ndimage.label(mat)[1], "vol", round(C.volume_mm3(mat, case)))
F.save_phi(sp, phi, f"out/show_{sys.argv[1]}.npz")
case.prob.cleanup()

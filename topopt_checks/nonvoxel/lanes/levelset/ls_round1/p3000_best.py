"""path3000 の最良(不合格、安全率 1.94)の形をメッシュにする: 保存した psi3 をオフセット 0 で射影して切る。"""
import sys
from pathlib import Path
import numpy as np
sys.path.insert(0, str(Path(__file__).resolve().parent))
import core, lsopt  # noqa: E402
c = core.load_case("path3000", 3)
mat, ok = lsopt.core_project(c, np.load(sys.argv[1]))
v, f = lsopt.write_mesh(c, mat)
np.savez(Path(__file__).resolve().parents[1] / "submissions" / "path3000.npz", vertices=v, faces=f)

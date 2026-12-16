"""hanger90 の最小幅を、保持ボディの周りを除いて測る。 hanger_width.py <mesh.npz> [除外の太らせセル数(既定 4、0.667 相当の格子)]

score2 の幅判定は完成メッシュ(保持込み)の中軸点の最小。保持ボディ自身が要求 11.9 mm を割る(round 2 の測定: 4.16 mm)ので、
保持の周りの中軸点を exempt にして、足した材料の細さだけを見た値も出す。ほかの題材には使わない。
"""
import json
import sys
from pathlib import Path

import numpy as np
from scipy import ndimage

sys.path.insert(0, str(Path(__file__).resolve().parent))
import judge  # noqa: E402
from duocad.topopt import final_width, voxelize  # noqa: E402

path = sys.argv[1]
dil = int(sys.argv[2]) if len(sys.argv) > 2 else 4
name = "hanger90"
d = np.load(path)
v, f = judge.finalized(name, d["vertices"], d["faces"])
c3 = judge.case_at(name, 3)
h = float(c3.grid.spacing)
req = c3.min_width
grid = final_width._sampling_grid(v, h, final_width.MAX_SAMPLES)
soup = voxelize.TriangleSoup(positions=v, triangles=f, face_index=np.zeros(len(f), dtype=np.int64))
inside = voxelize.occupancy(soup, grid, allow_empty=True)[0]
out = {"mesh": path, "required_mm": req, "sampling_mm": float(grid.spacing)}
out["all"] = final_width.measure_samples(inside, grid, required_mm=req)
near = ndimage.binary_dilation(c3.keep, iterations=dil) if dil else c3.keep
out["excluding_keep"] = final_width.measure_samples(inside, grid, required_mm=req, exempt=(near, c3.fine))
out["keep_dilate_cells"] = dil
print(json.dumps(out, ensure_ascii=False, indent=1, default=float))
Path(path).with_suffix(".width.json").write_text(json.dumps(out, ensure_ascii=False, indent=1, default=float), encoding="utf-8")

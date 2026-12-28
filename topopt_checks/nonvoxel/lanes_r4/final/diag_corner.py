"""応力の高い角のまわりで、材料・設計空間がどうなっているか(断面を文字で出す)。 python diag_corner.py <題材> <npz> <x> <y> <z>"""
import sys, numpy as np
from diag_shift import score, shiftlib  # 題材の登録
from duocad.topopt import finalize, voxelize
case, npz = sys.argv[1:3]; P = np.array([float(a) for a in sys.argv[3:6]]); pr = score.load_case(case); q = np.load(npz)
v, f = finalize.finalize(np.asarray(q["vertices"], float), np.asarray(q["faces"], np.int64), pr.keep_shapes, pr.exclude_shapes); v, f = np.asarray(v, float), np.asarray(f, np.int64)
g = pr.prepared.space.grid; h = float(g.spacing); k = 2; fg = voxelize.Grid(origin=g.origin, spacing=h / k, shape=tuple(int(n) * k for n in g.shape))
m = voxelize.occupancy(voxelize.TriangleSoup(positions=v, triangles=f, face_index=np.zeros(len(f), np.int64)), fg, allow_empty=True)[0]
up = lambda a: np.asarray(a, bool).repeat(k, 0).repeat(k, 1).repeat(k, 2); d = up(pr.prepared.space.mask); kc = pr.prepared.conditions.keep_cells; K = up(kc) if kc is not None else d & False
i = np.floor((P - np.asarray(g.origin)) / (h / k)).astype(int); print("材料の範囲", v.min(0).round(1), v.max(0).round(1), "点のセル", i, "材料", m[tuple(i)], "設計", d[tuple(i)])
j = i[1]; R = 26
print(f"xz 断面 y={P[1]} (横 x、縦 z 上が+。#材料 K保持 .設計空間の空き 空白は設計空間の外 *材料だが設計外 @注目点)")
for z in range(min(m.shape[2] - 1, i[2] + R), max(-1, i[2] - R), -1):
    print("".join("@" if (x == i[0] and z == i[2]) else ("K" if m[x, j, z] and K[x, j, z] else "#" if m[x, j, z] and d[x, j, z] else "*" if m[x, j, z] else "." if d[x, j, z] else " ") for x in range(0, m.shape[0])))

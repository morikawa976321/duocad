"""R(m)(全材料セルが m 立方に覆われ、芯が連結)を満たす斜めの帯の、ユークリッドの幅。両端の影響を避け、帯の中央 50% だけで測る。

芯(m 立方の最小角)の連鎖を、1 セルずつの段(6 近傍)で斜めに進めた帯を作り、marching cubes(raw)と Taubin 平滑化(smooth)の後で、
final_width と同じ中軸の幅(widthlib.medial_points)と、向かい合う面の間の弦(aligned chord)を測る。要求幅 = m セル × 2 mm。
使い方: python r3/diag_band.py
"""
import sys
sys.path.insert(0, '<lab>/lanes/widthshift/r3')
import numpy as np
import shiftlib; shiftlib.import_ref()
import widthlib as W
from duocad.topopt import mesh, min_width

H = 2.0
FD = W.fib_dirs(200)
DIRS = np.concatenate([FD, -FD])


def band(m, kind, n=16):
    steps = {'2d': [(1, 0, 0), (0, 1, 0)], '3d': [(1, 0, 0), (0, 1, 0), (0, 0, 1)], 'axis': [(1, 0, 0)]}[kind]
    pos = np.zeros(3, int)
    cores = [pos.copy()]
    for i in range(n * len(steps)):
        pos = pos + np.array(steps[i % len(steps)])
        cores.append(pos.copy())
    cores = np.array(cores)
    shape = tuple(int(cores[:, a].max()) + m + 6 for a in range(3))
    if kind == 'axis':
        shape = (shape[0], m + 6, m + 6)
    mask = np.zeros(shape, bool)
    for c in cores:
        mask[c[0] + 3:c[0] + 3 + m, c[1] + 3:c[1] + 3 + m, c[2] + 3:c[2] + 3 + m] = True
    return mask, cores


def mid_widths(v, f, axis_dir, lo, hi):
    ins, g = W.sample_inside(v, f, H)
    mm = W.medial_points(ins, g)
    t = (mm['center'] - v.mean(axis=0)) @ axis_dir
    span = (v @ axis_dir)
    a, b = span.min(), span.max()
    sel = (t + v.mean(axis=0) @ axis_dir > a + lo * (b - a)) & (t + v.mean(axis=0) @ axis_dir < a + hi * (b - a))
    return float(mm['width'][sel].min()) if sel.any() else None


def mid_chord(v, f, axis_dir, m, lo=0.35, hi=0.65):
    """帯の中央の断面の重心付近で、向かい合う面の間の弦の最小。"""
    span = v @ axis_dir
    a, b = span.min(), span.max()
    cen = v[(span > a + lo * (b - a)) & (span < a + hi * (b - a))].mean(axis=0)
    win = W.Window(v, f, cen - 3 * m * H, cen + 3 * m * H, 0.2, need_D=False)
    best = np.inf
    for off in np.array([[x, y, z] for x in (-1, 0, 1) for y in (-1, 0, 1) for z in (-1, 0, 1)]) * 0.5:
        La, _, _ = W.aligned_chord(win, cen + off, DIRS, 3 * m * H, 30.0)
        best = min(best, La)
    return best


for m in (2, 3, 4):
    for kind in ('axis', '2d', '3d'):
        mask, cores = band(m, kind)
        covered = min_width.cube_opening(mask, m)
        d = (cores[-1] - cores[0]).astype(float)
        d /= np.linalg.norm(d)
        surf = mesh.build_surface_from_mask(mask)
        res = []
        for stage, vv in (('raw', surf.verts_raw), ('smooth', surf.verts_smooth)):
            v = np.asarray(vv) * H
            res.append((stage, mid_widths(v, surf.faces, d, 0.3, 0.7), mid_chord(v, surf.faces, d, m)))
        fmt = lambda x: '-' if x is None else f"{x:.2f}"  # noqa: E731
        txt = '  '.join(f"{s}: 中軸 {fmt(w)} 弦 {fmt(c)}" for s, w, c in res)
        print(f"m={m} 要求={m*H:.1f}mm {kind:4s}: 覆われない材料セル={int((mask & ~covered).sum())}  {txt}", flush=True)

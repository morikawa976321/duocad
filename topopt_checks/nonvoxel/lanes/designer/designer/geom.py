"""manifold3d で形を書くための小さな道具。2D は x-z 平面に描き、y 方向へ押し出す。"""
from __future__ import annotations

import numpy as np
import manifold3d as m3

CS, M = m3.CrossSection, m3.Manifold
ROUND = m3.JoinType.Round


def poly(points) -> CS:
    """x-z 平面の多角形（反時計回りでなくてもよい）。"""
    pts = [(float(x), float(z)) for x, z in points]
    return CS([pts], m3.FillRule.Positive) if _ccw(pts) else CS([pts[::-1]], m3.FillRule.Positive)


def _ccw(pts) -> bool:
    a = 0.0
    for (x0, y0), (x1, y1) in zip(pts, pts[1:] + pts[:1]):
        a += x0 * y1 - x1 * y0
    return a > 0


def rect(x0, x1, z0, z1) -> CS:
    return poly([(x0, z0), (x1, z0), (x1, z1), (x0, z1)])


def bar(p, q, t) -> CS:
    """点 p から q への太さ t の帯（端は四角）。"""
    p, q = np.asarray(p, float), np.asarray(q, float)
    d = q - p
    n = np.array([-d[1], d[0]]) / np.linalg.norm(d) * (t / 2)
    return poly([p + n, q + n, q - n, p - n])


def union(items) -> CS:
    out = items[0]
    for it in items[1:]:
        out = out + it
    return out


def fillet(cs: CS, r: float) -> CS:
    """入隅を半径 r で丸める（閉じ演算: 太らせてから同じだけ細らせる）。"""
    return cs.offset(r, ROUND, circular_segments=24).offset(-r, ROUND, circular_segments=24)


def round_outer(cs: CS, r: float) -> CS:
    """出隅を半径 r で丸める（開き演算）。"""
    return cs.offset(-r, ROUND, circular_segments=24).offset(r, ROUND, circular_segments=24)


def extrude_y(cs: CS, y0: float, y1: float) -> M:
    """x-z の断面を y0..y1 に押し出す。CrossSection の (u,v) を (x,z) に置く。"""
    solid = M.extrude(cs.simplify(0.02), float(y1 - y0))  # (u, v, w) で w が押し出し方向
    # (u, v, w) -> (x=u, y=y0+w... ) とすると左手系になるので (x=u, y=y1-w, z=v) にして向きを保つ
    mat = [[1, 0, 0, 0], [0, 0, -1, float(y1)], [0, 1, 0, 0]]
    return solid.transform(mat)


def box(x0, x1, y0, y1, z0, z1) -> M:
    return M.cube([x1 - x0, y1 - y0, z1 - z0]).translate([x0, y0, z0])


def to_arrays(solid: M):
    mesh = solid.simplify(0.01).to_mesh()
    v = np.asarray(mesh.vert_properties, float)[:, :3]
    f = np.asarray(mesh.tri_verts, np.int64)
    return v, f


def save(path, solid: M) -> None:
    v, f = to_arrays(solid)
    np.savez(path, vertices=v, faces=f)


def extrude_z(cs: CS, z0: float, z1: float) -> M:
    """x-y の断面を z0..z1 に押し出す。"""
    return M.extrude(cs.simplify(0.02), float(z1 - z0)).translate([0, 0, float(z0)])


def profile(xs, top, bot) -> CS:
    """x の列に沿った上端 top(x)・下端 bot(x) の帯（x-z でも x-y でも使う）。"""
    pts = [(x, t) for x, t in zip(xs, top)] + [(x, b) for x, b in zip(xs[::-1], bot[::-1])]
    return poly(pts)


def banded(parts, r, bodies, e=0.6, clip=None):
    """y の帯ごとに x-z 断面を作って押し出す。
    parts: [(断面, y0, y1)]、bodies: 保持ボディの箱 [(x0,x1,y0,y1,z0,z1)]（その帯にかかる箱だけ輪郭を足して丸め、
    内側を e だけ残して抜く）。clip: x-z の断面で切る範囲（壁の中に出さない等）。"""
    ys = sorted({y for _, a, b in parts for y in (a, b)})
    out = None
    for y0, y1 in zip(ys[:-1], ys[1:]):
        inside = [cs for cs, a, b in parts if a <= y0 + 1e-9 and b >= y1 - 1e-9]
        if not inside:
            continue
        here = [b for b in bodies if b[2] < y1 - 1e-9 and b[3] > y0 + 1e-9]
        sil = [rect(b[0], b[1], b[4], b[5]) for b in here]
        ins = [rect(b[0] + e, b[1] - e, b[4] + e, b[5] - e) for b in here]
        prof = fillet(union(inside + sil), r)
        if ins:
            prof = prof - union(ins)
        if clip is not None:
            prof = prof ^ clip
        s = extrude_y(prof, y0, y1)
        out = s if out is None else out + s
    return out


def extrude_x(cs: CS, x0: float, x1: float) -> M:
    """y-z の断面 (u=y, v=z) を x0..x1 に押し出す。"""
    solid = M.extrude(cs.simplify(0.02), float(x1 - x0))  # (u, v, w) = (y, z, x)
    return solid.transform([[0, 0, 1, float(x0)], [1, 0, 0, 0], [0, 1, 0, 0]])

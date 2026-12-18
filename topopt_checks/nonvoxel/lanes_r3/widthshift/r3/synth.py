"""わざと細い首・板と、細くない対照の形(拾いすぎの確認用)。manifold3d で作る。

shape(name, req) -> (vertices, faces, truth)   truth は設計で決めた「要求より細い部材を持つか」(True/False)。
薄い・太いの境は要求 req と許容 tol=req/8 から外す(細い=req - 1.0 以下、太い=req + 1.0 以上)。
"""
from __future__ import annotations

import math

import manifold3d as m3
import numpy as np


def _mesh(man):
    g = man.to_mesh64() if hasattr(man, "to_mesh64") else man.to_mesh()
    return np.asarray(g.vert_properties, float)[:, :3], np.asarray(g.tri_verts, np.int64)


def box(x, y, z, at=(0, 0, 0)):
    return m3.Manifold.cube((x, y, z)).translate(at)


def cyl_x(d, length, at=(0, 0, 0)):
    c = m3.Manifold.cylinder(length, d / 2, d / 2, 128).rotate((0, 90, 0))
    return c.translate(at)


def dumbbell(neck_d, req, square=False, length=8.0, block=20.0):
    a = box(block, block, block, (0, -block / 2, -block / 2))
    b = box(block, block, block, (block + length, -block / 2, -block / 2))
    if square:
        n = box(length + 2, neck_d, neck_d, (block - 1, -neck_d / 2, -neck_d / 2))
    else:
        n = cyl_x(neck_d, length + 2, (block - 1, 0, 0))
    return a + b + n


def wedge(angle_deg, req, depth=20.0, length=20.0):
    """先端の内角 angle_deg の楔(刃)。底の太さは十分太い。"""
    half = math.radians(angle_deg / 2)
    h = depth
    w = 2 * h * math.tan(half)
    base = box(max(w, 12.0), length, 12.0, (-max(w, 12.0) / 2, 0, -12.0))
    # 断面の多角形(xz)を y に押し出す
    cs = m3.CrossSection([[(-w / 2, 0), (w / 2, 0), (0, h)]])
    pr = m3.Manifold.extrude(cs, length).rotate((90, 0, 0)).translate((0, length, 0))
    return base + pr


def build(name: str, req: float):
    """(manifold, truth) を返す。truth は「要求より細い部材がある」。"""
    t = 0.5 * req   # 細い部材の寸法の基準 = 要求の半分程度(3 mm/2 mm の首は req=4 で 0.75/0.5)
    if name == "neck_d6":
        return dumbbell(req + 2.0, req), False
    if name == "neckq_d6":
        return dumbbell(req + 2.0, req, square=True), False
    if name.startswith("neck_d"):
        d = float(name[6:])
        return dumbbell(d, req), True
    if name.startswith("neckq_d"):
        d = float(name[7:])
        return dumbbell(d, req, square=True), True
    if name.startswith("plate_t"):
        tt = float(name[7:])
        return box(30, 30, tt), tt < req - 0.5
    if name.startswith("rod_d"):
        d = float(name[5:])
        return cyl_x(d, 30), d < req - 0.5
    if name == "cube":
        return box(30, 24, 20), False
    if name == "sphere":
        return m3.Manifold.sphere(12.0, 96), False
    if name == "rod_fat":
        return cyl_x(req + 3.0, 30), False
    if name == "lbracket":
        tt = req + 2.0
        return box(30, 20, tt) + box(tt, 20, 30), False
    if name == "tbeam":
        tt = req + 2.0
        return box(30, 20, tt, (0, 0, 0)) + box(tt, 20, 24, (15 - tt / 2, 0, tt)), False
    if name == "chamfer":
        c = box(30, 24, 20)
        cut = box(10, 40, 10).rotate((0, 45, 0)).translate((30, -8, 0))
        return c - cut, False
    if name.startswith("wedge"):
        a = float(name[5:])
        return wedge(a, req), (True if a < 35.0 else (None if a < 75.0 else False))
    if name == "plate_hole":
        return box(40, 40, req + 2.0) - m3.Manifold.cylinder(req + 4.0, 6, 6, 96).translate((20, 20, -1)), False
    raise KeyError(name)


def shape(name: str, req: float, seed: int = 0, rotate: bool = False):
    """ランダムに平行移動(と回転)して (頂点, 面, truth)。"""
    man, truth = build(name, req)
    rng = np.random.default_rng(seed)
    if rotate:
        man = man.rotate(tuple(rng.uniform(0, 360, 3)))
    off = rng.uniform(-3, 3, 3)
    man = man.translate(tuple(off))
    v, f = _mesh(man)
    return v, f, truth


NAMES_REQ4 = ["neck_d6", "neck_d3", "neck_d2", "neckq_d3", "neckq_d6", "plate_t3", "plate_t8", "rod_d2", "rod_d3", "rod_fat", "cube", "sphere",
              "lbracket", "tbeam", "chamfer", "plate_hole", "wedge30", "wedge90", "wedge60"]

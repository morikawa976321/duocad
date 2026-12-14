"""パラメトリックな骨組み(板の骨組み)の CAD モデルと、その寸法の最適化。

形 = x-z 面の節点と、節点をつなぐ部材(断面は面内の成 d × 面外の幅 b の長方形、端は面内で丸い)。
部材どうしは smooth-min で隅肉を付けてつなぐ。逃げ(ボルト座面・荷重面の前・壁の向こう)は差で抜く。
形は細格子(0.667 mm)のセル中心の符号付き距離で表し、採点と同じセル中心占有で強度を解く
(common.strength)。メッシュは同じ距離場を符号を揃えて marching cubes する(common.mesh_from_field)。
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass, field

import numpy as np

import common as C


def smin(a, b, k):
    if k <= 0:
        return np.minimum(a, b)
    h = np.clip(0.5 + 0.5 * (b - a) / k, 0.0, 1.0)
    return b * (1 - h) + a * h - k * h * (1 - h)


def strut_sdf(X, Y, Z, p, q, d, b):
    """3D の線分 p→q を芯に、厚み方向を y(線分に直交化)に取った板状の部材の距離。
    断面は厚み方向の幅 b × 面内の成 d、端は面内で半円。"""
    p = np.asarray(p, float); q = np.asarray(q, float)
    t = q - p
    L = float(np.linalg.norm(t)); t = t / max(L, 1e-9)
    u = np.array([0.0, 1.0, 0.0]) - t[1] * t
    nu = np.linalg.norm(u)
    u = u / nu if nu > 1e-6 else np.array([1.0, 0.0, 0.0])
    w = np.cross(t, u)
    RX, RY, RZ = X - p[0], Y - p[1], Z - p[2]
    a = RX * t[0] + RY * t[1] + RZ * t[2]
    bu = RX * u[0] + RY * u[1] + RZ * u[2]
    c = RX * w[0] + RY * w[1] + RZ * w[2]
    d2 = np.hypot(a - np.clip(a, 0.0, L), c) - 0.5 * d
    dy = np.abs(bu) - 0.5 * b
    out = np.hypot(np.maximum(d2, 0), np.maximum(dy, 0))
    return out + np.minimum(np.maximum(d2, dy), 0)


def box_sdf(X, Y, Z, lo, hi):
    c = [(l + h) / 2 for l, h in zip(lo, hi)]
    e = [(h - l) / 2 for l, h in zip(lo, hi)]
    qx, qy, qz = np.abs(X - c[0]) - e[0], np.abs(Y - c[1]) - e[1], np.abs(Z - c[2]) - e[2]
    out = np.sqrt(np.maximum(qx, 0) ** 2 + np.maximum(qy, 0) ** 2 + np.maximum(qz, 0) ** 2)
    return out + np.minimum(np.maximum(qx, np.maximum(qy, qz)), 0)


def cyl_z_sdf(X, Y, Z, cx, cy, r):
    return np.hypot(X - cx, Y - cy) - r


def keepout_sdf(X, Y, Z, ko):
    if ko[0] == "box":
        return box_sdf(X, Y, Z, ko[1], ko[2])
    if ko[0] == "cylz":
        return cyl_z_sdf(X, Y, Z, ko[1], ko[2], ko[3])
    if ko[0] == "half":  # ("half", axis, value, sign): sign*(coord-value) > 0 の側を抜く
        return -(ko[3] * ((X, Y, Z)[ko[1]] - ko[2]))
    raise ValueError(ko)


@dataclass
class Frame:
    nodes: dict                  # 名前 -> (x, y, z)
    struts: list                 # [名前a, 名前b, d(面内の成), b(厚み)]
    panels: list = field(default_factory=list)  # [lo, hi]: 頬板などの箱(寸法決めの対象外)
    fillet: float = 2.0          # 部材どうしの隅肉(smooth-min の幅 mm)
    keepouts: list = field(default_factory=list)  # ("box", lo, hi) / ("cylz", cx, cy, r) / ("half", axis, v, sign)
    mirror_y: float | None = None  # 与えると y=mirror_y の面で鏡映した部材も足す

    def to_json(self):
        return dict(nodes={k: list(map(float, v)) for k, v in self.nodes.items()},
                    struts=[[a, b, float(d), float(w)] for a, b, d, w in self.struts],
                    panels=[[list(map(float, lo)), list(map(float, hi))] for lo, hi in self.panels],
                    fillet=self.fillet, keepouts=self.keepouts, mirror_y=self.mirror_y)

    @staticmethod
    def from_json(d):
        return Frame({k: tuple(v) for k, v in d["nodes"].items()}, [list(s) for s in d["struts"]],
                     [tuple(map(tuple, pn)) for pn in d.get("panels", [])],
                     d.get("fillet", 2.0), d.get("keepouts", []), d.get("mirror_y"))


class Space:
    """細格子のセル中心座標(探索格子全体)と、保持・置いてよい範囲。"""

    def __init__(self, case: C.Case):
        self.case = case
        xs, ys, zs = case.centers()
        self.X, self.Y, self.Z = np.meshgrid(xs, ys, zs, indexing="ij")
        self.X = self.X.astype(np.float32); self.Y = self.Y.astype(np.float32); self.Z = self.Z.astype(np.float32)

    def field(self, fr: Frame, per_strut=False):
        X, Y, Z = self.X, self.Y, self.Z
        phi = None
        parts = []
        def mir(n):
            return (n[0], 2 * fr.mirror_y - n[1], n[2])
        for a, b, d, w in fr.struts:
            s = strut_sdf(X, Y, Z, fr.nodes[a], fr.nodes[b], d, w)
            if fr.mirror_y is not None:
                s = np.minimum(s, strut_sdf(X, Y, Z, mir(fr.nodes[a]), mir(fr.nodes[b]), d, w))
            parts.append(s)
            phi = s if phi is None else smin(phi, s, fr.fillet)
        for lo, hi in fr.panels:
            s = box_sdf(X, Y, Z, lo, hi)
            if fr.mirror_y is not None:
                m = 2 * fr.mirror_y
                s = np.minimum(s, box_sdf(X, Y, Z, (lo[0], m - hi[1], lo[2]), (hi[0], m - lo[1], hi[2])))
            phi = smin(phi, s, fr.fillet)
        for ko in fr.keepouts:
            phi = np.maximum(phi, -keepout_sdf(X, Y, Z, ko))
        return (phi, parts) if per_strut else phi

    def material(self, phi):
        c = self.case
        return ((phi < 0) & c.allowed_f) | c.keep_f


def evaluate_phi(sp: Space, phi, tilt=None):
    mat = sp.material(phi)
    r = C.strength(sp.case, mat, tilt_deg=tilt)
    r["volume"] = C.volume_mm3(mat, sp.case)
    r["phi"], r["mat"] = phi, mat
    return r


def save_phi(sp: Space, phi, path):
    mat = sp.material(phi)
    f = np.where(sp.case.keep_f, np.minimum(phi, -0.05), phi)
    v, faces = C.mesh_from_field(sp.case, f, mat)
    np.savez(path, vertices=v, faces=faces)
    return v, faces


def evaluate(sp: Space, fr: Frame, tilt=None):
    phi, parts = sp.field(fr, per_strut=True)
    mat = sp.material(phi)
    r = C.strength(sp.case, mat, tilt_deg=tilt)
    r["volume"] = C.volume_mm3(mat, sp.case)
    r["phi"], r["parts"], r["mat"] = phi, parts, mat
    return r


def strut_stress(sp: Space, r, nstrut):
    """露出面の応力を最寄りの部材に割り当て、部材ごとの上位 4mm² 値を返す(部材の近くに面が無ければ 0)。"""
    faces = r["faces"]
    lo = r["lo"]
    cell = np.where(np.isfinite(faces), faces, -1.0).max(axis=-1)
    idx = np.argwhere(cell > 0)
    vals = cell[cell > 0]
    gi = idx + lo
    parts = np.stack([p[gi[:, 0], gi[:, 1], gi[:, 2]] for p in r["parts"]], 0)
    owner = parts.argmin(0)
    near = parts.min(0) < 1.5
    out = np.zeros(nstrut)
    hf = sp.case.fine.spacing
    for i in range(nstrut):
        v = np.sort(vals[(owner == i) & near])[::-1]
        if len(v):
            k = min(len(v) - 1, int(math.ceil(4.0 / hf ** 2)) - 1)
            out[i] = v[k]
    return out


def size_frame(sp: Space, fr: Frame, target_mpa, dmin, dmax, iters=8, alpha=0.5, log=print, tilt=None,
               fixed_d=()):
    """満応力設計: 部材ごとの応力比で成 d を伸縮する。最後に一番軽い合格形を返す。"""
    best = None
    hist = []
    for it in range(iters):
        r = evaluate(sp, fr, tilt=tilt)
        if r.get("sf") is None:
            log(f"  it{it} conditions fail")
            return best, hist
        s = strut_stress(sp, r, len(fr.struts))
        ok = r["top_area"] <= target_mpa * 1.0 / 1.0
        rec = dict(it=it, sf=r["sf"], top=r["top_area"], vol=r["volume"], d=[round(x[2], 2) for x in fr.struts],
                   s=[round(float(x), 1) for x in s])
        if tilt:
            rec["sf_tilt"] = r.get("sf_tilt")
        hist.append(rec)
        log(f"  it{it} sf={r['sf']:.3f} vol={r['volume']:.0f} d={rec['d']} s={rec['s']}")
        if r["sf"] >= sp.case.allowable / target_mpa and (best is None or r["volume"] < best[1]):
            best = (Frame.from_json(fr.to_json()), r["volume"], r["sf"])
        for i, st in enumerate(fr.struts):
            if i in fixed_d:
                continue
            ratio = (s[i] / target_mpa) if s[i] > 0 else 0.5
            st[2] = float(np.clip(st[2] * ratio ** alpha, dmin, dmax))
    return best, hist


def save_mesh(sp: Space, fr: Frame, path):
    phi = sp.field(fr)
    mat = sp.material(phi)
    # 保持セルは場を負に寄せ、保持とメッシュの間に隙間を作らない
    f = np.where(sp.case.keep_f, np.minimum(phi, -0.05), phi)
    v, faces = C.mesh_from_field(sp.case, f, mat)
    np.savez(path, vertices=v, faces=faces)
    return v, faces


def dump(fr: Frame, path, **extra):
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(dict(frame=fr.to_json(), **extra), fh, ensure_ascii=False, indent=1, default=float)


def hotspots(sp: Space, r, n=8, key="faces"):
    """露出面の応力の大きいセルの座標(mm)と値。"""
    faces = r[key]
    cell = np.where(np.isfinite(faces), faces, -1.0).max(axis=-1)
    flat = np.argsort(cell.ravel())[::-1][:n]
    idx = np.array(np.unravel_index(flat, cell.shape)).T + r["lo"]
    hf = sp.case.fine.spacing
    org = np.asarray(sp.case.fine.origin)
    return [(tuple(np.round(org + (i + 0.5) * hf, 1)), round(float(cell.ravel()[k]), 1)) for i, k in zip(idx, flat)]

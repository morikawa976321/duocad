"""部品(カプセル=両端が半球の丸棒)の位置と太さを、細格子の材料と完成メッシュへ写す(geometry projection)。

場 phi は負が内側。部品どうしと保持ボディは smooth-min でつなぎ、つなぎ目に隅肉が付くようにする。
材料はセル中心の phi<0、メッシュは common.mesh_from_field で同じ符号のまま切るので、採点の占有化と一致する。
"""
from __future__ import annotations

import json
import sys
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from scipy import ndimage

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common  # noqa: E402
from duocad.topopt import final_check  # noqa: E402


@dataclass
class Layout:
    nodes: np.ndarray                    # (n,3) mm
    bars: list                           # [(i, j, r_mm), ...]
    movable: np.ndarray | None = None    # (n,) bool。False の節点は動かさない(保持ボディに埋めた端)
    blend: float = 1.0                   # 棒どうしの smooth-min の幅 mm(隅肉の大きさ)
    note: str = ""
    kfac: list | None = None             # 骨組みの補正係数(棒ごと)。run.py が保存し、続きから回すときに使う
    blend_keep: float | None = 3.0       # 保持とのつなぎ目の smooth-min 幅 mm。None なら blend と同じ
    opening: float = 0.0                 # 材料に掛ける球の opening の半径 mm(禁止域で削れた薄い切れ端と膜を消す)。0 なら掛けない
    pads: list | None = None             # 保持に重ねる直方体の台 [[lo3, hi3], ...]。固定ボディの断面を深くする部品(骨組みは剛体のまま扱う)

    def to_json(self) -> dict:
        return dict(nodes=np.asarray(self.nodes).round(4).tolist(), bars=[[int(i), int(j), round(float(r), 4)] for i, j, r in self.bars],
                    movable=None if self.movable is None else np.asarray(self.movable).tolist(), blend=self.blend, note=self.note,
                    kfac=None if self.kfac is None else [round(float(k), 4) for k in self.kfac], blend_keep=self.blend_keep, opening=self.opening, pads=self.pads)

    @staticmethod
    def from_json(d: dict) -> "Layout":
        return Layout(np.asarray(d["nodes"], float), [tuple(b) for b in d["bars"]],
                      None if d.get("movable") is None else np.asarray(d["movable"], bool), d.get("blend", 2.0), d.get("note", ""), d.get("kfac"),
                      d.get("blend_keep", d.get("blend", 2.0)), d.get("opening", 0.0), d.get("pads"))

    def save(self, path):
        Path(path).write_text(json.dumps(self.to_json(), indent=1), encoding="utf-8")

    @staticmethod
    def load(path) -> "Layout":
        return Layout.from_json(json.loads(Path(path).read_text(encoding="utf-8")))

    def volume_estimate(self) -> float:
        n = np.asarray(self.nodes)
        return float(sum(np.pi * r * r * np.linalg.norm(n[j] - n[i]) for i, j, r in self.bars))


def smin(a, b, k):
    """多項式 smooth-min。k<=0 なら min。"""
    if k <= 0:
        return np.minimum(a, b)
    h = np.clip(0.5 + 0.5 * (b - a) / k, 0.0, 1.0)
    return b * (1 - h) + a * h - k * h * (1 - h)


class Domain:
    """題材ごとの細格子・保持の距離場・禁止域。"""

    def __init__(self, case: common.Case, exclusion: np.ndarray):
        self.case = case
        self.fine = case.fine
        self.h = case.fine.spacing
        self.xyz = case.centers()
        keep = case.keep_f
        # 保持の符号付き距離(セル中心、mm)
        self.phi_keep = (ndimage.distance_transform_edt(~keep) - ndimage.distance_transform_edt(keep)) * self.h
        self.phi_keep = np.where(keep, np.minimum(self.phi_keep, -0.5 * self.h), np.maximum(self.phi_keep, 0.5 * self.h))
        self.exclusion = exclusion & ~keep
        self.allowed = case.allowed_f & ~self.exclusion
        self.blend_keep = None   # 保持とのつなぎ目の smooth-min 幅。None なら棒どうしと同じ

    def index_box(self, lo_mm, hi_mm):
        o, h = np.asarray(self.fine.origin), self.h
        lo = np.clip(np.floor((np.asarray(lo_mm) - o) / h - 0.5).astype(int), 0, self.fine.shape)
        hi = np.clip(np.ceil((np.asarray(hi_mm) - o) / h + 0.5).astype(int) + 1, 0, self.fine.shape)
        return lo, hi

    def bar_field(self, a, b, r, pad):
        """カプセルの符号付き距離を、その周りの箱だけで計算して返す (lo, hi, phi)。"""
        lo, hi = self.index_box(np.minimum(a, b) - r - pad, np.maximum(a, b) + r + pad)
        X, Y, Z = (c[l:u] for c, l, u in zip(self.xyz, lo, hi))
        P = np.stack(np.meshgrid(X, Y, Z, indexing="ij"), -1)
        ab = b - a
        L2 = float(ab @ ab)
        t = np.zeros(P.shape[:3]) if L2 < 1e-12 else np.clip(((P - a) @ ab) / L2, 0, 1)
        d = np.linalg.norm(P - (a + t[..., None] * ab), axis=-1) - r
        return lo, hi, d

    def field(self, lay: Layout) -> np.ndarray:
        k = lay.blend
        big = 1e3
        phi_bars = np.full(self.fine.shape, big)
        n = np.asarray(lay.nodes, float)
        for i, j, r in lay.bars:
            lo, hi, d = self.bar_field(n[i], n[j], float(r), pad=k + 2 * self.h)
            sl = tuple(slice(l, u) for l, u in zip(lo, hi))
            phi_bars[sl] = smin(phi_bars[sl], d, k)
        kk = lay.blend_keep if lay.blend_keep is not None else k
        if self.blend_keep is not None:
            kk = self.blend_keep
        phi_keep = self.phi_keep
        for lo, hi in (lay.pads or ()):
            c = (np.asarray(lo, float) + np.asarray(hi, float)) / 2
            half = (np.asarray(hi, float) - np.asarray(lo, float)) / 2
            X, Y, Z = np.meshgrid(*self.xyz, indexing="ij", sparse=True)
            q = [np.abs(X - c[0]) - half[0], np.abs(Y - c[1]) - half[1], np.abs(Z - c[2]) - half[2]]
            out = np.sqrt(sum(np.maximum(qi, 0) ** 2 for qi in q))
            inn = np.minimum(np.maximum(np.maximum(q[0], q[1]), q[2]), 0)
            phi_keep = np.minimum(phi_keep, out + inn)
        phi = smin(phi_bars, phi_keep, kk)
        return phi

    def material(self, lay: Layout):
        phi = self.field(lay)
        mat = ((phi < 0) & self.allowed) | self.case.keep_f
        if lay.opening > 0:
            r = lay.opening / self.h
            core = ndimage.distance_transform_edt(mat) > r
            mat = (ndimage.distance_transform_edt(~core) <= r) | self.case.keep_f
        # 保持とつながらない破片を落とす(単一ソリッドの条件)
        lab, nlab = ndimage.label(mat)
        if nlab > 1:
            keep_labels = np.unique(lab[self.case.keep_f])
            keep_labels = keep_labels[keep_labels > 0]
            mat = np.isin(lab, keep_labels)
        return phi, mat

    def mesh(self, phi, mat):
        return common.mesh_from_field(self.case, np.where(self.exclusion & ~self.case.keep_f, np.maximum(phi, 1.0), phi), mat)


def attribute_faces(dom: Domain, lay: Layout, res: dict, face_regions=None):
    """露出面の応力を最寄りの部品へ割り当て、部品ごとの上位 4 mm² 値を返す。保持寄りの面は -1 番に入れる。"""
    faces, lo = res["faces"], res["lo"]
    cellmax = np.nanmax(np.where(np.isfinite(faces), faces, -np.inf), axis=-1)
    idx = np.argwhere(np.isfinite(cellmax) & (cellmax > -np.inf))
    vals_cells = faces[tuple(idx.T)]                      # (m,6)
    gi = idx + lo
    P = np.stack([dom.xyz[a][gi[:, a]] for a in range(3)], 1)
    n = np.asarray(lay.nodes, float)
    D = np.full((len(P), len(lay.bars)), np.inf)
    for b, (i, j, r) in enumerate(lay.bars):
        a_, b_ = n[i], n[j]
        ab = b_ - a_
        L2 = max(float(ab @ ab), 1e-12)
        t = np.clip(((P - a_) @ ab) / L2, 0, 1)
        D[:, b] = np.linalg.norm(P - (a_ + t[:, None] * ab), axis=1) - r
    dk = dom.phi_keep[tuple(gi.T)]
    owner = np.argmin(D, 1)
    owner = np.where(dk < D[np.arange(len(P)), owner] - 0.5, -1, owner)
    # 固定ボディの付け根の近くで保持に寄った面は、その付け根(仮想の棒 nbar+fi)へ
    for fi, (lo, hi) in enumerate(face_regions or ()):
        inside = np.all((P >= np.asarray(lo)) & (P <= np.asarray(hi)), axis=1) & ((owner == -1) | (dk < 1.0))
        owner = np.where(inside, len(lay.bars) + fi, owner)
    hf = dom.h
    out = {}
    for b in range(-1, len(lay.bars) + len(face_regions or ())):
        v = vals_cells[owner == b]
        v = v[np.isfinite(v)]
        if v.size == 0:
            out[b] = 0.0
            continue
        out[b] = float(final_check.top_area_value(v, final_check.TOP_AREA_MM2, hf)) if v.size >= 3 else float(v.max())
    # 最大点の位置(報告用)
    flat = np.where(np.isfinite(vals_cells), vals_cells, -np.inf).max(1)
    top = np.argsort(flat)[::-1][:5]
    hot = [(P[t].round(1).tolist(), round(float(flat[t]), 1), int(owner[t])) for t in top]
    return out, hot

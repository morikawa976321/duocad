"""提出メッシュを採点(score2)と同じ格子で占有化し、PARDISO で安全率を測る(採点の速い写し)。

採点は finalize(保持を足し除外を引く)後のメッシュを探索格子の 1/k へ占有化して解く(k は 0.667 mm と 0.5 mm、
hanger は要素数とメモリの上限で決まる)。細格子は探索格子に揃っているので、全体の 1/k 格子で占有化すれば切り出しと同じ。
"""
from __future__ import annotations

import math

import numpy as np

import core
from duocad.topopt import final_check, finalize, voxelize

_CASES: dict = {}


def case_at(name: str, factor: int, light: bool = False, shift=(0.0, 0.0, 0.0)) -> core.Case:
    key = (name, factor, light, tuple(shift))
    if key not in _CASES:
        _CASES[key] = core.load_case(name, factor, light=light, shift=shift)
    return _CASES[key]


def score_factor(name: str, v: np.ndarray, material_mm3: float) -> tuple[int, float]:
    """採点の公式格子の分割数(final_check._occupy の選び方)と粗さの割り増し。小さい題材は 3。"""
    c = case_at(name, 1, light=True)
    h = float(c.grid.spacing)
    lo, hi = final_check._crop(c.grid, v)
    elements = int(np.prod(hi - lo))
    count = int(math.ceil(material_mm3 / h ** 3))
    factor, _solver = final_check.refine_factor(elements, count, h, final_check._available_memory_bytes())
    return factor, final_check.coarse_penalty(h / factor)


def finalized(name: str, v, f):
    c = case_at(name, 1, light=True)
    v2, f2 = finalize.finalize(np.asarray(v, float), np.asarray(f, np.int64), c.prob.keep_shapes, c.prob.exclude_shapes)
    return np.asarray(v2, float), np.asarray(f2, np.int64)


def occupy(name: str, factor: int, v, f) -> np.ndarray:
    c = case_at(name, factor, light=True)
    soup = voxelize.TriangleSoup(positions=v, triangles=f, face_index=np.zeros(len(f), dtype=np.int64))
    return voxelize.occupancy(soup, c.fine, allow_empty=True)[0]


def sf_at(name: str, factor: int, v, f, penalty: float = 1.0, mat=None) -> float | None:
    """finalize 済みのメッシュ (v, f) の安全率を 1/factor 格子で測る(割り増し penalty を掛けた値)。"""
    c = case_at(name, factor, light=True)
    if mat is None:
        mat = occupy(name, factor, v, f)
    r = core.strength(c, mat, want_field=False)
    return None if r.get("sf") is None else r["sf"] / penalty

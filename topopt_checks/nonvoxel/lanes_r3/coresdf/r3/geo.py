"""保持ソリッドと除外ソリッドの「本物の形」からの符号付き距離(格子のセル中心の値)。

proto_sdf_remodel は保持・設計空間の境を粗格子セルの階段(exact_grid_sdf)で持つ。保持の境は最大 h/2 ずれ、除外ソリッドの境は
finalize が本物の形で引くので、階段の外へ出た分が切れて細る。ここでは細かい格子(h/refine)で占有化して距離変換し、
粗格子のセル中心へ縮める(周りの 8 点の平均 = 3 重線形補間)。
"""
from __future__ import annotations

import numpy as np
import scipy.ndimage as ndi

from duocad.topopt import finalize, voxelize


def shape_soup(shape):
    v, f = finalize.tessellate_body(shape)[:2]
    return voxelize.TriangleSoup(positions=np.asarray(v, float), triangles=np.asarray(f),
                                 face_index=np.zeros(len(f), dtype=np.int64))


def signed_distance_of_shapes(shapes, grid, refine: int = 4, margin_cells: int = 4):
    """shapes の和の符号付き距離(内側が正、mm)を粗格子 `grid` のセル中心で返す。形が無ければ None。

    形の外接箱から margin_cells セル離れた所は ±margin の定数(中身の無い所の距離は使わない)。
    """
    shapes = list(shapes or ())
    if not shapes:
        return None
    h = float(grid.spacing)
    shape = tuple(int(n) for n in grid.shape)
    soups = [shape_soup(s) for s in shapes]
    lo = np.min([s.bbox[0] for s in soups], axis=0)
    hi = np.max([s.bbox[1] for s in soups], axis=0)
    origin = np.asarray(grid.origin, float)
    i0 = np.clip(np.floor((lo - origin) / h).astype(int) - margin_cells, 0, shape)
    i1 = np.clip(np.ceil((hi - origin) / h).astype(int) + margin_cells, 0, shape)
    sub_shape = tuple(int(b - a) for a, b in zip(i0, i1))
    if min(sub_shape) <= 0:
        return np.full(shape, -1e3)
    hf = h / refine
    fine = voxelize.Grid(origin=tuple(origin + i0 * h), spacing=hf, shape=tuple(n * refine for n in sub_shape))
    occ = np.zeros(fine.shape, bool)
    for soup in soups:
        occ |= voxelize.occupancy(soup, fine, allow_empty=True)[0]
    if not occ.any():
        return np.full(shape, -1e3)
    d_in = ndi.distance_transform_edt(occ, sampling=hf)
    d_out = ndi.distance_transform_edt(~occ, sampling=hf)
    sd = np.where(occ, d_in - 0.5 * hf, -(d_out - 0.5 * hf))
    # 粗セル中心は細格子の添字 refine*i + refine/2 - 0.5 (refine=4 なら 1.5 と 2.5 の中間 = 2) の 8 点平均
    r = refine
    a = r // 2 - 1
    b = r // 2
    s = sd.reshape(sub_shape[0], r, sub_shape[1], r, sub_shape[2], r)
    if r % 2 == 0:
        sel = s[:, [a, b]][:, :, :, [a, b]][:, :, :, :, :, [a, b]]
        coarse = sel.mean(axis=(1, 3, 5))
    else:
        coarse = s[:, r // 2, :, r // 2, :, r // 2]
    out = np.full(shape, -1e3)
    # 外接箱の外側は「外側へ margin」の値で埋める(形から十分遠い)
    out[i0[0]:i1[0], i0[1]:i1[1], i0[2]:i1[2]] = coarse
    return out

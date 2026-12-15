"""四面体の密度場から水密な単一ソリッドの三角形面を取り出す。"""
from __future__ import annotations

import numpy as np
from scipy import ndimage
from scipy.interpolate import LinearNDInterpolator
from skimage.measure import marching_cubes

from . import geom, tetmesh


def nodal_density(mesh, rho, vol):
    n = len(mesh.nodes)
    num = np.bincount(mesh.tets.ravel(), weights=np.repeat(rho * vol, 4), minlength=n)
    den = np.bincount(mesh.tets.ravel(), weights=np.repeat(vol, 4), minlength=n)
    return num / np.maximum(den, 1e-30)


def surface(case, mesh, rho, vol, *, spacing=0.5, sigma=0.0, level=0.5, log=print):
    """戻り値 (vertices, faces, info)。保持ボディにつながらない塊は捨て、内部の空洞は埋める。"""
    nd = nodal_density(mesh, rho, vol)
    hot = mesh.nodes[nd > 0.05]
    lo = hot.min(0) - 2.0
    hi = hot.max(0) + 2.0
    axes = [np.arange(lo[i], hi[i] + spacing, spacing) for i in range(3)]
    shape = tuple(len(a) for a in axes)
    X = np.stack(np.meshgrid(*axes, indexing='ij'), -1).reshape(-1, 3)
    f = LinearNDInterpolator(mesh.nodes, nd, fill_value=0.0)(X)
    # 条件面の前の空き(ボルト穴・座面・壁・荷重の取り付け面)は格子でも空ける
    cand = np.flatnonzero(f > 0.2)
    hit = tetmesh.condition_void(case, X[cand])
    hit[hit] = ~(np.abs(geom.winding_number(X[cand[hit]], case.keep_tris)) > 0.5)
    f[cand[hit]] = 0.0
    f = f.reshape(shape)
    if sigma > 0:
        f = ndimage.gaussian_filter(f, sigma)
    solid = f > level
    lab, nlab = ndimage.label(solid)
    # 保持ボディの内側の格子点が属する塊だけを残す
    cand = np.flatnonzero(solid.ravel())
    inside = np.abs(geom.winding_number(X[cand], case.keep_tris)) > 0.5
    keep_labels = np.unique(lab.ravel()[cand[inside]])
    keep_labels = keep_labels[keep_labels > 0]
    main = np.isin(lab, keep_labels)
    filled = ndimage.binary_fill_holes(main)
    g = np.where(main, f, np.minimum(f, level - 1e-3))
    g[filled & ~main] = 1.0
    g = np.pad(g, 1)
    v, faces, _, _ = marching_cubes(g, level=level, spacing=(spacing,) * 3)
    v = v - spacing + lo
    t = v[faces]
    signed = np.einsum('ij,ij->i', t[:, 0], np.cross(t[:, 1], t[:, 2])).sum() / 6
    if signed < 0:
        faces = faces[:, [0, 2, 1]]
    info = dict(components=int(nlab), kept_components=int(len(keep_labels)),
                cavity_cells=int((filled & ~main).sum()), raw_volume=float(abs(signed)))
    log(f'  extract: comps {nlab} kept {len(keep_labels)} cavity {info["cavity_cells"]} vol {abs(signed):.0f} '
        f'tris {len(faces)}')
    return v, faces.astype(np.int64), info

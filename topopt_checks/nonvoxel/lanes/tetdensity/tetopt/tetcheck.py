"""最終の密度(しきい値 0.5)を 0/1 にした四面体モデルで、採点と同じ規則(露出面の応力を大きい順に面積 4mm² まで、
境界条件から 2mm と保持ボディは除く)の値を出し、採点の値と並べる。

    .venv/Scripts/python.exe -m tetopt.tetcheck <case> work/<case>/vt<N>.design.npz
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
from scipy.spatial import cKDTree

from . import case as cs, fem, simp, tetmesh


def main():
    name, path = sys.argv[1], Path(sys.argv[2])
    c = cs.load(name)
    d = np.load(path)
    mesh = tetmesh.TetMesh(d['nodes'], d['tets'], d['keep'], d['void'])
    solid = (d['rho'] > 0.5) | mesh.keep
    m = tetmesh.crop(mesh, solid)
    fixed = simp.fixed_nodes(c, m)
    F = simp.load_vectors(c, m)
    el = fem.Elastic(m.nodes, m.tets, c.youngs_mpa, simp.NU, fixed)
    U = el.solve(np.ones(len(m.tets)), F)[:, 0]
    vm = el.von_mises(U)
    # 露出面: 1 要素にしか属さない面
    loc = np.array([[0, 1, 2], [0, 1, 3], [0, 2, 3], [1, 2, 3]])
    faces = np.sort(m.tets[:, loc].reshape(-1, 3), axis=1)
    owner = np.repeat(np.arange(len(m.tets)), 4)
    _, inv, cnt = np.unique(faces, axis=0, return_inverse=True, return_counts=True)
    ext = cnt[inv] == 1
    X = m.nodes[faces[ext]]
    area = 0.5 * np.linalg.norm(np.cross(X[:, 1] - X[:, 0], X[:, 2] - X[:, 0]), axis=1)
    e = owner[ext]
    bc = np.flatnonzero(fixed | (np.abs(F.reshape(-1, 3)).sum(1) > 0))
    far = cKDTree(m.nodes[bc]).query(X.mean(1))[0] >= 2.0
    ok = far & ~m.keep[e]
    order = np.argsort(vm[e][ok])[::-1]
    acc = np.cumsum(area[ok][order])
    top = float(vm[e][ok][order][min(np.searchsorted(acc, 4.0), len(order) - 1)])
    peak = float(vm[e][ok].max())
    sc = json.loads(path.with_name(path.name.replace('.design.npz', '.score.json')).read_text(encoding='utf-8'))
    out = dict(case=name, tets=int(len(m.tets)), tet_top_area_mpa=top, tet_peak_mpa=peak,
               tet_sf=c.allowable_mpa / top, score_top_area_mpa=sc.get('top_area_mpa'), score_sf=sc.get('safety_factor'),
               score_peak_mpa=sc.get('peak_mpa'), tet_peak_pos=m.nodes[m.tets[e[ok][order[0]]]].mean(0).round(1).tolist())
    print(json.dumps(out, ensure_ascii=False))


if __name__ == '__main__':
    main()

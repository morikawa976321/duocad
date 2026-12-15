"""題材の読み込み。採点スクリプト(ref/score.py)の load_case を使い、要る値だけ numpy で取り出す。"""
from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path

import numpy as np

REF = Path((__import__("pathlib").Path(__file__).resolve().parents[3].as_posix() + "/ref"))
if str(REF) not in sys.path:
    sys.path.insert(0, str(REF))
import score  # noqa: E402  (ref/score.py。読むだけで書き換えない)


@dataclass
class Case:
    name: str
    origin: np.ndarray
    spacing: float
    shape: tuple
    mask: np.ndarray
    keep_cells: np.ndarray
    keep_tris: np.ndarray        # (m,3,3) 保持ボディの三角形(外向き)
    keep_fid: np.ndarray         # (m,) 面ID
    fixed_faces: tuple
    load_faces: tuple
    forces: tuple                # 荷重面ごとの合力 [N]
    allowable_mpa: float
    youngs_mpa: float
    hull_tris: np.ndarray        # 保持ボディの凸包(余白なし)
    hull_planes: np.ndarray
    margin: float
    min_width_mm: float

    def face_tris(self, face_id):
        return self.keep_tris[self.keep_fid == face_id]

    def body_of_face(self, face_id):
        """面が属する保持ボディの番号(三角形の頂点共有でつながる塊)。"""
        if not hasattr(self, '_body'):
            v = np.round(self.keep_tris.reshape(-1, 3), 6)
            _, vid = np.unique(v, axis=0, return_inverse=True)
            vid = vid.reshape(-1, 3)
            parent = np.arange(vid.max() + 1)
            def find(a):
                while parent[a] != a:
                    parent[a] = parent[parent[a]]
                    a = parent[a]
                return a
            for a, b, c in vid:
                ra, rb, rc = find(a), find(b), find(c)
                parent[rb] = ra
                parent[find(rc)] = ra
            self._body = np.array([find(t[0]) for t in vid])
        return int(np.unique(self._body[self.keep_fid == face_id])[0])

    def bodies(self):
        """{ボディ番号: 三角形 (m,3,3)}"""
        self.body_of_face(int(self.keep_fid[0]))
        return {int(b): self.keep_tris[self._body == b] for b in np.unique(self._body)}


def load(name: str) -> Case:
    prob = score.load_case(name)
    try:
        c, s = prob.prepared.conditions, prob.prepared.space
        g = s.grid
        soup = s.soup
        tris = np.asarray(soup.positions, float)[np.asarray(soup.triangles)]
        signed = np.einsum('ij,ij->i', tris[:, 0], np.cross(tris[:, 1], tris[:, 2])).sum() / 6
        if signed < 0:
            tris = tris[:, [0, 2, 1]]
        return Case(name=name, origin=np.asarray(g.origin, float), spacing=float(g.spacing), shape=tuple(g.shape),
                    mask=np.asarray(s.mask, bool).copy(), keep_cells=np.asarray(c.keep_cells, bool).copy(),
                    keep_tris=tris, keep_fid=np.asarray(soup.face_index).copy(),
                    fixed_faces=tuple(int(x) for x in c.fixed_faces), load_faces=tuple(int(x) for x in c.load_faces),
                    forces=tuple(np.asarray(f, float) for f in c.forces), allowable_mpa=float(c.allowable_mpa),
                    youngs_mpa=float(c.youngs_modulus_mpa), hull_tris=np.asarray(s.hull_triangles, float).copy(),
                    hull_planes=np.asarray(s.hull_planes, float).copy(), margin=float(s.margin),
                    min_width_mm=float(prob.resolved.min_width.requested_mm))
    finally:
        prob.cleanup()

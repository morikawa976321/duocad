"""仕上げ(run2c / run2e の Finisher)の幅の直しを、小さい球から始める形に替える(12/20)。ladder.attach の後に attach する。

元の直しは半径 req − w/2 の球を足す。k2(壁掛けフック)では太さ 0.75〜1.6 mm の点 21 個に半径 4.2〜4.6 mm の球が載り、11.5k → 14.8k(+29%)。
req/2 なら幅は同じく合格で 11.9k(+4%)だった(lanes/loop/width_diag.py)。
1. 球は req/2。前に足した球の近く(2 セル以内)がまた細いと出たときだけ req − w/2 にする(設計空間の縁で球が切られる所、corec4 と同じ事情)。
2. official() の時点で直し、直した形の安全率で候補を選ぶ(元は直す前の安全率で選ぶので、直せば足りる軽い形を試さなかった)。
3. それでも幅が足りなければ、元の judged() の直し(大きい球)がそのまま働く。
"""
import numpy as np
from scipy import ndimage
from scipy.spatial import cKDTree

import core
import judge

ROUNDS = 5


def attach(mod):
    from duocad.topopt import final_width, voxelize
    F = mod.Finisher
    old_official, old_judged, old_shifted = F.official, F.judged, F.shifted

    def repair(self, key, mat):
        c, h, req = self.c3, float(self.c3.grid.spacing), self.c3.min_width
        fs, org = float(c.fine.spacing), np.asarray(c.fine.origin)
        seen, start, n_pts = np.zeros((0, 3)), mat, []
        for _ in range(ROUNDS):
            vf, ff = judge.finalized(self.name, *mod.write_mesh(c, mat))
            if final_width.measure(vf, ff, spacing=h, required_mm=req)["status"] == "pass":
                break
            sg = final_width._sampling_grid(vf, h, final_width.MAX_SAMPLES)
            soup = voxelize.TriangleSoup(positions=vf, triangles=ff, face_index=np.zeros(len(ff), dtype=np.int64))
            pts, w = mod.thin_points(voxelize.occupancy(soup, sg, allow_empty=True)[0], (req - sg.spacing) / sg.spacing)
            xyz = np.asarray(sg.origin) + (pts + 0.5) * sg.spacing
            ijk = np.clip(np.floor((xyz - org) / fs).astype(int), 0, np.asarray(mat.shape) - 1)
            mine = ~self.keep_near()[tuple(ijk.T)]
            w, ijk = w[mine] * sg.spacing, ijk[mine]
            if not len(ijk):
                break
            again = cKDTree(seen).query(ijk)[0] <= 2.0 if len(seen) else np.zeros(len(ijk), bool)
            rad = np.where(again, np.maximum(0.5 * req, req - 0.5 * w), 0.5 * req) / fs + 0.5
            seen = np.concatenate([seen, ijk])
            n_pts.append(f"{len(ijk)}({int(again.sum())})")
            radius = np.full(mat.shape, -1.0)
            np.maximum.at(radius, tuple(ijk.T), rad)
            dist, ind = ndimage.distance_transform_edt(radius < 0, return_indices=True)
            mat = ndimage.binary_fill_holes(mat | ((dist <= radius[tuple(ind)]) & c.domain)) & c.domain
            if hasattr(mod, "reopen"):
                mat = mod.reopen(c, mat, 0.5 * req / fs)
        if n_pts:
            sf = core.strength(c, mat, want_field=False).get("sf")
            self.cache[key] = (sf, mat.sum() * fs ** 3, mat)
            self.added[key] = mat & ~start
            self.log(f"  {mod.label(key)} 幅の直し: 細い点(うち同じ所) {' → '.join(n_pts)}  vol={start.sum() * fs ** 3:.0f} → {mat.sum() * fs ** 3:.0f} sf(1/3)={sf}")
        self.fixed.add(key)

    def setup(self):
        if not hasattr(self, "fixed"):
            self.fixed, self.added = set(), {}

    def official(self, off):
        setup(self)
        new = off not in self.cache
        got = old_official(self, off)
        if new and got[0] is not None:
            repair(self, off, got[2])
        return self.cache[off]

    def judged(self, key):
        setup(self)
        if key not in self.judged_cache and key not in self.fixed and self.cache.get(key, (None,))[0] is not None:
            repair(self, key, self.cache[key][2])   # 補強した形(tuple の鍵)は official を通らない
        return old_judged(self, key)

    def shifted(self, off):   # 補強は場から作り直すので、直しで足した所も場に残す
        psi = old_shifted(self, off)
        add = getattr(self, "added", {}).get(off)
        return psi if add is None else np.where(add, np.minimum(psi, -0.3), psi)

    F.official, F.judged, F.shifted = official, judged, shifted

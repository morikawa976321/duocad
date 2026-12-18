"""レベルセットの反復(r3/ls/lsopt.py、随伴感度の速度)の応力の判定を、切断セルに替える。

    python ls_cut.py <case> vox|hybrid [--reading S|X|PM] [--h 1.0] [--p 1] [--gamma 1e-3] [--tag name]

vox:    元のまま(ボクセルの解析)。同じ既定値の基準。
hybrid: 速度を決める随伴感度は、元のボクセルの解析から取る(切断セルの随伴は作っていない)。体積を制御する量
        (上位 4 mm² の応力 top・安全率 sf・最大 peak)と、仕上げのオフセット探索の安全率は、切断セルの解析に替える。
        形は材料マスクの符号付き距離を 0.8 セルでぼかした場(write_mesh と同じ)。応力は、その場の marching cubes の面
        の三角形の重心で測る(材料の側へ 1e-5 mm)。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

import numpy as np
from scipy import ndimage

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE / "ls"))
import cc  # noqa: E402
import core  # noqa: E402
import lsopt  # noqa: E402
import run2  # noqa: E402
from util import sample_triangles, top_area_value  # noqa: E402

OWNER_DEPTH_MM = 0.667 / 2


class CutJudge:
    def __init__(self, case, h=1.0, p=1, n=8, reading="S", alpha=1e-6, kappa=1e3, gamma=0.0):
        from duocad.topopt import anchor, stress
        self.case, self.h, self.p, self.n, self.reading = case, float(h), p, n, reading
        self.alpha, self.kappa, self.gamma = alpha, kappa, gamma
        prob = case.prob
        cond, space = prob.prepared.conditions, prob.prepared.space
        soup = space.soup
        tri = lambda k: soup.positions[soup.triangles[soup.face_index == k]]
        self.fixed = [sample_triangles(tri(k), 0.25) for k in cond.fixed_faces]
        self.load = [sample_triangles(tri(k), 0.25) for k in cond.load_faces]
        self.forces = [np.asarray(f, float) for f in cond.forces]
        nodes = [anchor.face_node_ids(cond.table, k) for k in tuple(cond.fixed_faces) + tuple(cond.load_faces)]
        self.layer = stress.boundary_layer_cells(case.grid.shape, np.concatenate(nodes))
        self.keep_c = np.asarray(case.keep_c, bool)
        self.E, self.allow = float(cond.youngs_modulus_mpa), float(cond.allowable_mpa)
        self.calls = 0
        self.seconds = 0.0

    def excluded(self, pts):
        g = self.case.grid
        idx = np.floor((pts - np.asarray(g.origin, float)) / float(g.spacing)).astype(np.int64)
        shape = np.asarray(g.shape)
        inside = np.all((idx >= 0) & (idx < shape), axis=1)
        out = np.zeros(len(pts), bool)
        ii = idx[inside]
        out[inside] = (self.layer | self.keep_c)[ii[:, 0], ii[:, 1], ii[:, 2]]
        return out

    def field(self, mat):
        """材料マスクの符号付き距離(セルの単位、負が内側)を 0.8 セルでぼかした場(lsopt.write_mesh と同じ)。"""
        sdf = (ndimage.distance_transform_edt(~mat) - 0.5) - (ndimage.distance_transform_edt(mat) - 0.5)
        sdf = np.where(mat, -np.maximum(-sdf, 0.5), np.maximum(sdf, 0.5))
        return ndimage.gaussian_filter(sdf, 0.8)

    def __call__(self, mat):
        from skimage import measure
        t0 = time.perf_counter()
        fine = self.case.fine
        sp = float(fine.spacing)
        fo = np.asarray(fine.origin, float)
        F = self.field(mat)
        idx = np.argwhere(mat)
        lo = fo + (idx.min(0) - 2) * sp
        hi = fo + (idx.max(0) + 3) * sp
        h = self.h
        ao = np.asarray(self.case.grid.origin, float)
        origin = ao + h * (np.floor((lo - ao) / h) - 1)
        nel = tuple(int(k) for k in np.ceil((hi - origin) / h).astype(int) + 1)
        geo = cc.GridFieldGeometry(F * sp, fo, sp, origin, h, nel, n=self.n)
        model = cc.Model(geo, origin, h, nel, p=self.p, E=self.E, nu=0.3, alpha=self.alpha, gamma=self.gamma)
        model._numbering()
        pts = np.vstack([a for a, _ in self.fixed])
        w = np.concatenate([b for _, b in self.fixed])
        r, c, v, _ = model.penalty(pts, w, self.kappa * self.E / h)
        model.assemble(extra=(r, c, v))
        f = np.zeros(model.ndof)
        for (lp, lw), force in zip(self.load, self.forces):
            fi, _ = model.load(lp, lw, force)
            f += fi
        model.solve(f)
        # 面: 場の marching cubes(セル中心の座標)
        Fp = np.pad(F, 1, constant_values=1.0)
        verts, faces, _n, _ = measure.marching_cubes(Fp, level=0.0, spacing=(sp, sp, sp))
        verts = verts + fo + 0.5 * sp - sp
        tri = verts[faces]
        area = 0.5 * np.linalg.norm(np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0]), axis=1)
        cen = tri.mean(axis=1)
        inward = self._inward(F, cen, sp, fo)          # 場の勾配は外向き(内側が負)
        mem = ~self.excluded(cen + OWNER_DEPTH_MM * inward)
        P, A, N = cen[mem], area[mem], inward[mem]

        def vm(depth):
            s, ok = model.stress_at(P + depth * N)
            val = cc.von_mises(s)
            val[~ok] = 0.0
            return np.nan_to_num(val, nan=0.0)

        S = vm(1e-5)
        if self.reading == "S":
            val = S
        elif self.reading == "PM":
            val = vm(0.4)
        else:
            val = 2 * vm(0.25) - vm(0.5)
        top = top_area_value(val, A, 4.0)
        self.calls += 1
        self.seconds += time.perf_counter() - t0
        return dict(sf=self.allow / top, top=float(top), peak=float(val.max()), cells=int(mat.sum()),
                    seconds=time.perf_counter() - t0, residual=model.residual, ndof=int(model.ndof),
                    sf_S=self.allow / top_area_value(S, A, 4.0))

    @staticmethod
    def _inward(F, pts, sp, fo):
        """場の勾配(外向き)から、点の内向きの単位法線。"""
        gx, gy, gz = np.gradient(F, sp)
        ijk = np.clip(np.floor((pts - fo) / sp).astype(int), 0, np.array(F.shape) - 1)
        g = np.stack([gx[tuple(ijk.T)], gy[tuple(ijk.T)], gz[tuple(ijk.T)]], 1)
        g /= np.maximum(np.linalg.norm(g, axis=1, keepdims=True), 1e-12)
        return -g


def install(judge_factory):
    """core.strength を、体積の制御量と仕上げの安全率だけ切断セルに替えた版にする(1 mm 以下の格子だけ。2 mm の段は元のまま)。
    随伴感度 sens はボクセルのまま。want_field 付きの呼び出しの drive(面の駆動応力)は、top と同じ尺度になるよう
    切断セルの top / ボクセルの top を掛ける。"""
    orig = core.strength
    cache = {}

    def strength(case, material_f, want_field=True, tilt_deg=None, adjoint=False):
        if float(case.fine.spacing) > 1.0 + 1e-6:
            return orig(case, material_f, want_field=want_field, tilt_deg=tilt_deg, adjoint=adjoint)
        key = id(case)
        if key not in cache:
            cache[key] = judge_factory(case)
        judge = cache[key]
        if want_field or adjoint or tilt_deg:
            res = orig(case, material_f, want_field=want_field, tilt_deg=tilt_deg, adjoint=adjoint)
            if res.get("sf") is None:
                return res
            cut = judge(material_f)
            ratio = cut["top"] / max(res["top"], 1e-9)
            if "drive" in res:
                res["drive"] = res["drive"] * ratio
            res.update(sf_voxel=res["sf"], top_voxel=res["top"], sf=cut["sf"], top=cut["top"], peak=cut["peak"])
            return res
        cut = judge(material_f)
        return dict(sf=cut["sf"], top=cut["top"], peak=cut["peak"], cells=cut["cells"])

    core.strength = strength
    return orig, cache


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("case")
    ap.add_argument("mode", choices=("vox", "hybrid"))
    ap.add_argument("--reading", default="X")
    ap.add_argument("--h", type=float, default=1.0)
    ap.add_argument("--p", type=int, default=1)
    ap.add_argument("--n", type=int, default=8)
    ap.add_argument("--gamma", type=float, default=1e-3)
    ap.add_argument("--tag", default="")
    ap.add_argument("--iters1", default="12")
    ap.add_argument("--iters", default="25")
    a = ap.parse_args()
    out = HERE / "out" / "ls2"
    out.mkdir(parents=True, exist_ok=True)
    tag = a.tag or f"{a.mode}_{a.case}"
    run2.OUT = out
    run2.SUB = out
    cache = {}
    if a.mode == "hybrid":
        _orig, cache = install(lambda case: CutJudge(case, a.h, a.p, a.n, a.reading, gamma=a.gamma))
    sys.argv = ["run2", a.case, "--out", str(out / f"{tag}.npz"), "--iters1", a.iters1, "--iters", a.iters]
    t0 = time.time()
    run2.main()
    total = time.time() - t0
    stat = dict(case=a.case, mode=a.mode, tag=tag, seconds=round(total, 1), reading=a.reading, h=a.h, p=a.p, gamma=a.gamma,
                cut_calls={str(k): (v.calls, round(v.seconds, 1)) for k, v in cache.items()})
    (out / f"{tag}_stat.json").write_text(json.dumps(stat, default=float), encoding="utf-8")
    print(json.dumps(stat, default=float))


if __name__ == "__main__":
    main()

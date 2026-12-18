"""表面を動かす形状最適化(生物成長法 CAO の等値面版)。

形は細かい格子(既定 0.5mm)の符号付き距離 phi(内側が負)で持ち、表面の各点を「そこの表面応力 - 目標応力」に
比例して法線方向へ動かす(応力が高い所は太らせ、低い所は削る)。応力は採点と同じボクセル FEM(evaluate.py)。
穴や枝は作れないので、出発形は今の方式の結果(ref/baseline/<case>.npz)。

制約(毎反復 phi に掛ける):
- 最小幅: 出発形の骨格(skeletonize)を最小幅の半分だけ太らせた形を必ず含む。骨格が残るのでつながりも変わらない。
- 設計空間: 探索格子のマスクのセルの和の中。加えて物理的に材料を置けない所(ボルト穴の中、固定壁の向こう)を除く。
- 保持: 保持ボディを 0.3mm 縮めた形を必ず含む(finalize の和で同一平面の面ができないように)。

使い方: .venv/Scripts/python.exe topopt_checks/surface_cao/cao.py <case|all> [--iters N] [--step MM]
出力: submissions/<case>.npz と submissions/<case>.log.json(反復ごとの体積・安全率)
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import time
from pathlib import Path

import numpy as np
from scipy import ndimage
from scipy.spatial import cKDTree
from skimage import measure, morphology

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]  # relight clone の直下
LAB = ROOT.parents[1]
for p in (ROOT, ROOT / "topopt_checks" / "sdf_remodel", HERE):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from bench_common import load_problem  # noqa: E402
from duocad.topopt import finalize, voxelize  # noqa: E402

import evaluate  # noqa: E402

# ref/score.py の CASES と同じ
CASES = {
    "dilution120": ("topopt_idle_dilution_small.json", dict(element_size_mm=2.0, min_width_mm=4.0, load_scale=0.4)),
    "dilution300": ("topopt_idle_dilution_small.json", dict(element_size_mm=2.0, min_width_mm=4.0, load_scale=1.0)),
    "path600": ("topopt_idle_path_small.json", dict(element_size_mm=2.0, min_width_mm=6.0, load_scale=0.2)),
    "path3000": ("topopt_idle_path_small.json", dict(element_size_mm=2.0, min_width_mm=6.0, load_scale=1.0)),
}
BASELINE = LAB / "ref" / "baseline_keepout"  # 今の方式を置けない所つき(tier A)で回した形。出発形
TARGET_SF = 2.0
SPACE_MARGIN_MM = 0.5
SPREAD_MM = 2.5
# sigma_ref の直し方(安全率の比の GAIN 乗、1反復で MAX_RATE まで)。0.7 / 0.15 では形が追いつく前に下がりすぎ、
# dilution120 で体積が 10.5k→12.1k へ戻った
GAIN = 0.3
MAX_RATE = 0.07


def physical_exclusion(model: str, X, Y, Z, wall_gap: float = 0.0):
    """材料を置けない所(設計空間には入っているが物理的に無理な所)。題材ごとに手で決めた。
    dilution: 固定面はボルト穴(中心 (12,12)、半径 4)。ボルトが通るので z 方向に貫いて空ける。
    path: 固定面は x=0 と x=60 の壁への取り付け面。壁の向こう(x<0, x>60)に置かない。wall_gap > 0 なら部材を壁から
    その分離す(保持は phi_keep で残る)。path3000 は壁の面上で固定面の角に集中し(60,-0.3,9)、そこは太らせられないので
    安全率 0.85 から上がらなかった。"""
    if "dilution" in model:
        r = np.hypot(X - 12.0, Y - 12.0)  # tier A(ref/keepout.py): ボルト穴 r<4(全 z)と、座面 r<8(台の上下 z>12, z<0)
        return (r < 4.0) | ((r < 8.0) & ((Z > 12.0) | (Z < 0.0)))
    if "path" in model:
        return (X < wall_gap) | (X > 60.0 - wall_gap)
    return np.zeros(X.shape, bool)


def sdf_from_binary(inside: np.ndarray, h: float) -> np.ndarray:
    d_out = ndimage.distance_transform_edt(~inside)
    d_in = ndimage.distance_transform_edt(inside)
    return np.where(inside, -(d_in - 0.5), d_out - 0.5) * h


class Shape:
    def __init__(self, prob, model: str, h: float, wall_gap: float = 0.0):
        space = prob.prepared.space
        g = space.grid
        idx = np.argwhere(space.mask)
        lo = np.asarray(g.origin) + idx.min(0) * g.spacing - 2.0
        hi = np.asarray(g.origin) + (idx.max(0) + 1) * g.spacing + 2.0
        n = np.ceil((hi - lo) / h).astype(int)
        self.h = h
        self.grid = voxelize.Grid(origin=tuple(lo), spacing=h, shape=tuple(int(x) for x in n))
        ax = [lo[a] + (np.arange(n[a]) + 0.5) * h for a in range(3)]
        X, Y, Z = np.meshgrid(*ax, indexing="ij")
        self.origin_c = lo + 0.5 * h  # 節点(セル中心)0 の座標
        # 設計空間: 探索格子のセルの和(箱として)
        cell = np.floor((np.stack([X, Y, Z], -1) - np.asarray(g.origin)) / g.spacing).astype(int)
        ok = np.all((cell >= 0) & (cell < np.asarray(g.shape)), -1)
        cell = np.clip(cell, 0, np.asarray(g.shape) - 1)
        allowed = ok & space.mask[cell[..., 0], cell[..., 1], cell[..., 2]]
        excluded = physical_exclusion(model, X, Y, Z, wall_gap)
        # 採点はマスクを1要素膨らませた外を失格にする(平滑化の膨らみの許容)。その許容は使わず、セルの和から
        # SPACE_MARGIN_MM だけの膨らみに留める(基準形もマスクから最大 0.46mm 出ている)
        self.phi_space = np.maximum(sdf_from_binary(allowed, h) - SPACE_MARGIN_MM, -sdf_from_binary(excluded, h))
        keep = np.zeros(allowed.shape, bool)
        for shape in prob.keep_shapes:
            kv, kf, _ = finalize.tessellate_body(shape)
            soup = voxelize.TriangleSoup(positions=np.asarray(kv, float), triangles=np.asarray(kf, np.int64),
                                         face_index=np.zeros(len(kf), np.int64))
            keep |= voxelize.occupancy(soup, self.grid, allow_empty=True)[0]
        self.keep = keep
        self.phi_keep = sdf_from_binary(keep, h) + 0.3
        self.keep_near = self.phi_keep < 1.0
        self.points = np.stack([X, Y, Z], -1)

    def occupancy(self, v, f) -> np.ndarray:
        soup = voxelize.TriangleSoup(positions=np.asarray(v, float), triangles=np.asarray(f, np.int64),
                                     face_index=np.zeros(len(f), np.int64))
        return voxelize.occupancy(soup, self.grid, allow_empty=True)[0]

    def mesh(self, phi):
        # 節点の値がちょうど 0 だと頂点が重なり退化三角形・非多様体頂点になる(skimage の marching_cubes)
        p = np.pad(np.where(np.abs(phi) < 1e-3 * self.h, np.where(phi < 0, -1e-3, 1e-3) * self.h, phi), 1,
                   constant_values=self.h * 5)
        verts, faces, _n, _v = measure.marching_cubes(p, 0.0, spacing=(self.h,) * 3)
        verts = verts + self.origin_c - self.h
        faces = faces.astype(np.int64)
        a, b, c = verts[faces[:, 0]], verts[faces[:, 1]], verts[faces[:, 2]]
        if np.einsum("ij,ij->i", a, np.cross(b, c)).sum() < 0:
            faces = faces[:, ::-1].copy()
        return verts, faces

    def reinit(self, phi, band=3.0):
        """phi の 0 等値面までの距離で phi を作り直す(符号は保つ)。等値面は三角形を細かく標本化して近似。"""
        v, f = self.mesh(phi)
        w = []
        k = 4
        for i in range(k + 1):
            for j in range(k + 1 - i):
                w.append((i / k, j / k, 1 - (i + j) / k))
        w = np.asarray(w)
        samples = np.einsum("sk,fkd->fsd", w, v[f]).reshape(-1, 3)
        tree = cKDTree(samples)
        sel = np.abs(phi) < band
        d, _ = tree.query(self.points[sel], distance_upper_bound=band + 1.0)
        d = np.minimum(d, band + 1.0)
        out = np.where(phi < 0, -1.0, 1.0) * np.maximum(np.abs(phi), band)
        out[sel] = np.sign(phi[sel]) * d
        return out


def thin_region(phi, shape: Shape, r: float):
    """太さ 2r 未満の板・棒の内側。深さ r 以上の芯(phi <= -r)から 2r より遠い内側の点とする。
    芯から r で切る(球の被覆)と凸の角・稜まで薄いと判定され、そこを太らせ続けて体積が 14.9k→19.6k へ増えた
    (dilution120)。2r なら 90° の稜・立方体の角は芯に届き、厚さ 2r 未満の板・棒だけが残る。
    保持の近く(1mm)は除く(保持は phi_keep で動かない)。"""
    h = shape.h
    inside = phi < 0
    core = phi <= -r
    if not core.any():
        return inside & ~shape.keep_near
    far = ndimage.distance_transform_edt(~core) * h > 2.0 * r
    return inside & far & ~shape.keep_near


def constrain(phi, shape: Shape, phi_skel):
    phi = np.minimum(phi, phi_skel)
    phi = np.maximum(phi, shape.phi_space)
    phi = np.minimum(phi, shape.phi_keep)
    inside = phi < 0
    filled = ndimage.binary_fill_holes(inside)
    phi = np.where(filled & ~inside, -0.5 * shape.h, phi)
    # 主成分(保持につながる塊)以外を消す
    lab, n = ndimage.label(phi < 0)
    if n > 1:
        sizes = ndimage.sum(np.ones_like(lab), lab, index=np.arange(1, n + 1))
        main = 1 + int(np.argmax(sizes))
        phi = np.where((lab > 0) & (lab != main), 0.5 * shape.h, phi)
    return phi


def run(case: str, iters: int, step: float, h: float, sf_goal: float, out_dir: Path, start=None, log=print, tilt=None, wall_gap=0.0):
    model, kw = CASES[case]
    prob = load_problem(model, target_safety_factor=TARGET_SF, **kw)
    cond = prob.prepared.conditions
    r_min = 0.5 * float(prob.resolved.min_width.requested_mm)
    shape = Shape(prob, model, h, wall_gap)
    src = np.load(start or BASELINE / f"A_{case}.npz")
    inside0 = shape.occupancy(src["vertices"], src["faces"]) & (shape.phi_space < 0)
    phi = ndimage.gaussian_filter(sdf_from_binary(inside0, h), 1.0)
    skel = morphology.skeletonize(inside0) > 0
    phi_skel = ndimage.distance_transform_edt(~skel) * h - r_min
    phi = constrain(phi, shape, phi_skel)
    phi = shape.reinit(phi)
    sigma_ref = float(cond.allowable_mpa) / sf_goal * 0.8
    history, best = [], None
    t0 = time.perf_counter()
    for it in range(iters):
        v, f = shape.mesh(phi)
        fv, ff = finalize.finalize(v, f, prob.keep_shapes, prob.exclude_shapes)
        fv, ff = np.asarray(fv, float), np.asarray(ff, np.int64)
        checks = finalize.final_mesh_checks(fv, ff)
        vol = float(checks["volume_mm3"])
        if tilt:
            # 荷重を tilt 度傾けた4方向も解き、面ごとの最大で成長させる。安全率は名目と傾けた最悪の小さい方で寄せる
            import evaluate_extra
            ev = evaluate_extra.solve(fv, ff, prob, tilt_deg=tilt)
            ev["vm"] = ev["vm_envelope"]
            sf = min(ev["sf"], ev["sf_tilt_worst"])
        else:
            ev = evaluate.solve_mesh(fv, ff, prob)
            sf = ev.get("sf")
        rec = dict(it=it, volume=vol, sf=sf, sf_nominal=ev.get("sf"), sf_tilt=ev.get("sf_tilt_worst"), sigma_ref=sigma_ref, factor=ev["factor"], peak_pos=ev.get("peak_pos"),
                   mesh_failed=list(checks["failed"]), cavities=int(checks["cavities"]),
                   seconds=round(time.perf_counter() - t0, 1))
        history.append(rec)
        log(json.dumps(rec))
        ok = sf is not None and sf >= sf_goal * 0.985 and not checks["failed"] and not checks["cavities"]
        if ok and (best is None or vol < best[0]):
            best = (vol, sf, v, f, it)
            np.savez(out_dir / f"{case}.npz", vertices=v, faces=f)
        if sf is None:
            break
        # 成長則: 表面の応力を半径 1mm で均し(採点の上位 4mm² ≒ 半径 1.13mm の円)、面ごとの速さを出す。
        # 太らせる速さだけ半径 SPREAD_MM へ広げて足す: 集中が設計空間の縁(ボルト穴の壁など)にあるとその面は動けず、
        # 周りが太らないと下がらない
        pos, vm = ev["positions"], ev["vm"]
        tree = cKDTree(pos)
        smooth = np.array([vm[n].mean() for n in tree.query_ball_point(pos, r=1.0)])
        v_face = step * np.tanh((smooth - sigma_ref) / (0.3 * sigma_ref))
        grow = np.maximum(v_face, 0.0)
        spread = np.array([grow[n].mean() for n in tree.query_ball_point(pos, r=SPREAD_MM)])
        v_face = np.clip(v_face + spread, -step, step)
        band = np.abs(phi) < 2.5
        d, j = tree.query(shape.points[band])
        vel = np.where(d < 2.0, v_face[j], 0.0)
        # 最小幅: 太さが「要求 - 0.5mm」に届かない所は太らせ、「要求 + 0.3mm」に届かない所は削らない。
        # 要求ちょうどで太らせると dilution120 で体積が 11.4k→12.1k へ増え続けた(採点も 要求 - 標本間隔 未満だけを数える)
        thin = ndimage.binary_dilation(thin_region(phi, shape, r_min - 0.25), iterations=2)
        near = ndimage.binary_dilation(thin_region(phi, shape, r_min + 0.15), iterations=2)
        vel = np.where(near[band], np.maximum(vel, 0.0), vel)
        vel = np.where(thin[band], step, vel)
        phi[band] -= vel
        phi = ndimage.gaussian_filter(phi, 0.5)
        phi = constrain(phi, shape, phi_skel)
        if it % 3 == 2:
            phi = shape.reinit(phi)
        sigma_ref *= float(np.clip((sf / sf_goal) ** GAIN, 1 - MAX_RATE, 1 + MAX_RATE))
    prob.cleanup()
    (out_dir / f"{case}.log.json").write_text(json.dumps(dict(case=case, iters=iters, step=step, h=h, sf_goal=sf_goal,
                                                              best_it=None if best is None else best[4],
                                                              history=history), indent=1), encoding="utf-8")
    return best


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("case")
    ap.add_argument("--iters", type=int, default=40)
    ap.add_argument("--step", type=float, default=0.3)
    ap.add_argument("--h", type=float, default=0.5)
    ap.add_argument("--sf-goal", type=float, default=2.05)
    ap.add_argument("--out", default=str(ROOT / "submissions"))
    ap.add_argument("--start")
    ap.add_argument("--tilt", type=float)
    ap.add_argument("--wall-gap", type=float, default=0.0)
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    cases = list(CASES) if a.case == "all" else [a.case]
    for c in cases:
        best = run(c, a.iters, a.step, a.h, a.sf_goal, out, start=a.start, log=lambda s: print(s, flush=True),
                   tilt=a.tilt, wall_gap=a.wall_gap)
        print(c, "best", None if best is None else dict(volume=best[0], sf=best[1], it=best[4]), flush=True)


if __name__ == "__main__":
    main()

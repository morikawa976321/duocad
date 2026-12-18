"""完成メッシュの「要求より細い」中軸点を塊にし、独立な測り方で測って、塊ごとに分類する(問い1)。

使い方: python r3/analyze_width.py <case> <形.npz> <label> [--png-dir DIR] [--npt N]
出力: r3/out/width/<label>.json(塊ごとの表)と、DIR/<label>_cNN.png(塊の代表点の断面)。

分類の基準(測る前に決めた。REPORT の「基準」節):
  保持体   塊の中軸点の 50% 以上が保持ソリッドの内側か、その面から 0.5 mm 以内にある
  本当に細い  それ以外で、独立に測った「向かい合う面の間の弦」(aligned chord)の最小が 要求 - h を割る
  拾いすぎ  それ以外(向かい合う面の間隔は要求 - h 以上)
h は final_width.measure の許容(標本間隔)。弦は塊のなかの最も細い数点と、等間隔に選んだ点で測る(最大 --npt 点)。
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import shiftlib  # noqa: E402

score = shiftlib.import_ref()
import score2  # noqa: E402,F401  (hanger90 を CASES に足す)
import widthlib as W  # noqa: E402
from duocad.topopt import finalize  # noqa: E402

LINK_FACTOR = 2.2      # 塊にまとめる距離 = 標本間隔 h × この値
WINDOW_FACTOR = 1.6    # 射線の長さ = 要求 × この値
FINE_DIV = 20          # 細かい窓の格子間隔 = 要求 / この値
PHI_DEG = 30.0         # 弦の両端の面の法線が弦の向きと揃う角度
KEEP_NEAR_MM = 0.5


def points_inside(P, tris):
    """点が三角形群(閉じた外向きの殻)の内側か。+x 方向にわずかに傾けた射線の交差数の偶奇。"""
    P = np.asarray(P, float).reshape(-1, 3)
    if len(tris) == 0:
        return np.zeros(len(P), bool)
    d = np.array([1.0, 0.0123, 0.00713])
    d /= np.linalg.norm(d)
    A, B, C = tris[:, 0], tris[:, 1], tris[:, 2]
    e1, e2 = B - A, C - A
    pv = np.cross(d, e2)
    det = (e1 * pv).sum(-1)
    ok = np.abs(det) > 1e-12
    out = np.zeros(len(P), bool)
    for i, p in enumerate(P):
        t = p - A
        u = np.where(ok, (t * pv).sum(-1) / np.where(ok, det, 1), -1)
        q = np.cross(t, e1)
        v = np.where(ok, (q * d).sum(-1) / np.where(ok, det, 1), -1)
        s = np.where(ok, (q * e2).sum(-1) / np.where(ok, det, 1), -1)
        hit = ok & (u >= 0) & (v >= 0) & (u + v <= 1) & (s > 0)
        out[i] = bool(hit.sum() % 2)
    return out


class Context:
    """題材の保持・除外・荷重面・拘束面の三角形。"""

    def __init__(self, case: str):
        prob = score.load_case(case)
        try:
            grid = prob.prepared.space.grid
            self.spacing = float(grid.spacing)
            self.required = float(prob.resolved.min_width.requested_mm)
            self.keep = [self._tess(s) for s in prob.keep_shapes]
            self.excl = [self._tess(s) for s in prob.exclude_shapes]
            cond = prob.prepared.conditions
            soup = prob.prepared.space.soup
            tri = soup.positions[soup.triangles]
            fi = np.asarray(soup.face_index)
            self.fixed = tri[np.isin(fi, np.atleast_1d(cond.fixed_faces))]
            self.load = tri[np.isin(fi, np.atleast_1d(cond.load_faces))]
        finally:
            prob.cleanup()
        self.keep_tris = np.concatenate(self.keep) if self.keep else np.zeros((0, 3, 3))
        self.excl_tris = np.concatenate(self.excl) if self.excl else np.zeros((0, 3, 3))
        self.zones = []
        if not case.startswith("hanger"):
            import keepout
            self.zones = keepout.zones(case, "A")

    @staticmethod
    def _tess(shape):
        v, f, _ = finalize.tessellate_body(shape)
        return v[f]

    def excl_dist(self, P):
        P = np.asarray(P, float).reshape(-1, 3)
        d = np.full(len(P), np.inf)
        for z in self.zones:
            if z[0] == "box":
                d = np.minimum(d, np.abs(W.box_sdf(P, (z[1], z[3], z[5]), (z[2], z[4], z[6]))))
            else:
                d = np.minimum(d, np.abs(W.cyl_sdf(P, *z[1:])))
        if len(self.excl_tris):
            d = np.minimum(d, W.point_tri_dist(P, self.excl_tris))
        return d

    def keep_inside(self, P):
        out = np.zeros(len(P), bool)
        for tris in self.keep:
            out |= points_inside(P, tris)
        return out

    def keep_dist(self, P):
        return W.point_tri_dist(P, self.keep_tris)


def surface_mix(ctx: Context, v, f, c, radius=2.0):
    """c から radius 以内の三角形の面積を、保持面・除外の切り口・荷重面・拘束面・自由面に分ける割合。"""
    tri = v[f]
    cen = tri.mean(axis=1)
    near = np.nonzero(np.linalg.norm(cen - c, axis=1) < radius)[0]
    if len(near) == 0:
        return {}
    t = tri[near]
    area = 0.5 * np.linalg.norm(np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0]), axis=1)
    cen = cen[near]
    lab = np.full(len(near), "free", dtype=object)
    for name, d in (("keep", ctx.keep_dist(cen) if len(ctx.keep_tris) else None),
                    ("excl", ctx.excl_dist(cen) if (len(ctx.excl_tris) or ctx.zones) else None),
                    ("load", W.point_tri_dist(cen, ctx.load) if len(ctx.load) else None),
                    ("fixed", W.point_tri_dist(cen, ctx.fixed) if len(ctx.fixed) else None)):
        if d is not None:
            lab[(d < 0.3) & (lab == "free")] = name
    tot = area.sum()
    return {k: round(float(area[lab == k].sum() / tot), 3) for k in ("free", "keep", "excl", "load", "fixed") if (lab == k).any()}


P1_AREA_FACTOR = 0.25  # 壁の薄い面積が (要求/2)² = 要求² × 0.25 以上の塊だけ数える(要求 4 mm で 4 mm²、標本 0.5 mm の 2×2 個)
P1_LINK_FACTOR = 1.0 / 3.0


def wall_scan(v, f, req, tol, medial_pts, hf):
    """表面から内側へ撃つ射線の厚さ(P1)で、要求 - tol より薄い面を塊にし、中軸の判定と突き合わせる。"""
    from scipy.spatial import cKDTree
    win = W.Window(v, f, v.min(0) - 1, v.max(0) + 1, hf, need_D=False)
    r = W.wall_thickness(win, v, f, 1.6 * req, spacing=req / 8)
    thin = (r["L"] < req - tol) & r["aligned"]
    pts, area, L = r["point"][thin], r["area"][thin], r["L"][thin]
    summary = dict(thin_samples=int(thin.sum()), thin_area_mm2=round(float(area.sum()), 1), clusters=[])
    tree = cKDTree(pts) if len(pts) else None
    if len(pts):
        lab = W.cluster(pts, req * P1_LINK_FACTOR)
        mtree = cKDTree(medial_pts) if len(medial_pts) else None
        for k in range(lab.max() + 1):
            sel = lab == k
            a = float(area[sel].sum())
            if a < P1_AREA_FACTOR * req * req:
                continue
            c = pts[sel][int(np.argmin(L[sel]))]
            dm = float(mtree.query(pts[sel])[0].min()) if mtree is not None else None
            summary["clusters"].append(dict(area_mm2=round(a, 1), min_L=round(float(L[sel].min()), 2),
                                            median_L=round(float(np.median(L[sel])), 2), at=c.round(1).tolist(),
                                            nearest_medial_mm=None if dm is None else round(dm, 2),
                                            medial_hit=bool(dm is not None and dm <= 2.0)))
        summary["clusters"].sort(key=lambda c: c["min_L"])
    summary["n_clusters"] = len(summary["clusters"])
    return dict(summary=summary, tree=tree)


def analyze(case: str, npz: str, label: str, png_dir: Path | None, npt: int = 24):
    ctx = Context(case)
    d = np.load(npz)
    v, f = np.asarray(d["vertices"], float), np.asarray(d["faces"], np.int64)
    req = ctx.required
    inside, grid = W.sample_inside(v, f, ctx.spacing)
    m = W.medial_points(inside, grid)
    h = m["h"]
    w = m["width"]
    tol = h
    thin = w < req - tol
    P, ww = m["center"][thin], w[thin]
    out = dict(label=label, case=case, required_mm=req, sampling_mm=h, tolerance_mm=tol, medial_points=int(len(w)),
               thin_points=int(thin.sum()), min_width_mm=float(w.min()) if len(w) else None, clusters=[])
    if not len(P):
        out["p1"] = wall_scan(v, f, req, tol, np.zeros((0, 3)), req / FINE_DIV)["summary"]
        return out
    lab = W.cluster(P, LINK_FACTOR * h)
    hf = req / FINE_DIV
    p1 = wall_scan(v, f, req, tol, P, hf)
    out["p1"] = p1["summary"]
    R = 1.3 * req
    fd = W.fib_dirs(200)
    dirs = np.concatenate([fd, -fd])
    # 塊を細い順に並べる
    ids = sorted(range(lab.max() + 1), key=lambda k: ww[lab == k].min())
    t0 = time.time()
    for rank, k in enumerate(ids):
        S, wk = P[lab == k], ww[lab == k]
        V, ext = W.pca_axes(S)
        order = np.argsort(wk)
        pos = np.unique(np.concatenate([np.arange(min(6, len(order))), np.arange(0, len(order), max(1, len(order) // max(1, npt - 6)))]))
        sel = order[pos][:npt]            # 細い順の上位 6 点と、細い順に等間隔に選んだ点(最大 npt 点)
        meas = []
        keep_d = ctx.keep_dist(S) if len(ctx.keep_tris) else np.full(len(S), np.inf)
        keep_in = ctx.keep_inside(S) if len(ctx.keep) else np.zeros(len(S), bool)
        near_keep = keep_in | (keep_d <= KEEP_NEAR_MM)
        best = None
        for i in sel:
            c = S[i]
            win = W.Window(v, f, c - WINDOW_FACTOR * req - 1, c + WINDOW_FACTOR * req + 1, hf)
            La, da, free = W.aligned_chord(win, c, dirs, WINDOW_FACTOR * req, PHI_DEG)
            ball = W.ball_thickness(win, c, req)
            meas.append((float(wk[i]), La, free, ball))
            if best is None or La < best[0]:
                best = (La, i, win, da)
        M = np.array(meas)
        La_min = float(np.min(M[:, 1]))
        keep_frac = float(near_keep.mean())
        if keep_frac >= 0.5:
            klass = "keep"
        elif La_min < req - tol:
            klass = "thin"
        else:
            klass = "overpick"
        i0 = int(order[0])
        c0 = S[i0]
        sharp, nsharp = W.mesh_dihedral_near(v, f, c0, 2.0)
        rec = dict(id=rank, klass=klass, n_points=int(len(S)), min_width_mm=float(wk.min()), median_width_mm=float(np.median(wk)),
                   centroid=S.mean(0).round(2).tolist(), thinnest_point=c0.round(2).tolist(),
                   extent_pca=ext.round(2).tolist(), keep_frac=round(keep_frac, 2),
                   aligned_chord_min=La_min, aligned_chord_median=float(np.median(M[:, 1])),
                   free_chord_min=float(M[:, 2].min()), ball_min=float(M[:, 3].min()), ball_median=float(np.median(M[:, 3])),
                   n_measured=int(len(sel)), surfaces=surface_mix(ctx, v, f, c0),
                   max_dihedral_deg=round(sharp, 1), n_sharp_edges=nsharp,
                   excl_dist_mm=round(float(ctx.excl_dist(c0[None])[0]), 2) if (len(ctx.excl_tris) or ctx.zones) else None,
                   load_dist_mm=round(float(W.point_tri_dist(c0[None], ctx.load)[0]), 2) if len(ctx.load) else None,
                   fixed_dist_mm=round(float(W.point_tri_dist(c0[None], ctx.fixed)[0]), 2) if len(ctx.fixed) else None)
        dd = p1["tree"].query(S)[0] if p1["tree"] is not None else np.full(len(S), np.inf)
        rec["p1_nearest_mm"] = round(float(dd.min()), 2)
        rec["p1_confirmed"] = bool(dd.min() <= 1.5)
        out["clusters"].append(rec)
        if png_dir is not None and best is not None:
            La, i, win, da = best
            c = S[i]
            nn = da if da is not None else V[:, 2]
            a0 = np.array([1.0, 0, 0]) if abs(nn[0]) < 0.8 else np.array([0, 1.0, 0])
            e1 = np.cross(nn, a0)
            e1 /= np.linalg.norm(e1)
            e2 = np.cross(nn, e1)
            secs = [W.section(win, c, e2, R), W.section(win, c, e1, R), W.section(win, c, nn, R)]
            png_dir.mkdir(parents=True, exist_ok=True)
            W.render_cluster(png_dir / f"{label}_c{rank:02d}.png", win, c, S, V, secs,
                             f"{label} c{rank:02d} [{klass}] n={len(S)} medial={wk[i]:.2f} aligned={La:.2f} req={req}", R, req)
        print(f"  c{rank:02d} {klass:8s} n={len(S):4d} medial min {wk.min():.2f}  aligned {La_min:.2f}  ball {M[:, 3].min():.2f}  "
              f"keep {keep_frac:.2f}  at {c0.round(1).tolist()}  t={time.time() - t0:.0f}s", flush=True)
    return out


def finalize_submission(case: str, npz: str, dst: Path) -> str:
    """score.score と同じ finalize(保持を足し、除外を引く)を掛けた形を dst に保存する。"""
    if dst.exists():
        return str(dst)
    prob = score.load_case(case)
    try:
        d = np.load(npz)
        v, f = finalize.finalize(np.asarray(d["vertices"], float), np.asarray(d["faces"], np.int64),
                                 prob.keep_shapes, prob.exclude_shapes)
    finally:
        prob.cleanup()
    dst.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(dst, vertices=np.asarray(v, float), faces=np.asarray(f, np.int64))
    return str(dst)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("case")
    ap.add_argument("npz")
    ap.add_argument("label")
    ap.add_argument("--png-dir")
    ap.add_argument("--npt", type=int, default=24)
    ap.add_argument("--finalize", action="store_true", help="提出物(保持を足す前)を採点と同じ finalize にかけてから測る")
    a = ap.parse_args()
    (HERE / "out" / "width").mkdir(parents=True, exist_ok=True)
    npz = a.npz
    if a.finalize:
        npz = finalize_submission(a.case, a.npz, HERE / "out" / "width" / f"{a.label}_final.npz")
    res = analyze(a.case, npz, a.label, Path(a.png_dir) if a.png_dir else None, a.npt)
    res["peak_mb"] = round(shiftlib.peak_mb())
    (HERE / "out" / "width" / f"{a.label}.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print("done", a.label, "clusters", len(res["clusters"]), "peak_mb", res["peak_mb"])


if __name__ == "__main__":
    main()

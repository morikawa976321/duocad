"""形の修理。置けない所で切った形の、最小幅不足と 0.5 mm 格子の安全率不足を直し、体積が最小になる一様オフセットを探す。

    <python> r3/repair.py <case> <in.npz> <out.npz> [--mode thicken|open|none] [--shrink]

1. 採点と同じ finalize → 0.667 mm 格子の占有 mat(保持込み)
2. 幅不足(採点の final_width と同じ中軸の太さ)の直し
     thicken: 幅不足の中軸点のまわりを半径 mw/2+0.3 mm 太らせる(最大 5 回)
     open   : 半径 mw/2 の球が入らない材料を消す(levelset の開き)。保持につながらなくなったら失敗
3. 符号付き距離を平滑化した場 field について、mat(phi) = field < phi の phi(mm)を探索し、
   0.667 mm と 0.5 mm の両方の安全率が 2.0 以上になる最小の体積を取る(--shrink なら安全率に余裕のある形は削る)
採点は r3/rescore1.py の NOCLIP- で行う。
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np
from scipy import ndimage

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "lib"))
import core  # noqa: E402
import widthpts  # noqa: E402
from duocad.topopt import finalize, voxelize  # noqa: E402

TARGET = 2.005


def log(*a):
    print(*a, flush=True)


def finalized(c, v, f):
    v, f = finalize.finalize(np.asarray(v, float), np.asarray(f, np.int64), c.prob.keep_shapes, c.prob.exclude_shapes)
    return np.asarray(v, float), np.asarray(f, np.int64)


def occupancy(c, v, f):
    soup = voxelize.TriangleSoup(positions=v, triangles=f, face_index=np.zeros(len(f), dtype=np.int64))
    return voxelize.occupancy(soup, c.fine, allow_empty=True)[0]


def signed_field(mat):
    d_in = ndimage.distance_transform_edt(mat)
    d_out = ndimage.distance_transform_edt(~mat)
    sdf = d_out - d_in  # セル単位。内側が負
    sdf = np.where(mat, -np.maximum(-sdf, 0.5), np.maximum(sdf, 0.5))
    return ndimage.gaussian_filter(sdf, 0.8)


def cleanup(c, mat):
    mat = (mat | c.keep) & c.domain
    mat = ndimage.binary_fill_holes(mat) & c.domain
    lab, _ = ndimage.label(mat)
    ids = np.unique(lab[c.keep])
    ids = ids[ids > 0]
    return np.isin(lab, ids) | c.keep, len(ids) == 1


def thin_seeds(c, mat, req):
    """採点と同じ測り方の幅不足点(mm 座標)を、細格子のセル添字で返す。"""
    v, f = core.mesh_from_field(c, signed_field(mat), mat)
    v, f = finalized(c, v, f)
    w, cc, _h = widthpts.thin_points(v, f, 2.0, req)
    return w, cc


def thicken(c, mat, req, rounds=6, extra=0.0, quiet=False):
    """幅不足点のまわりを球で太らせる。点の数が減らない(点が材料の内側にあり、幅を決める面が離れている)ときは球を 0.8 mm ずつ大きくする。"""
    h = c.fine.spacing
    grow = 0.0
    prev = None
    for k in range(rounds):
        w, cc = thin_seeds(c, mat, req)
        if not quiet:
            log(f"  thicken round {k}: thin points {len(w)}" + (f" min {w.min():.2f}" if len(w) else "") + f" r+={grow:.1f}")
        if not len(w):
            break
        if prev is not None and len(w) > 0.9 * prev:
            grow += 0.8
        prev = len(w)
        r_mm = req / 2 + 0.3 + extra + grow
        idx = np.floor((cc - np.asarray(c.fine.origin)) / h).astype(int)
        idx = np.clip(idx, 0, np.array(mat.shape) - 1)
        seed = np.zeros_like(mat)
        seed[tuple(idx.T)] = True
        seed &= ~c.keep
        if not seed.any():
            seed = np.zeros_like(mat)
            seed[tuple(idx.T)] = True
        ball = ndimage.distance_transform_edt(~seed) * h <= r_mm
        mat = mat | (ball & c.domain)
        mat, ok = cleanup(c, mat)
    return mat


def open_width(c, mat, req):
    h = c.fine.spacing
    r_cells = 0.5 * req / h
    d_in = ndimage.distance_transform_edt(mat)
    core_ = d_in >= r_cells + 0.5 - 0.25
    d_core = ndimage.distance_transform_edt(~core_)
    out = mat & (d_core <= r_cells + 0.5 - 0.25 + 1e-6)
    out, ok = cleanup(c, out | c.keep)
    log(f"  open: {mat.sum() * h**3:.0f} -> {out.sum() * h**3:.0f} mm3, connected={ok}")
    return out


class Evaluator:
    """phi(mm)で field を切った形を、幅を直してから解く。結果 r: vol・sf3(0.667 mm)・sf4(0.5 mm)・m(小さい方)・mat・field(メッシュを切る場)。"""

    def __init__(self, name, c3, fix_width=True):
        self.name, self.c3, self.c4, self.fix_width = name, c3, None, fix_width
        self.cache = {}

    def at(self, field, phi):
        key = round(phi, 4)
        if key in self.cache:
            return self.cache[key]
        c3 = self.c3
        mat = (field < phi / c3.fine.spacing) | c3.keep
        mat, ok = cleanup(c3, mat)
        fld = field - phi / c3.fine.spacing
        if ok and self.fix_width:
            mat2 = thicken(c3, mat, c3.min_width, rounds=3, quiet=True)
            if mat2.sum() != mat.sum():
                mat, fld = mat2, signed_field(mat2)
        vol = float(mat.sum() * c3.fine.spacing ** 3)
        if not ok:
            r = dict(phi=phi, vol=vol, sf3=None, sf4=None, m=0.0, mat=mat, field=fld)
            self.cache[key] = r
            return r
        t0 = time.perf_counter()
        s3 = core.strength(c3, mat, want_field=False).get("sf")
        sf4 = None
        if s3 is not None and s3 >= 2.0:
            if self.c4 is None:
                self.c4 = core.load_case(self.name, 4, light=True)
            v, f = core.mesh_from_field(c3, fld, mat)
            v, f = finalized(c3, v, f)
            soup = voxelize.TriangleSoup(positions=v, triangles=f, face_index=np.zeros(len(f), dtype=np.int64))
            mat4 = voxelize.occupancy(soup, self.c4.fine, allow_empty=True)[0]
            sf4 = core.strength(self.c4, mat4, want_field=False).get("sf")
        m = min(x for x in (s3, sf4) if x is not None) if s3 is not None else 0.0
        if s3 is not None and s3 < 2.0:
            m = s3
        r = dict(phi=phi, vol=vol, sf3=s3, sf4=sf4, m=m, mat=mat, field=fld)
        self.cache[key] = r
        log(f"  phi={phi:+.3f} vol={vol:.0f} sf3={s3 and round(s3, 3)} sf4={sf4 and round(sf4, 3)} ({time.perf_counter() - t0:.0f}s)")
        return r


def search(ev, field, shrink, max_evals=9):
    best = None
    k = 0.3  # d ln(SF) / d phi [1/mm] の初期見積もり
    pts = []
    phi = 0.0
    for _ in range(max_evals):
        r = ev.at(field, phi)
        pts.append((phi, max(r["m"], 0.05)))
        if r["m"] >= TARGET and (best is None or r["vol"] < best["vol"]):
            best = r
        if best is not None and (not shrink or TARGET <= r["m"] <= TARGET * 1.03):
            break
        if len(pts) >= 2:
            (p0, m0), (p1, m1) = pts[-2], pts[-1]
            if abs(p1 - p0) > 1e-6 and m1 != m0:
                k = float(np.clip((np.log(m1) - np.log(m0)) / (p1 - p0), 0.05, 2.0))
        step = (np.log(TARGET * 1.01) - np.log(pts[-1][1])) / k
        phi = float(np.clip(pts[-1][0] + np.clip(step, -0.6, 0.6), -1.0, 2.5))
        if any(abs(phi - p) < 0.01 for p, _ in pts):
            phi += 0.03 if r["m"] < TARGET else -0.03
    return best


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("case"); ap.add_argument("inp"); ap.add_argument("out")
    ap.add_argument("--mode", default="thicken")
    ap.add_argument("--shrink", action="store_true")
    a = ap.parse_args()
    t0 = time.perf_counter()
    c3 = core.load_case(a.case, 3)
    d = np.load(a.inp)
    v, f = finalized(c3, d["vertices"], d["faces"])
    mat = occupancy(c3, v, f)
    mat, ok = cleanup(c3, mat)
    h = c3.fine.spacing
    s0 = core.strength(c3, mat, want_field=False).get("sf")
    log(f"start vol={mat.sum() * h**3:.0f} sf3={s0 and round(s0, 4)} connected={ok}")
    req = c3.min_width
    if a.mode == "thicken":
        mat = thicken(c3, mat, req)
    elif a.mode == "open":
        mat = open_width(c3, mat, req)
        mat = thicken(c3, mat, req, rounds=3)
    w, _cc = thin_seeds(c3, mat, req)
    log(f"after width repair: vol={mat.sum() * h**3:.0f} thin points={len(w)}")
    field = signed_field(mat)
    ev = Evaluator(a.case, c3)
    fld = field
    best = None
    for k in range(3):
        best = search(ev, fld, a.shrink)
        if best is None:
            break
        w2, _ = thin_seeds(c3, best["mat"], req)
        log(f"  width check {k}: thin points {len(w2)}")
        if not len(w2):
            break
        # 幅を直す途中の取りこぼし: 多めに太らせて探索をやり直す
        mat2 = thicken(c3, best["mat"], req, rounds=3, extra=0.4 * (k + 1))
        fld = signed_field(mat2)
        c4 = ev.c4
        ev = Evaluator(a.case, c3)
        ev.c4 = c4
        best = None
    info = dict(case=a.case, inp=a.inp, mode=a.mode, shrink=a.shrink, thin_after_repair=int(len(w)))
    if best is None:
        info["result"] = "no_feasible_found"
        log("no feasible phi found")
    else:
        v, f = core.mesh_from_field(c3, best["field"], best["mat"])
        np.savez_compressed(a.out, vertices=v, faces=f)
        info.update(result="ok", phi_mm=best["phi"], vol=best["vol"], sf3=best["sf3"], sf4=best["sf4"])
        log(f"best phi={best['phi']:+.3f} vol={best['vol']:.0f} sf3={best['sf3']:.3f} sf4={best['sf4']:.3f}")
    info["seconds"] = round(time.perf_counter() - t0, 1)
    Path(a.out).with_suffix(".json").write_text(json.dumps(info, indent=1, default=float), encoding="utf-8")
    c3.prob.cleanup()


if __name__ == "__main__":
    main()

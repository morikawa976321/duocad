"""骨組み(グランドストラクチャ LP)を初期形にして、境界をレベルセット(随伴感度)で仕上げる。

    .venv/Scripts/python.exe gs2/run.py <case> [--out submissions2/<case>.npz]

1. LP(gs/lp.py)を、置けない所を避けた候補棒で解き、棒を丸棒にして初期の材料にする。
2. 場 psi(セル中心、負が材料)を、粗い細格子(探索格子の 1/2)で毎回
   材料 = psi<0 ∧ 置ける所 ∪ 保持 → 最小幅の開き → 細い中軸を太らせる → 空洞埋め → 保持につながる成分、
   採点と同じ FEM と随伴(露出面 von Mises の p ノルム)で g = −dJ/dρ を出し、g が分位点 q より大きい所を太らせ、
   小さい所を削る。q は上位 4 mm² の応力が目標に寄るよう動かす(体積の未定乗数の役)。
3. 採点と同じ細格子(1/3)へ移し、場の一様オフセットを二分探索して、メッシュにしてから採点と同じ手順で
   0.67 mm と 0.5 mm の両方の安全率・最小幅が通る中で最も軽いものを出す。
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

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(1, str(HERE.parent / "gs"))
import core  # noqa: E402

OUT = HERE.parent / "gs2" / "out"
GOAL_MPA = 20.0


# ---------------------------------------------------------------- 骨組み → 初期の材料
def skeleton_members(case: core.Case, step: int, max_steps: int, log):
    from lp import GroundStructure, simplify_members
    GroundStructure.align_keep = True
    gs = GroundStructure(case, step, max_steps, forbid_c=case.forbid_c)
    log(f"LP nodes {len(gs.xyz)} candidates {len(gs.A)}")
    if len(gs.A) > 100_000:
        gs.method = "highs-ipm"  # 候補 28 万本(hanger90)は単体法の列生成が 10 分を超えた
    bars, a, _q, fun = gs.optimize([gs.force], [case.allowable / core.TARGET_SF], log=log)
    a_min = math.pi * (case.min_width / 2) ** 2
    live = a > 1e-3 * a_min
    members = simplify_members(gs.members(bars[live], a[live]), frac=0.05)
    log(f"LP vol {fun:.0f} bars {int(live.sum())} → members {len(members)}")
    return members


def rods_mask(case: core.Case, members, r_scale: float, r_min: float) -> np.ndarray:
    """棒を丸棒(半径 max(r_min, r_scale·√(a/π)))にした細格子の材料。"""
    hf = case.fine.spacing
    o = np.asarray(case.fine.origin, float)
    out = np.zeros(case.fine.shape, bool)
    for p0, p1, a, _k0, _k1 in members:
        p0, p1 = np.asarray(p0, float), np.asarray(p1, float)
        r = max(r_min, r_scale * math.sqrt(a / math.pi))
        lo = np.clip(np.floor((np.minimum(p0, p1) - r - o) / hf).astype(int), 0, case.fine.shape)
        hi = np.clip(np.ceil((np.maximum(p0, p1) + r - o) / hf).astype(int) + 1, 0, case.fine.shape)
        ax = [o[k] + (np.arange(lo[k], hi[k]) + 0.5) * hf for k in range(3)]
        X, Y, Z = np.meshgrid(*ax, indexing="ij")
        P = np.stack([X, Y, Z], -1)
        d = p1 - p0
        t = np.clip(((P - p0) @ d) / max(d @ d, 1e-12), 0.0, 1.0)
        dist = np.linalg.norm(P - (p0 + t[..., None] * d), axis=-1)
        out[lo[0]:hi[0], lo[1]:hi[1], lo[2]:hi[2]] |= dist <= r
    return out


# ---------------------------------------------------------------- 射影(最小幅・空洞・つながり)
def open_width(mat: np.ndarray, r_cells: float, slack: float) -> np.ndarray:
    """半径 r の球が入る芯を r 膨らませた範囲だけ残す。"""
    d_in = ndimage.distance_transform_edt(mat)
    core_ = d_in >= r_cells + 0.5 - slack
    if not core_.any():
        return np.zeros_like(mat)
    d_core = ndimage.distance_transform_edt(~core_)
    return mat & (d_core <= r_cells + 0.5 - slack + 1e-6)


def thin_medial(mat: np.ndarray, required_cells: float) -> np.ndarray:
    """採点の最小幅(final_width.measure_samples)と同じ中軸の太さを測り、required 未満の中軸点 (k,3)。"""
    feature = ndimage.distance_transform_edt(mat, return_distances=False, return_indices=True)
    cos_limit = np.cos(np.radians(150.0))
    out = []
    for axis in range(3):
        lead = [slice(None)] * 3
        tail = [slice(None)] * 3
        lead[axis], tail[axis] = slice(None, -1), slice(1, None)
        p = np.argwhere(mat[tuple(lead)] & mat[tuple(tail)])
        if not len(p):
            continue
        q = p.copy()
        q[:, axis] += 1
        fp = feature[:, p[:, 0], p[:, 1], p[:, 2]].T.astype(float)
        fq = feature[:, q[:, 0], q[:, 1], q[:, 2]].T.astype(float)
        mid = (p + q) / 2.0
        u, v = fp - mid, fq - mid
        nu, nv = np.linalg.norm(u, axis=1), np.linalg.norm(v, axis=1)
        cos = np.einsum("ij,ij->i", u, v) / np.maximum(nu * nv, 1e-12)
        w = nu + nv - 1.0
        bad = (cos < cos_limit) & (w > 1.0) & (w < required_cells)
        out.append(p[bad])
    return np.concatenate(out) if out else np.zeros((0, 3), int)


def thicken_necks(case: core.Case, mat: np.ndarray, r_cells: float, rounds: int = 3) -> np.ndarray:
    """中軸の太さが要求未満の所を、中軸点の周りに半径 r で足して太らせる(保持の薄い所も。hanger90 の座金と環)。"""
    for _ in range(rounds):
        pts = thin_medial(mat, 2.0 * r_cells)
        if not len(pts):
            break
        seed = np.zeros_like(mat)
        seed[tuple(pts.T)] = True
        mat = mat | ((ndimage.distance_transform_edt(~seed) <= r_cells + 0.5) & case.domain)
    return mat


def project(case: core.Case, psi: np.ndarray, slack: float = 0.25):
    keep = case.keep
    mat = ((psi < 0) & case.domain) | keep
    r_cells = 0.5 * case.min_width / case.fine.spacing
    mat = open_width(mat, r_cells, slack) | keep
    mat = thicken_necks(case, mat, r_cells)
    mat = ndimage.binary_fill_holes(mat) & case.domain
    lab, _n = ndimage.label(mat)
    ids = np.unique(lab[keep])
    ids = ids[ids > 0]
    return np.isin(lab, ids), len(ids) == 1


def link_paths(case: core.Case, mat: np.ndarray, source: int = 1) -> np.ndarray:
    """材料の中を通って、保持ボディ source から他の保持ボディへ行く最短経路(6 近傍)のセル。"""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import dijkstra
    lab, n_keep = ndimage.label(case.keep)
    if n_keep < 2:
        return np.zeros_like(mat)
    ids = -np.ones(mat.shape, np.int64)
    n = int(mat.sum())
    ids[mat] = np.arange(n)
    rows, cols = [], []
    for axis in range(3):
        a = [slice(None)] * 3
        b = [slice(None)] * 3
        a[axis], b[axis] = slice(None, -1), slice(1, None)
        both = mat[tuple(a)] & mat[tuple(b)]
        rows.append(ids[tuple(a)][both])
        cols.append(ids[tuple(b)][both])
    src = ids[(lab == source) & mat]
    rows.append(np.full(src.size, n)); cols.append(src)
    r, c = np.concatenate(rows), np.concatenate(cols)
    w = np.where(r == n, 1e-6, 1.0)
    g = coo_matrix((np.concatenate([w, w]), (np.concatenate([r, c]), np.concatenate([c, r]))), shape=(n + 1, n + 1))
    dist, pred = dijkstra(g.tocsr(), indices=n, return_predecessors=True)
    flat = np.flatnonzero(mat.ravel())
    out = np.zeros(mat.size, bool)
    for k in range(1, n_keep + 1):
        if k == source:
            continue
        tgt = ids[(lab == k) & mat]
        if not tgt.size or not np.isfinite(dist[tgt]).any():
            continue
        node = int(tgt[np.argmin(dist[tgt])])
        while node != n and node >= 0:
            out[flat[node]] = True
            node = int(pred[node])
    return out.reshape(mat.shape)


def init_psi(mask: np.ndarray, width_cells: float = 2.0) -> np.ndarray:
    sdf = ndimage.distance_transform_edt(~mask) - ndimage.distance_transform_edt(mask)
    return np.clip(sdf / width_cells, -1.0, 1.0)


def resample(psi: np.ndarray, f_from: int, f_to: int, shape_to) -> np.ndarray:
    # セル中心 (i+0.5)/f_from = (j+0.5)/f_to
    coords = [(np.arange(n) + 0.5) * f_from / f_to - 0.5 for n in shape_to]
    g = np.meshgrid(*coords, indexing="ij")
    return ndimage.map_coordinates(psi, g, order=1, mode="nearest")


# ---------------------------------------------------------------- レベルセット
def evolve(case, psi, iters, q, dt, smooth, log, goal, sf_keep, tilt_adjoint=False, patience=12):
    """戻り値 (最良の psi, q, 履歴)。最良 = 安全率 sf_keep 以上で体積が最小の反復。"""
    prev = None
    dt0 = dt
    r_cells = 0.5 * case.min_width / case.fine.spacing
    best, hist, since = None, [], 0
    for it in range(iters):
        t0 = time.time()
        mat, ok = project(case, psi)
        if not ok and prev is not None:
            path = link_paths(case, prev["mat"])
            guard = (ndimage.distance_transform_edt(~path) <= r_cells + 1.0) & prev["mat"]
            psi = np.where(guard, np.minimum(psi, -0.3), psi)
            mat, ok = project(case, psi)
            if not ok:
                psi = np.where(prev["mat"] & ~mat, np.minimum(psi, -0.3), psi)
                mat, ok = project(case, psi)
            log(f"  {it}: 保持が切れた → {'回復' if ok else '回復せず'}")
            if not ok:
                dt *= 0.5
                psi = np.where(prev["near"] | prev["mat"], prev["psi"] - dt * prev["V"], 1.0)
                psi[case.keep] = -1.0
                psi[~case.domain] = 1.0
                continue
        res = core.strength(case, mat, adjoint=True, tilt_deg=15.0 if tilt_adjoint else None,
                            tilt_adjoint=tilt_adjoint)
        if res.get("sf") is None:
            log(f"  {it}: 解けない {res.get('reason')}")
            if prev is None:
                raise RuntimeError("出発形が解けない")
            psi = prev["psi"]
            dt *= 0.5
            continue
        vol = mat.sum() * case.fine.spacing ** 3
        hist.append(dict(it=it, vol=round(float(vol)), sf=round(res["sf"], 3), q=round(q, 3)))
        if res["sf"] >= sf_keep and (best is None or vol < best[0]):
            best, since = (vol, psi.copy(), q), 0
        else:
            since += 1
        neg = float(np.clip((1.15 * goal - res["top"]) / (0.3 * goal), 0.2, 1.0))
        G = res["sens"]
        known = np.isfinite(G)
        ind = ndimage.distance_transform_edt(~known, return_distances=False, return_indices=True)
        Gx = G[tuple(ind)]
        surf = known & ndimage.binary_dilation(~mat)
        g_ref = max(float(np.quantile(G[surf], q)), 1e-3 * float(np.nanmax(G)))
        V = np.where(Gx >= g_ref, np.minimum(Gx / g_ref - 1.0, 1.5), np.maximum(Gx / g_ref - 1.0, -1.0) * neg)
        near = ndimage.distance_transform_edt(~mat) <= 3.0
        prev = dict(psi=psi.copy(), mat=mat, V=V, near=near)
        psi = np.where(near | mat, psi - dt * V, 1.0)
        psi = np.clip(ndimage.gaussian_filter(psi, smooth), -1.0, 1.0)
        psi[case.keep] = -1.0
        psi[~case.domain] = 1.0
        # 1 回の変化を抑える(初期形が弱いと q が下限に張り付き、太らせすぎてから戻すのに 10 反復かかった)
        q = float(np.clip(q + np.clip(0.12 * (goal - res["top"]) / goal, -0.06, 0.06), 0.05, 0.85))
        at = np.round(res["top_xyz"].mean(0), 1).tolist()
        log(f"  {it}: vol={vol:8.0f} sf={res['sf']:.3f} top={res['top']:.2f} q={q:.3f} dt={dt:.2f} "
            f"t={time.time() - t0:.1f}s 山={at}")
        dt = min(dt0, dt * 1.2)
        if best is not None and since >= patience and it >= 2 * patience:
            log(f"  {patience} 反復のあいだ最良が更新されないので止める")
            break
    if best is None:
        log("  安全率の下限を満たす反復が無い → 最後の場")
        return psi, q, hist
    log(f"  最良 vol={best[0]:.0f}")
    return best[1], best[2], hist


# ---------------------------------------------------------------- 仕上げ
def finish(c2: core.Case, c3: core.Case, psi2, log, sf2_target: float, sf_min: float = 2.0, max_rounds: int = 4,
           good_enough: float = 2.04):
    """場の一様オフセット off(psi − off < 0 が材料)を粗い格子 c2 で二分探索して安全率 sf2_target を満たす最軽量を取り、
    採点と同じ細格子 c3 へ移してメッシュにし、採点と同じ手順で 0.67 / 0.5 mm の安全率と最小幅を確かめる。
    外れた分だけ sf2_target を動かしてやり直す(細格子の評価は 1 回 30〜60 秒なので、探索は粗い格子でする)。"""
    cache = {}

    def at2(off):
        off = round(off, 4)
        if off not in cache:
            mat, ok = project(c2, psi2 - off)
            r = core.strength(c2, mat) if ok else {"sf": None}
            cache[off] = (r.get("sf"), float(mat.sum() * c2.fine.spacing ** 3))
            log(f"  f2 off={off:+.3f} vol={cache[off][1]:.0f} sf2={r.get('sf')}")
        return cache[off]

    def lightest(target):
        for off in (-0.3, -0.15, 0.0, 0.2, 0.45):
            at2(off)
        ok = lambda k: cache[k][0] is not None and cache[k][0] >= target  # noqa: E731
        if not any(ok(k) for k in cache):
            for off in (0.7, 1.0, 1.4):
                at2(off)
                if ok(round(off, 4)):
                    break
        good = [k for k in cache if ok(k)]
        if not good:
            return None
        o = min(good, key=lambda k: cache[k][1])
        lower = [k for k in cache if k < o and not ok(k)]
        lo, hi = (max(lower), o) if lower else (o - 0.15, o)
        for _ in range(4):
            mid = 0.5 * (lo + hi)
            at2(mid)
            if ok(round(mid, 4)):
                hi = mid
            else:
                lo = mid
        good = [k for k in cache if ok(k)]
        return min(good, key=lambda k: cache[k][1])

    best, seen = None, {}
    for rnd in range(max_rounds):
        o = lightest(sf2_target)
        if o is None:
            log(f"  粗い格子で安全率 {sf2_target:.3f} に届くオフセットが無い")
            break
        if o in seen:
            log("  同じオフセットに戻った")
            break
        if c2.factor == 3:
            mat3, _ok = project(c3, psi2 - o)
        else:
            psi3 = resample(psi2 - o, c2.factor, 3, c3.fine.shape)
            psi3[c3.keep] = -1.0
            psi3[~c3.domain] = 1.0
            mat3, _ok = project(c3, psi3)
        v, f = core.mesh_from_mask(c3, mat3)
        try:
            m67 = core.mesh_strength(c3, v, f, 0.67)
            m50 = core.mesh_strength(c3, v, f, 0.5) if c3.name != "hanger90" else m67
            w = core.width_check(c3, v, f)
        except ValueError as e:
            # finalize が自己交差などでメッシュを拒む(採点でも失格)。この候補は不合格として太い側を試す
            log(f"  check off={o:+.3f}: finalize が拒んだ({str(e)[:80]})")
            seen[o] = 0.0
            sf2_target *= 1.02
            continue
        worst = min(m67.get("sf") or 0, m50.get("sf") or 0)
        passed = worst >= sf_min and w["status"] == "pass"
        seen[o] = worst
        log(f"  check off={o:+.3f} target2={sf2_target:.3f} vol={m67['volume_mm3']:.0f} sf67={m67.get('sf')} "
            f"sf50={m50.get('sf')} width={w['min_width_mm']} {w['status']} → {'合格' if passed else '不合格'}")
        if passed and (best is None or m67["volume_mm3"] < best["m67"]["volume_mm3"]):
            best = dict(v=v, f=f, off=o, m67=m67, m50=m50, width=w, sf2_target=sf2_target, mat=mat3)
        if passed and worst < good_enough:
            break
        if w["status"] != "pass":
            sf2_target *= 1.04
        else:
            sf2_target *= (sf_min * 1.01 / max(worst, 1e-3))
    return best


def choose_init(c2: core.Case, members, r_scale: float, r_min: float, sf_init: float, log):
    """丸棒の太さの倍率を 1〜3 で上げ、粗い格子の安全率が sf_init 以上になる最初の初期形を返す。
    届かなければ安全率が最大のもの(太らせて安全率が下がり始めたら打ち切る。path3000 は壁際の材料で下がる)。"""
    best = None
    for m in (1.0, 1.2, 1.45, 1.75, 2.1, 3.0):
        init = (rods_mask(c2, members, m * r_scale, m * r_min) & c2.domain) | c2.keep
        mat, ok = project(c2, init_psi(init))
        r = core.strength(c2, mat) if ok else {"sf": None}
        sf = r.get("sf") if ok else None
        at = np.round(r["top_xyz"].mean(0), 1).tolist() if sf is not None else None
        log(f"初期形 太さ×{m} vol={mat.sum() * c2.fine.spacing ** 3:.0f} sf2={sf} つながり={ok} 応力の山={at}")
        if sf is not None and sf >= sf_init:
            return init
        if sf is not None and best is not None and sf < best[0]:
            break
        if sf is not None and (best is None or sf > best[0]):
            best = (sf, init)
    return best[1] if best else init


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("case")
    ap.add_argument("--out")
    ap.add_argument("--iters", type=int, default=40)
    ap.add_argument("--step", type=int, default=3)
    ap.add_argument("--max-steps", type=int, default=3)
    ap.add_argument("--r-scale", type=float, default=1.3, help="LP の面積から決めた半径に掛ける倍率")
    ap.add_argument("--r-min", type=float, default=1.25, help="丸棒の最小半径(最小幅/2 の倍率)")
    ap.add_argument("--sf-init", type=float, default=2.5, help="初期形の粗い格子の安全率がこれを超えるまで棒を太らせる")
    ap.add_argument("--goal", type=float, default=GOAL_MPA * 0.95)
    ap.add_argument("--keep2", type=float, default=2.2, help="粗い格子で持ち越す最良の安全率の下限")
    ap.add_argument("--sf2-target", type=float, default=2.25, help="仕上げで粗い格子に課す安全率の初期値")
    ap.add_argument("--dt", type=float, default=0.3)
    ap.add_argument("--smooth", type=float, default=0.7)
    ap.add_argument("--q0", type=float, default=0.6)
    ap.add_argument("--tilt", action="store_true", help="随伴の J に 15° 傾けた 4 方向を足す")
    ap.add_argument("--init", default="lp", choices=("lp", "hull"))
    ap.add_argument("--from-psi2", help="保存した 1 mm 段の場(.npy)から 0.667 mm 段を始める(初期形と 1 mm 段を飛ばす)")
    ap.add_argument("--iters3", type=int, default=0, help="1 mm 段の後に 0.667 mm 格子で回す反復の数(0 なら回さない)")
    ap.add_argument("--tier-a", action="store_true", help="(既定。互換のため残す)")
    ap.add_argument("--clear-load-front", action="store_true",
                    help="荷重面の前 4 mm も空ける(採点は見ない。path600 は C の下角の入隅で安全率 1.5 に止まった)")
    args = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    tag = Path(args.out).stem if args.out else args.case
    logf = open(OUT / f"{tag}.log", "w", encoding="utf-8")
    t_start = time.time()

    def log(s):
        s = f"[{time.time() - t_start:6.0f}s] {s}"
        print(s, flush=True)
        logf.write(s + "\n"); logf.flush()

    log(f"== {args.case} {vars(args)}")
    c2 = core.load_case(args.case, factor=2, load_front=args.clear_load_front)
    c3 = core.load_case(args.case, factor=3, load_front=args.clear_load_front)
    try:
        if args.from_psi2:
            pass
        elif args.init == "lp":
            try:
                members = skeleton_members(c2, args.step, args.max_steps, log)
            except RuntimeError as e:
                # 保持ボディが探索格子で 1 セルの厚みしかないと、間引いた節点が乗らず支点が無くなる(hanger90 の座金)
                log(f"LP が解けない({e})→ 保持の凸包を初期形にする")
                members = None
            if members is not None:
                init = choose_init(c2, members, args.r_scale, args.r_min * c2.min_width / 2, args.sf_init, log)
        if not args.from_psi2 and args.init == "lp" and members is None:
            # LP が解けないとき: 最も大きい保持ボディから他の保持ボディへ、置ける所の中の最短経路を 1.5×最小幅の太さにする
            lab, n = ndimage.label(c2.keep)
            src = 1 + int(np.argmax(ndimage.sum(np.ones(lab.shape), lab, range(1, n + 1))))
            path = link_paths(c2, c2.domain, source=src)
            r = 1.5 * c2.min_width / 2 / c2.fine.spacing
            init = ((ndimage.distance_transform_edt(~path) <= r) & c2.domain) | c2.keep
            log(f"経路の初期形 保持 {n} 個 vol={init.sum() * c2.fine.spacing ** 3:.0f}")
        elif not args.from_psi2 and args.init == "hull":
            from scipy.spatial import Delaunay
            X, Y, Z = c2.centers()
            pts = np.stack([X[c2.keep], Y[c2.keep], Z[c2.keep]], 1)
            tri = Delaunay(pts[np.unique(Delaunay(pts).convex_hull)])
            init = (tri.find_simplex(np.stack([X.ravel(), Y.ravel(), Z.ravel()], 1)) >= 0).reshape(X.shape)
            init = (init & c2.domain) | c2.keep
        t_lp = time.time() - t_start
        if args.from_psi2:
            psi, q, hist = np.load(args.from_psi2).astype(float), args.q0, []
        else:
            psi = init_psi(init)
            psi[~c2.domain] = 1.0
            psi, q, hist = evolve(c2, psi, args.iters, args.q0, args.dt, args.smooth, log, args.goal, args.keep2,
                                  tilt_adjoint=args.tilt)
        np.save(OUT / f"{tag}_psi2.npy", psi.astype(np.float32))
        cf = c2
        if args.iters3 > 0:
            # 壁際の応力は 1 mm と 0.667 mm で大きく違う(path3000)。採点と同じ格子で詰める
            psi = resample(psi, 2, 3, c3.fine.shape)
            psi[c3.keep] = -1.0
            psi[~c3.domain] = 1.0
            psi, q, hist3 = evolve(c3, psi, args.iters3, q, args.dt * 0.5, args.smooth * 1.5, log, args.goal,
                                   core.TARGET_SF * 1.01, tilt_adjoint=args.tilt, patience=8)
            hist += hist3
            np.save(OUT / f"{tag}_psi3.npy", psi.astype(np.float32))
            cf = c3
        t_ls = time.time() - t_start
        res = finish(cf, c3, psi, log, args.sf2_target if cf is c2 else core.TARGET_SF * 1.01)
        if res is None:
            log("合格する形が無かった")
            return
        out = Path(args.out) if args.out else HERE.parent / "submissions2" / f"{args.case}.npz"
        out.parent.mkdir(parents=True, exist_ok=True)
        np.savez_compressed(out, vertices=res["v"], faces=res["f"])
        secs = time.time() - t_start
        summary = dict(case=args.case, args=vars(args), seconds=round(secs, 1), seconds_init=round(t_lp, 1),
                       seconds_levelset=round(t_ls - t_lp, 1), seconds_finish=round(secs - t_ls, 1),
                       volume_mm3=round(res["m67"]["volume_mm3"]), sf67=res["m67"]["sf"], sf50=res["m50"]["sf"],
                       factor67=res["m67"]["factor"], min_width=res["width"]["min_width_mm"], offset=res["off"],
                       sf2_target=res["sf2_target"], history=hist)
        json.dump(summary, open(out.with_suffix(".json"), "w"), indent=1, default=float)
        log(f"wrote {out} vol={summary['volume_mm3']} sf67={summary['sf67']:.3f} sf50={summary['sf50']:.3f} "
            f"({secs:.0f}s)")
    finally:
        c2.cleanup()
        c3.cleanup()


if __name__ == "__main__":
    main()

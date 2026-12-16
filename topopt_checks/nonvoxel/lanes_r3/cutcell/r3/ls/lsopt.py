"""反応拡散型レベルセットによる形状最適化(体積最小、採点の安全率 2 以上、最小幅)。

    .venv/Scripts/python.exe ls/lsopt.py <case> [--iters2 60 --iters3 12]

場 psi(セル中心、[-1,1]、負が材料)を持ち、毎回
  1. 材料 = psi<0 ∧ 置ける所 ∪ 保持 → 最小幅の開き(半径 r の球の和) → 空洞埋め → 保持につながる成分だけ
  2. 採点と同じ FEM(材料セルだけの H8)で解き、部材域セルの駆動応力(露出面の面中心 von Mises の最大)を出す
  3. 速度 V = S/σref − 1(S は最寄りの部材セルの駆動応力へ延長)、psi ← clip(psi − dt·V)、ガウス平滑(拡散項)
  4. σref は「上位 4 mm² の応力」が目標へ寄るよう乗算で調整(体積の未定乗数の役)
内部の低応力セルは psi が積み上がって 0 を越えるので穴が開く(トポロジー変化)。
前半は 1 mm 格子(factor 2)で動かし、後半は採点と同じ 0.667 mm 格子(factor 3)で詰め、最後に一様オフセットを
二分探索して安全率 2 ちょうどへ合わせる。
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np
from scipy import ndimage
from scipy.spatial import Delaunay

sys.path.insert(0, str(Path(__file__).resolve().parent))
import core  # noqa: E402

OUT = Path(__file__).resolve().parents[1] / "out" / "ls_out"
GOAL_MPA = 20.0  # 許容 40 MPa / 目標安全率 2
DUAL = True
ADJ = False


def open_width(mat: np.ndarray, r_cells: float, slack: float) -> np.ndarray:
    """半径 r の球が入る芯を r 膨らませた範囲だけ残す(最小幅 ≈ 2r − 2·slack·h)。"""
    d_in = ndimage.distance_transform_edt(mat)
    core_ = d_in >= r_cells + 0.5 - slack
    if not core_.any():
        return np.zeros_like(mat)
    d_core = ndimage.distance_transform_edt(~core_)
    return mat & (d_core <= r_cells + 0.5 - slack + 1e-6)


def thin_medial(mat: np.ndarray, required_cells: float) -> np.ndarray:
    """採点の最小幅(final_width.measure_samples)と同じ中軸の太さを細格子で測り、required 未満の中軸点を返す (k,3)。

    開き(球の和)は芯が離れた所で球どうしが浅く重なる「くびれ」を残し、中軸の太さでは細く測られる。
    """
    feature = ndimage.distance_transform_edt(mat, return_distances=False, return_indices=True)
    cos_limit = np.cos(np.radians(150.0))
    out = []
    for axis in range(3):
        lead = [slice(None)] * 3
        tail = [slice(None)] * 3
        lead[axis], tail[axis] = slice(None, -1), slice(1, None)
        both = mat[tuple(lead)] & mat[tuple(tail)]
        p = np.argwhere(both)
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


def thicken_necks(case: core.Case, mat: np.ndarray, r_cells: float, rounds: int = 2) -> np.ndarray:
    for _ in range(rounds):
        pts = thin_medial(mat & ~case.keep | mat, 2.0 * r_cells)
        if not len(pts):
            break
        seed = np.zeros_like(mat)
        seed[tuple(pts.T)] = True
        seed &= ~case.keep
        if not seed.any():
            break
        mat = mat | ((ndimage.distance_transform_edt(~seed) <= r_cells + 0.5) & case.domain)
    return mat


def link_paths(case: core.Case, mat: np.ndarray) -> np.ndarray:
    """材料の中を通って、最初の保持ボディから他の保持ボディへ行く最短経路(6 近傍)のセルを返す。"""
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
    src = ids[(lab == 1) & mat]
    rows.append(np.full(src.size, n)); cols.append(src)
    r, c = np.concatenate(rows), np.concatenate(cols)
    w = np.where(r == n, 1e-6, 1.0)
    g = coo_matrix((np.concatenate([w, w]), (np.concatenate([r, c]), np.concatenate([c, r]))), shape=(n + 1, n + 1))
    dist, pred = dijkstra(g.tocsr(), indices=n, return_predecessors=True)
    flat = np.flatnonzero(mat.ravel())
    out = np.zeros(mat.size, bool)
    for k in range(2, n_keep + 1):
        tgt = ids[(lab == k) & mat]
        if not tgt.size or not np.isfinite(dist[tgt]).any():
            continue
        node = int(tgt[np.argmin(dist[tgt])])
        while node != n and node >= 0:
            out[flat[node]] = True
            node = int(pred[node])
    return out.reshape(mat.shape)


def project(case: core.Case, psi: np.ndarray, slack: float):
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


def hull_mask(case: core.Case) -> np.ndarray:
    X, Y, Z = case.centers()
    pts = np.stack([X[case.keep], Y[case.keep], Z[case.keep]], 1)
    tri = Delaunay(pts[np.unique(Delaunay(pts).convex_hull)])
    inside = tri.find_simplex(np.stack([X.ravel(), Y.ravel(), Z.ravel()], 1)) >= 0
    return inside.reshape(X.shape) & case.domain


def init_psi(mask: np.ndarray, width_cells: float = 2.0) -> np.ndarray:
    sdf = ndimage.distance_transform_edt(~mask) - ndimage.distance_transform_edt(mask)
    return np.clip(sdf / width_cells, -1.0, 1.0)


def velocity(case: core.Case, mat: np.ndarray, drive: np.ndarray, sig_ref: float, band_cells: float):
    known = np.isfinite(drive)
    ind = ndimage.distance_transform_edt(~known, return_distances=False, return_indices=True)
    S = drive[tuple(ind)]
    V = np.clip(S / sig_ref - 1.0, -1.0, 1.5)
    near = ndimage.distance_transform_edt(~mat) <= band_cells
    return V, near


def evolve(case, psi, iters, sig_ref, dt, smooth, slack, log, tag, goal, sf_keep=2.0, protect=False):
    """戻り値 (最良の psi, sig_ref)。最良 = 安全率 sf_keep 以上で体積が最小の反復(無ければ最後)。

    保持が切れる更新は、消えたセルを場に戻して打ち消す。戻しても切れるときは前の場から dt を縮めてやり直す。
    """
    prev_mat = None
    dt0 = dt
    r_cells = 0.5 * case.min_width / case.fine.spacing
    best = None
    for it in range(iters):
        t0 = time.time()
        mat, ok = project(case, psi, slack)
        if not ok and prev_mat is not None:
            # 保持どうしをつなぐ最短経路を最小幅の太さで守る。それでも切れたら消えたセルを全部戻す
            path = link_paths(case, prev_mat)
            guard = (ndimage.distance_transform_edt(~path) <= r_cells + 1.0) & prev_mat
            psi = np.where(guard, np.minimum(psi, -0.3), psi)
            mat, ok = project(case, psi, slack)
            how = "経路を守って回復"
            if not ok:
                psi = np.where(prev_mat & ~mat, np.minimum(psi, -0.3), psi)
                mat, ok = project(case, psi, slack)
                how = "消えたセルを戻して回復" if ok else "回復せず"
            log(f"{tag} {it}: 保持が切れた → {how}")
            if not ok:
                dt *= 0.5
                psi = np.where(prev_near | prev_mat, prev_psi - dt * prev_V, 1.0)
                psi[case.keep] = -1.0
                psi[~case.domain] = 1.0
                continue
        res = core.strength(case, mat, adjoint=ADJ)
        if res.get("sf") is None:
            log(f"{tag} {it}: 解けない {res.get('reason')}")
            if prev_mat is None:
                raise RuntimeError("出発形が解けない")
            psi = prev_psi
            continue
        vol = mat.sum() * case.fine.spacing ** 3
        np.save(OUT / f"{case.name}_last_{tag}.npy", mat)
        if res["sf"] >= sf_keep and (best is None or vol < best[0]):
            best = (vol, psi.copy(), sig_ref)
        # 応力が目標を超えている間は削る速さを落とす(削りが太らせを追い越すと応力集中が暴れる)
        neg = float(np.clip((1.15 * goal - res["top"]) / (0.3 * goal), 0.2, 1.0))
        if ADJ:
            # 随伴感度 g(セルが居ることで p ノルム応力がどれだけ下がるか)で速度を決める。g_ref は表面セルの
            # 分位点 q で取り、q を「上位 4 mm² の応力」が目標に寄るよう動かす(体積の未定乗数の役)
            G = res["sens"]
            known = np.isfinite(G)
            ind = ndimage.distance_transform_edt(~known, return_distances=False, return_indices=True)
            Gx = G[tuple(ind)]
            surf = known & ndimage.binary_dilation(~mat) 
            gs = G[surf]
            g_ref = max(float(np.quantile(gs, sig_ref)), 1e-3 * float(np.nanmax(G)))
            V = np.where(Gx >= g_ref, np.minimum(Gx / g_ref - 1.0, 1.5), np.maximum(Gx / g_ref - 1.0, -1.0) * neg)
            near = ndimage.distance_transform_edt(~mat) <= 3.0
        elif DUAL:
            # 太らせるのは目標超えの所だけ、削るのは σref 未満の所だけ。1 本の σref で両方を決めると、
            # 応力集中 1 か所のために σref が下がり、目標未満の所まで太った(path600 で部材 7.4k mm³ に張り付いた)
            known = np.isfinite(res["drive"])
            ind = ndimage.distance_transform_edt(~known, return_distances=False, return_indices=True)
            S = res["drive"][tuple(ind)]
            V = np.where(S > goal, np.minimum(2.0 * (S / goal - 1.0), 1.5),
                         np.where(S < sig_ref, np.maximum(S / sig_ref - 1.0, -0.6) * neg, 0.0))
            near = ndimage.distance_transform_edt(~mat) <= 3.0
        else:
            V, near = velocity(case, mat, res["drive"], sig_ref, 3.0)
            V = np.where(V < 0, np.maximum(V, -0.6) * neg, V)
        thin = mat & ~open_width(mat, r_cells + 1.0, slack) if protect else np.zeros_like(mat)
        V = np.where(thin, np.maximum(V, 0.0), V)
        prev_psi, prev_mat, prev_V, prev_near = psi.copy(), mat, V, near
        psi = np.where(near | mat, psi - dt * V, 1.0)
        psi = ndimage.gaussian_filter(psi, smooth)
        psi = np.clip(psi, -1.0, 1.0)
        psi = np.where(thin, np.minimum(psi, prev_psi), psi)
        psi[case.keep] = -1.0
        psi[~case.domain] = 1.0
        ratio = goal / res["top"]
        if ADJ:  # ここでは sig_ref は分位点 q
            sig_ref = float(np.clip(sig_ref + 0.12 * (goal - res["top"]) / goal, 0.02, 0.8))
        elif DUAL:
            sig_ref = float(np.clip(sig_ref * ratio ** 0.3, 0.2 * goal, 1.0 * goal))
        else:
            sig_ref = float(np.clip(sig_ref * ratio ** 0.2, 0.5 * goal, 1.2 * goal))
        log(f"{tag} {it}: vol={vol:8.0f} sf={res['sf']:.3f} top={res['top']:.2f} peak={res['peak']:.1f} "
            f"sigref={sig_ref:.2f} dt={dt:.2f} t={time.time() - t0:.1f}s")
        dt = min(dt0, dt * 1.2)
    if best is None:
        log(f"{tag}: 安全率 {sf_keep} 以上の反復が無い → 最後の場を使う")
        return psi, sig_ref
    log(f"{tag}: 最良 vol={best[0]:.0f}")
    return best[1], best[2]


def upsample(psi2: np.ndarray, shape3) -> np.ndarray:
    # factor 2 → 3: セル中心 (i+0.5)/2 = (j+0.5)/3 → i = (j+0.5)*2/3 - 0.5
    coords = [(np.arange(n) + 0.5) * 2.0 / 3.0 - 0.5 for n in shape3]
    g = np.meshgrid(*coords, indexing="ij")
    return ndimage.map_coordinates(psi2, g, order=1, mode="nearest")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("case")
    ap.add_argument("--iters2", type=int, default=60)
    ap.add_argument("--iters3", type=int, default=3)
    ap.add_argument("--goal2", type=float, default=GOAL_MPA)
    ap.add_argument("--goal3", type=float, default=GOAL_MPA * 0.97)
    ap.add_argument("--dt", type=float, default=0.3)
    ap.add_argument("--smooth", type=float, default=0.7)
    ap.add_argument("--keep2", type=float, default=2.2, help="1 mm 段で持ち越す最良の安全率の下限(0.667 mm で下がる分)")
    ap.add_argument("--protect", action="store_true", help="最小幅すれすれの部材を痩せさせない")
    ap.add_argument("--from-psi3", help="保存した psi3(.npy)から 0.667 mm 段を続ける")
    ap.add_argument("--q3", type=float, default=0.1, help="--from-psi3 のときの分位点 q の初期値")
    ap.add_argument("--from-psi2", help="1 mm 段を飛ばし、保存した psi2(.npy)から 0.667 mm 段を始める")
    ap.add_argument("--mode", default="adj", choices=("adj", "dual", "single"),
                    help="速度の決め方: adj=随伴感度、dual=応力比(太らせは目標超えだけ)、single=応力比(σref 1 本)")
    args = ap.parse_args()
    global DUAL, ADJ
    DUAL, ADJ = args.mode == "dual", args.mode == "adj"
    OUT.mkdir(parents=True, exist_ok=True)
    logf = open(OUT / f"{args.case}.log", "a", encoding="utf-8")

    def log(s):
        print(s, flush=True)
        logf.write(s + "\n"); logf.flush()

    log(f"== {args.case} {vars(args)}")
    if args.from_psi3:
        psi, sig_ref = None, args.q3
    elif args.from_psi2:
        psi = np.load(args.from_psi2)
        sig_ref = 0.3
    else:
        c2 = core.load_case(args.case, factor=2)
        psi = init_psi(hull_mask(c2))
        sig_ref = 0.3 if ADJ else (0.5 if DUAL else 0.8) * args.goal2
        psi, sig_ref = evolve(c2, psi, args.iters2, sig_ref, args.dt, args.smooth, 0.25, log, "f2", args.goal2,
                              sf_keep=args.keep2, protect=args.protect)
        np.save(OUT / f"{args.case}_psi2.npy", psi)
        c2.prob.cleanup()
    if args.iters3 < 0:
        return

    c3 = core.load_case(args.case, factor=3)
    psi3 = np.load(args.from_psi3) if args.from_psi3 else upsample(psi, c3.fine.shape)
    psi3[c3.keep] = -1.0
    psi3[~c3.domain] = 1.0
    psi3, sig_ref = evolve(c3, psi3, args.iters3, sig_ref, args.dt * 0.5, args.smooth * 1.5, 0.25, log, "f3",
                              args.goal3)
    np.save(OUT / f"{args.case}_psi3.npy", psi3)
    finish(c3, psi3, log)


def finish(c3, psi3, log, sf_min=2.0):
    """一様オフセット off(psi − off < 0 が材料)を二分探索し、安全率 sf_min 以上で体積が最小のものを出す。"""
    def trial(off):
        mat, ok = core_project(c3, psi3 - off)
        if not ok:
            return None, mat
        r = core.strength(c3, mat, want_field=False)
        return r, mat

    # 足すほど安全率が下がる形もある(path3000)ので、両側を粗く走査してから、合格した最軽量と
    # その一段軽い側の間を二分探索する
    tried = {}
    for off in (-0.3, -0.15, -0.05, 0.0, 0.1, 0.25, 0.45):
        r, mat = trial(off)
        sf = None if r is None else r.get("sf")
        vol = mat.sum() * c3.fine.spacing ** 3
        tried[off] = (sf, vol, mat)
        log(f"finish off={off:+.3f} vol={vol:.0f} sf={sf}")
    ok = [o for o, (sf, _v, _m) in tried.items() if sf is not None and sf >= sf_min]
    best = None
    if ok:
        o = min(ok, key=lambda k: tried[k][1])
        best = (tried[o][1], o, tried[o][2])
        lower = [k for k in tried if k < o]
        lo, hi = (max(lower), o) if lower else (o - 0.1, o)
        for _ in range(5):
            mid = 0.5 * (lo + hi)
            r, mat = trial(mid)
            sf = None if r is None else r.get("sf")
            vol = mat.sum() * c3.fine.spacing ** 3
            log(f"finish off={mid:+.3f} vol={vol:.0f} sf={sf}")
            if sf is not None and sf >= sf_min:
                hi = mid
                if vol < best[0]:
                    best = (vol, mid, mat)
            else:
                lo = mid
    if best is None:
        log("finish: 安全率 2 に届かない")
        return
    vol, off, mat = best
    np.save(OUT / f"{c3.name}_mat3.npy", mat)
    write_mesh(c3, mat)
    log(f"finish: off={off:+.3f} vol={vol:.0f} → ls_out/cand_{c3.name}.npz")


def write_mesh(c3, mat):
    """材料マスクの符号付き距離(境界はセル中心の中間)を軽く平滑化して切る。

    psi をそのまま切ると、開き・空洞埋めで psi と材料が食い違う所で面がセル中心に貼り付き、
    採点の最小幅で 1.5 mm の薄い所が出た(dilution120)。マスクから作った距離なら食い違わない。
    """
    sdf = (ndimage.distance_transform_edt(~mat) - 0.5) - (ndimage.distance_transform_edt(mat) - 0.5)
    sdf = np.where(mat, -np.maximum(-sdf, 0.5), np.maximum(sdf, 0.5))
    field = ndimage.gaussian_filter(sdf, 0.8)
    v, f = core.mesh_from_field(c3, field, mat)
    np.savez(OUT / f"cand_{c3.name}.npz", vertices=v, faces=f)
    return v, f


def core_project(c3, psi):
    return project(c3, psi, 0.25)


if __name__ == "__main__":
    main()

"""3回目 lsnull の実行口。run2.py(2回目)と同じ手順で、更新(速度の決め方)だけを切り替えられるようにしたもの。

    .venv/Scripts/python.exe r3/ls/run3.py <case> --update quant|slp [--dt 0.3 --pnorm 8 --qmax 0.8 --goalx 1.0 --shift 0.5 0.5 0.5]

quant: 2回目の手作りの制御(感度の分位 q を応力の差で動かす)。slp: 体積最小・応力 ≤ 目標の制約つき最適化の 1 歩
(線形化した応力の変化が (目標 − 今の応力) に一致するよう、速度の閾値 λ を 1 次元で解く)。

1. 1 mm 格子(探索格子の 1/2)で、反応拡散型レベルセットを随伴感度で動かす(lsopt の射影と速度を使う)。
   線形解法は PARDISO(1 回分解して順問題と随伴を後退代入)。
2. 安全率 keep 以上で体積が最小だった場を 1/3 格子へ上げ、一様オフセットを 1/3 格子の安全率で探す。
3. 候補をメッシュにして採点と同じ占有化で 0.5 mm 格子でも測り、両方 2.0 以上・最小幅 pass の最軽量を出す。
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np
from scipy import ndimage

sys.path.insert(0, str(Path(__file__).resolve().parent))
import core  # noqa: E402
import judge  # noqa: E402
import lsopt  # noqa: E402
from duocad.topopt import final_check, voxelize  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "out"
SUB = ROOT / "out"
GOAL = 20.0
UPDATE = "quant"        # 更新の種類(main が --update で書き換える)
QMAX = 0.8              # quant: 分位 q の上限
SLP = dict(relax=1.0, kappa_adapt=False, target=None, a=1.0, b=1.0, cap=None, a0=1.0, b0=1.0, cap0=None, fit=False, tr=False)  # slp の設定(main が書き換える)
SHIFT = (0.0, 0.0, 0.0)  # 探索の段(2 mm・1 mm)の格子の原点の移動量(細格子セルの個数)
TRACE: list = []        # 反復ごとの記録(予測と実測)
INFO: dict = {}         # 段ごとの結果(切り分け用)
REINIT = __import__("os").environ.get("LS_REINIT", "1") == "1"  # 試験用の切り替え
SF_MIN = 2.0


REPAIRED = [False]  # 直前の project が経路を足したか(仕上げは足した形を使わない)


def project(case, psi, slack=0.25, keep_seeds=False):
    """lsopt.project に、開きで保持どうしが切れたら生の材料(psi<0)の中の最短経路を足す処理を加えたもの。
    足した経路は最小幅の太らせ(thicken_necks)が太さを戻す。戻り値 (材料, 保持が 1 つにつながったか)。"""
    keep = case.keep
    raw = ((psi < 0) & case.domain) | keep
    r_cells = 0.5 * case.min_width / case.fine.spacing
    mat = lsopt.open_width(raw, r_cells, slack) | keep
    lab, _n = ndimage.label(mat)
    ids = np.unique(lab[keep])
    REPAIRED[0] = bool((ids > 0).sum() > 1)
    if REPAIRED[0]:
        path = lsopt.link_paths(case, raw)
        mat |= (ndimage.distance_transform_edt(~path) <= r_cells + 0.5) & case.domain
    mat = thicken(case, mat, r_cells, keep_seeds=keep_seeds)
    mat = ndimage.binary_fill_holes(mat) & case.domain
    lab, _n = ndimage.label(mat)
    ids = np.unique(lab[keep])
    ids = ids[ids > 0]
    return np.isin(lab, ids), len(ids) == 1


def reinit_band(psi, mat, band=2.0):
    """境界から band セル以内だけ psi を材料の符号付き距離(band で ±1 に切る)へ置き直す。内部は残す。

    置き直さないと部材の内部の psi が平滑化で 0 近くまで平らになり、わずかな変化で部材ごと消えた(hanger で dt が
    0.01 でも 16 万 → 14 万 mm³)。開き・太らせで psi と材料が食い違う所もここで揃う。内部を残すのは、低感度の
    内部に psi が溜まって穴が開く(位相の変化)仕組みを止めないため。"""
    d_out = ndimage.distance_transform_edt(~mat) - 0.5
    d_in = ndimage.distance_transform_edt(mat) - 0.5
    sdf = np.where(mat, -d_in, d_out)
    return np.where(np.abs(sdf) <= band, np.clip(sdf / band, -1.0, 1.0), psi)


def thin_points(mat, required_cells):
    """lsopt.thin_medial と同じ中軸の太さで細い点を探し、点 (k,3) と太さ w (k,) を返す。"""
    feature = ndimage.distance_transform_edt(mat, return_distances=False, return_indices=True)
    cos_limit = np.cos(np.radians(150.0))
    pts, ws = [], []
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
        pts.append(p[bad])
        ws.append(w[bad])
    if not pts:
        return np.zeros((0, 3), int), np.zeros(0)
    return np.concatenate(pts), np.concatenate(ws)


def thicken(case, mat, r_cells, rounds=4, keep_seeds=False):
    """採点の最小幅と同じ中軸の太さで細い点を探し、点の周りの球の置ける所を材料にする。

    半径は、近くに置けない所がある点(片側がふさがれた太さ w の壁。hanger の棒に沿う環)では、もう片側だけで 2r にする
    2r − w/2、両側が空いている首では r。片側の壁を r で太らせると 1 回に不足の半分しか太らず、hanger の環で 3 回では
    届かなかった。全部を 2r − w/2 にすると両側の首を太らせすぎた(hanger で +5 万 mm³)。
    保持ボディの中の細い点も種にできる(keep_seeds): 採点は保持も含めた完成メッシュの幅を測り、hanger の荷重を受ける環
    (厚さ約 5 mm)とボスは単体では要求 11.9 mm を割る。種にするのは仕上げだけ。探索中から使うと、ボスの間の板が育って
    安全率 1.55 に張り付いた。
    """
    blocked = None
    for _ in range(rounds):
        pts, w = thin_points(mat, 2.0 * r_cells)
        if not keep_seeds and len(pts):
            out = ~case.keep[tuple(pts.T)]
            pts, w = pts[out], w[out]
        if not len(pts):
            break
        if blocked is None:
            blocked = ndimage.distance_transform_edt(case.domain)  # 置けない所までの距離
        one_sided = blocked[tuple(pts.T)] <= r_cells + 0.5 * w
        rad = np.where(one_sided, 2.0 * r_cells - 0.5 * w, r_cells) + 0.5
        radius = np.full(mat.shape, -1.0)
        np.maximum.at(radius, tuple(pts.T), rad)
        seed = radius >= 0
        dist, ind = ndimage.distance_transform_edt(~seed, return_indices=True)
        grown = mat | ((dist <= radius[tuple(ind)]) & case.domain)
        if grown.sum() == mat.sum():
            break
        mat = grown
    return mat


def connect(case, psi, slack=0.25):
    """射影で保持どうしが切れる場を、太らせた側の材料の中の最短経路を最小幅で守ってつなぐ。戻り値 (psi, 守ったか)。"""
    _mat, ok = project(case, psi, slack)
    if ok:
        return psi, False
    for extra in (0.3, 0.6, 1.0, 1.6):
        thick, ok2 = project(case, psi - extra, slack)
        if ok2:
            break
    else:
        return psi, False
    r_cells = 0.5 * case.min_width / case.fine.spacing
    path = lsopt.link_paths(case, thick)
    # 最短経路は材料の縁を通るので、管を材料で切ると半分の太さになり開きに消される。管は置ける所全体で取る
    guard = (ndimage.distance_transform_edt(~path) <= r_cells + 0.5) & case.domain
    psi = np.where(guard, np.minimum(psi, -0.3), psi)
    return psi, True


def fit_ab(hist, a0, b0, mu=1.0, last=10):
    """実測の ΔT = a·R − b·A を、事前値 (a0, b0) へ引き寄せたリッジ回帰で当てはめる(事前値は観測 mu 件ぶんの重み)。"""
    H = hist[-last:]
    M = np.array([[r_, -a_] for r_, a_, _y in H], float)
    y = np.array([y_ for _r, _a, y_ in H], float)
    sc = max(float(np.sqrt(np.mean(M ** 2))), 1e-3)
    x0 = np.array([a0, b0])
    x = np.linalg.solve(M.T @ M + mu * sc ** 2 * np.eye(2), M.T @ y + mu * sc ** 2 * x0)
    return float(np.clip(x[0], 0.3, 10.0)), float(np.clip(x[1], 0.0, 1.5))


def predict_step(case, mat, psi, Gx, V, res, dt, smooth):
    """速度 V で ψ を更新したとき入れ替わるセルの応力の予測変化 ΔT(MPa、top の変化)と、外れるセル数・足されるセル数、
    外れるセルの D の和 R・足されるセルの D の和 A(ΔT = a·R − b·A、a・b は SLP の設定)。
    D = (top/J)·G/PENAL(セル 1 個を外す・足すときの top の変化の 1 次の見積もり)。射影の前の素の更新で数える。"""
    from duocad.topopt import stress as _stress
    D = res["top"] / res["J"] * Gx / _stress.PENAL
    near = ndimage.distance_transform_edt(~mat) <= 3.0
    p = np.where(near | mat, psi - dt * V, 1.0)
    p = np.clip(ndimage.gaussian_filter(p, smooth), -1.0, 1.0)
    p[case.keep] = -1.0
    p[~case.domain] = 1.0
    new = (p < 0) | case.keep
    rem, add = mat & ~new, new & ~mat
    R, A = float(D[rem].sum()), float(D[add].sum())
    return SLP["a"] * R - SLP["b"] * A, int(rem.sum()), int(add.sum()), R, A


def slp_velocity(case, mat, psi, Gx, surf, res, goal_c, dt, smooth, kappa):
    """体積最小・応力 ≤ 目標の線形化(逐次線形計画の 1 歩)。

    速度は 2 回目と同じ形 V = clip(G/λ − 1, −1, 1.5) で、λ(2 回目の g_ref にあたる)を分位の帰還ではなく、
    「ψ の更新(−dt·V、ガウス平滑、符号の入れ替わり)で入れ替わるセルの応力の予測変化 ΔT が、目標までの差
    (goal_c − top)に一致する」条件から解く。予測は p ノルムの感度を上位 4 mm² の値 top で較正した
    D = (top/J)·G/PENAL を、外れるセルは a 倍、足されるセルは b 倍して使う(ΔT = a·ΣD_外れ − b·ΣD_足し)。
    SLP["cap"] があれば、入れ替わるセルの総数を表面セル数の cap 倍までに抑える(信頼領域)。戻り値 (V, 情報)。
    """
    from duocad.topopt import stress as _stress
    r = res["top"] / res["J"]
    D = r * Gx / _stress.PENAL
    near = ndimage.distance_transform_edt(~mat) <= 3.0
    need = SLP["relax"] * (goal_c - res["top"]) / kappa
    keep, dom = case.keep, case.domain
    act = near | mat
    sl = tuple(slice(max(int(a.min()) - 5, 0), int(a.max()) + 6) for a in np.nonzero(act))
    psi_c, mat_c, act_c, Gx_c, D_c, keep_c, dom_c = (x[sl] for x in (psi, mat, act, Gx, D, keep, dom))
    a_, b_ = SLP["a"], SLP["b"]

    def trial(lam):
        V = np.clip(Gx_c / lam - 1.0, -1.0, 1.5)
        p = np.where(act_c, psi_c - dt * V, 1.0)
        p = np.clip(ndimage.gaussian_filter(p, smooth), -1.0, 1.0)
        p[keep_c] = -1.0
        p[~dom_c] = 1.0
        new = (p < 0) | keep_c
        rem, add = mat_c & ~new, new & ~mat_c
        R, A = float(D_c[rem].sum()), float(D_c[add].sum())
        return a_ * R - b_ * A, int(rem.sum()), int(add.sum()), R, A

    pos = Gx[surf]
    pos = pos[pos > 0]
    lam0 = float(np.median(pos)) if pos.size else 1.0
    lo, hi = np.log(lam0 * 1e-2), np.log(lam0 * 1e2)
    cap = None if SLP["cap"] is None else SLP["cap"] * int(surf.sum())
    if cap is None:
        t_lo, t_hi = trial(np.exp(lo)), trial(np.exp(hi))
        if need <= t_lo[0]:
            lam = float(np.exp(lo))
        elif need >= t_hi[0]:
            lam = float(np.exp(hi))
        else:
            for _ in range(16):
                mid = 0.5 * (lo + hi)
                if trial(np.exp(mid))[0] > need:
                    hi = mid
                else:
                    lo = mid
            lam = float(np.exp(0.5 * (lo + hi)))
        got = trial(lam)
    else:
        # 入れ替わる総数が cap 以下の λ のうち、予測変化が目標に最も近いもの(λ を対数の格子で走査)
        grid = np.exp(np.linspace(lo, hi, 21))
        res_ = [trial(l_) for l_ in grid]
        ok_ = [k for k, t in enumerate(res_) if t[1] + t[2] <= cap]
        if not ok_:  # どの λ でも超える(位相の入れ替えが一度に起きる): 総数が最小のもの
            ok_ = [int(np.argmin([t[1] + t[2] for t in res_]))]
        # 線形計画の解: 予測変化が目標以下(応力が余る側)の中で、体積を最も減らすもの。無ければ予測変化が最小のもの
        tol_ = 0.02 * abs(need) + 1e-6
        feas = [k for k in ok_ if res_[k][0] <= need + tol_]
        k = max(feas, key=lambda k: res_[k][1] - res_[k][2]) if feas else min(ok_, key=lambda k: res_[k][0])
        lam, got = float(grid[k]), res_[k]
        if feas and k + 1 < len(grid):  # 次の格子点との間で、条件を満たす最大の λ(最大の削り)を二分で探す
            a_l, b_l = np.log(grid[k]), np.log(grid[k + 1])
            for _ in range(6):
                mid = 0.5 * (a_l + b_l)
                t = trial(np.exp(mid))
                if t[1] + t[2] <= cap and t[0] <= need + tol_:
                    a_l, lam, got = mid, float(np.exp(mid)), t
                else:
                    b_l = mid
    V = np.clip(Gx / lam - 1.0, -1.0, 1.5)
    info = dict(lam=lam, pred=got[0], need=need, rem=got[1], add=got[2], R=got[3], A=got[4],
                q_eq=float(np.mean(Gx[surf] < lam)), r=r)
    return V, info


def evolve(case, psi, iters, log, q=0.3, dt=0.3, smooth=0.7, slack=0.25, sf_keep=2.2, goal=GOAL, last=False,
           calib=None):
    """随伴感度の速度で psi を動かす。戻り値 (psi, q)。psi は安全率 sf_keep 以上で体積が最小の反復のもの
    (無ければ安全率最大)。last(粗い格子の前段)なら、最初に応力が跳ねた所で打ち切り、最後に受け入れた場を返す
    (粗い格子では内部の psi が 0 付近に溜まり、一度に大きく抜けて部材が消える。hanger で 36 万 → 11 万 mm³)。"""
    r_cells = 0.5 * case.min_width / case.fine.spacing
    best, best_any = None, None
    prev = None
    prev_top = None
    pend = None
    kappa = 1.0
    hist = []
    if UPDATE != "quant":
        SLP["a"], SLP["b"] = SLP["a0"], SLP["b0"]
        if SLP["tr"]:
            SLP["cap"] = SLP["cap0"]
    dt0 = dt
    psi, fixed = connect(case, psi, slack)
    if fixed:
        log("段の始め: 保持が切れていた → 経路を守った")
    for it in range(iters):
        t0 = time.time()
        mat, ok = project(case, psi, slack)
        if not ok and prev is not None:
            p_psi, p_mat, p_V, p_near = prev
            path = lsopt.link_paths(case, p_mat)
            guard = (ndimage.distance_transform_edt(~path) <= r_cells + 0.5) & case.domain
            psi = np.where(guard, np.minimum(psi, -0.3), psi)
            mat, ok = project(case, psi, slack)
            if not ok:
                psi = np.where(p_mat & ~mat, np.minimum(psi, -0.3), psi)
                mat, ok = project(case, psi, slack)
            if not ok:
                dt *= 0.5
                psi = np.where(p_near | p_mat, p_psi - dt * p_V, 1.0)
                psi[case.keep] = -1.0
                psi[~case.domain] = 1.0
                log(f"{it}: 保持が切れた → dt={dt:.2f} でやり直し")
                pend = None
                continue
        if REINIT:
            psi = reinit_band(psi, mat)
        psi[case.keep] = -1.0
        psi[~case.domain] = 1.0
        res = core.strength(case, mat, adjoint=True)
        if res.get("sf") is None:
            log(f"{it}: 解けない {res.get('reason')}")
            if prev is None:
                raise RuntimeError("出発形が解けない")
            psi = prev[0]
            dt *= 0.5
            pend = None
            continue
        vol = mat.sum() * case.fine.spacing ** 3
        jump = 2.0 if last else 1.5
        if prev is not None and res["top"] > max(jump * prev_top, (jump - 0.2) * goal):
            # 部材が切れて応力が跳ねた一歩は取り消す(跳ねた後は太らせても元の位相へ戻れず、安全率 0.9 に張り付いた)
            if last:
                log(f"{it}: vol={vol:8.0f} sf={res['sf']:.3f} 応力が跳ねた → この段を打ち切る")
                return prev[0], q
            dt *= 0.5
            p_psi, p_mat, p_V, p_near = prev
            psi = np.clip(np.where(p_near | p_mat, p_psi - dt * p_V, 1.0), -1.0, 1.0)
            psi[case.keep] = -1.0
            psi[~case.domain] = 1.0
            log(f"{it}: vol={vol:8.0f} sf={res['sf']:.3f} 応力が跳ねた → 取り消して dt={dt:.2f}")
            if UPDATE != "quant" and SLP["tr"]:
                SLP["cap"] = float(max(SLP["cap"] * 0.5, 0.01))
            pend = None
            continue
        if pend is not None and UPDATE != "quant":
            act_dT = res["top"] - pend[1]
            TRACE.append(dict(stage=case.factor, it=it, kind="pred_vs_actual", pred=pend[0], actual=act_dT, a=SLP["a"], b=SLP["b"],
                              cap=SLP["cap"]))
            hist.append((pend[2], pend[3], act_dT))
            if SLP["fit"]:
                SLP["a"], SLP["b"] = fit_ab(hist, SLP["a0"], SLP["b0"])
            if SLP["tr"]:
                ok_step = abs(act_dT - pend[0]) <= max(0.3 * abs(pend[4]), 0.5)
                SLP["cap"] = float(np.clip(SLP["cap"] * (1.3 if ok_step else 0.6), 0.01, 0.4))
            if SLP["kappa_adapt"] and abs(pend[0]) > 0.15:
                kappa = float(np.clip(0.5 * kappa + 0.5 * act_dT / pend[0], 0.3, 3.0)) if act_dT / pend[0] > 0 else kappa
            pend = None
        prev_top = res["top"]
        if calib is not None and it in calib[1]:
            # 1 mm の安全率は 0.667 mm より甘く、その比は題材と形で 0.86〜0.99 と変わる。一度 1/3 格子で測って、
            # 0.667 mm で 2.04 になるよう目標応力と持ち越しの下限を合わせ直す(それまでの最良は捨てる)
            c3 = calib[0]
            psi3 = resample(psi, 2, 3, c3.fine.shape, SHIFT, (0.0, 0.0, 0.0))
            psi3[c3.keep] = -1.0
            psi3[~c3.domain] = 1.0
            mat3, ok3 = project(c3, psi3, slack)
            r3 = core.strength(c3, mat3, want_field=False) if ok3 and not REPAIRED[0] else {}
            if r3.get("sf"):
                rho = float(np.clip(r3["sf"] / res["sf"], 0.7, 1.1))
                goal = GOAL * rho / 1.02
                sf_keep = SF_MIN * 1.02 / rho
                best = None
                log(f"{it}: 較正 1/3 格子 sf={r3['sf']:.3f} 比 {rho:.3f} → 目標 {goal:.2f} MPa、持ち越し {sf_keep:.3f}")
        if res["sf"] >= sf_keep and (best is None or vol < best[0]):
            best = (vol, psi.copy(), res["sf"])
        # 届かないときは、安全率に比例して太らせた体積の見積もりが最小の反復を選ぶ。安全率最大の反復は序盤の重い形に
        # なり、仕上げで薄くすると連結が切れた(path600 で 13,733 → 仕上げ 14,495 mm³)
        if best_any is None or vol * max(1.0, sf_keep / res["sf"]) < best_any[0] * max(1.0, sf_keep / best_any[2]):
            best_any = (vol, psi.copy(), res["sf"])
        neg = float(np.clip((1.15 * goal - res["top"]) / (0.3 * goal), 0.2, 1.0))
        G = res["sens"]
        known = np.isfinite(G)
        ind = ndimage.distance_transform_edt(~known, return_distances=False, return_indices=True)
        Gx = G[tuple(ind)]
        surf = known & ndimage.binary_dilation(~mat)
        if UPDATE == "quant":
            g_ref = max(float(np.quantile(G[surf], q)), 1e-3 * float(np.nanmax(G)))
            V = np.where(Gx >= g_ref, np.minimum(Gx / g_ref - 1.0, 1.5), np.maximum(Gx / g_ref - 1.0, -1.0) * neg)
            pr, nrem, nadd, R_, A_ = predict_step(case, mat, psi, Gx, V, res, dt, smooth)
            info = dict(q=q, g_ref=g_ref, pred=pr, rem=nrem, add=nadd, R=R_, A=A_)
            pend = (pr, res["top"], R_, A_, 0.0)
        else:
            goal_c = SLP["target"] if SLP["target"] is not None else case.allowable / sf_keep
            V, info = slp_velocity(case, mat, psi, Gx, surf, res, goal_c, dt, smooth, kappa)
            pend = (info["pred"], res["top"], info["R"], info["A"], info["need"])
        near = ndimage.distance_transform_edt(~mat) <= 3.0
        prev = (psi.copy(), mat, V, near)
        psi = np.where(near | mat, psi - dt * V, 1.0)
        psi = np.clip(ndimage.gaussian_filter(psi, smooth), -1.0, 1.0)
        psi[case.keep] = -1.0
        psi[~case.domain] = 1.0
        if UPDATE == "quant":
            q = float(np.clip(q + 0.12 * (goal - res["top"]) / goal, 0.02, QMAX))
        TRACE.append(dict(stage=case.factor, it=it, vol=float(vol), sf=float(res["sf"]), top=float(res["top"]), J=float(res["J"]),
                          dt=dt, **{k: (float(v) if not isinstance(v, int) else v) for k, v in info.items()}))
        log(f"{it}: vol={vol:8.0f} sf={res['sf']:.3f} top={res['top']:.2f} q={q:.2f} dt={dt:.2f} "
            f"t={time.time() - t0:.1f}s " + " ".join(f"{k}={v:.3g}" for k, v in info.items() if k not in ("q",)))
        dt = min(dt0, dt * 1.2)
    if last:
        return psi, q
    pick = best or best_any
    INFO[f"best{case.factor}"] = dict(vol=float(pick[0]), sf=float(pick[2]), feasible=best is not None, iters=len(TRACE))
    log(f"段の最良 vol={pick[0]:.0f} sf={pick[2]:.3f}" + ("" if best else f"(安全率 {sf_keep} に届かない)"))
    return pick[1], q


class Finisher:
    """一様オフセット off(psi − off < 0 が材料)を選ぶ。安全率は 1/3 格子(公式)と 0.5 mm 格子の両方で見る。"""

    def __init__(self, name, psi3, log):
        self.name, self.psi3, self.log = name, psi3, log
        self.c3 = judge.case_at(name, 3)
        self.small = name != "hanger90"
        self.cache = {}
        self.judged_cache = {}
        self.zone = None
        self._keep_near = None

    def keep_near(self):
        """保持ボディだけで要求の太さを割るなら、その周りの細さは利用者の形で直せないので修理・判定から外す。割らなければ空。"""
        if self._keep_near is None:
            from duocad.topopt import final_width
            # 保持ボディどうしは離れているので finalize(単一ソリッドを要求)を通さず、ボクセルの面のまま測る
            v, f = write_mesh(self.c3, self.c3.keep)
            kw = final_width.measure(v, f, spacing=float(self.c3.grid.spacing), required_mm=self.c3.min_width)
            thin = kw["status"] != "pass"
            self.log(f"  保持ボディだけの幅 {kw['min_width_mm']:.2f} mm({kw['status']})")
            self._keep_near = (ndimage.binary_dilation(self.c3.keep, iterations=4) if thin
                               else np.zeros_like(self.c3.keep))
        return self._keep_near

    def official(self, off):
        """1/3 格子で射影した材料の安全率(小さい題材では採点の公式格子と同じ)。"""
        if off not in self.cache:
            mat, ok = project(self.c3, self.shifted(off), 0.25)
            # 開きで切れて経路を足した形は、細くしたのに重くなり安全率も下がる(path600 で 11,719 → 12,883)。不合格扱い
            ok = ok and not REPAIRED[0]
            r = core.strength(self.c3, mat, want_field=False) if ok else {}
            vol = mat.sum() * self.c3.fine.spacing ** 3
            self.cache[off] = (r.get("sf"), vol, mat)
            self.log(f"  off={off:+.3f} vol={vol:8.0f} sf(1/3)={r.get('sf')}")
        return self.cache[off]

    def shifted(self, off):
        """オフセットした場。細くする向き(off<0)は、最小幅に近い部材(半径 r+1 の球が入らない所)の周りには掛けない
        (一様に細くすると最小幅の部材から先に開きで消え、ほかに余裕があっても連結が切れた。path600)。"""
        if off >= 0:
            return self.psi3 - off
        if self.zone is None:
            mat0, _ok = project(self.c3, self.psi3, 0.25)
            r_cells = 0.5 * self.c3.min_width / self.c3.fine.spacing
            thin = mat0 & ~lsopt.open_width(mat0, r_cells + 1.0, 0.25)
            self.zone = ndimage.binary_dilation(thin, iterations=2)
        return np.where(self.zone, self.psi3, self.psi3 - off)

    def reinforce(self, off, target, steps=3):
        """オフセット off の形の、応力の高い面(上位 4 mm² の値の 0.85 倍以上)の周り 2 セルだけを材料にする。
        target に届いたらその鍵を返す。オフセットを足すと穴が閉じて空洞埋めが一気に埋める段差があり、
        目標の 1.5% 手前の形が +0.004 で 5% 重くなった(dilution120)ので、足す所を局所に限る。"""
        sf, _vol, mat = self.cache[off]
        psi = self.shifted(off)
        for k in range(steps):
            r = core.strength(self.c3, mat, want_field=True)
            if r.get("sf") is None:
                return None
            hot = np.nan_to_num(r["drive"], nan=0.0) >= 0.85 * r["top"]
            zone = (ndimage.distance_transform_edt(~hot) <= 2.0) & self.c3.domain
            psi = np.where(zone, np.minimum(psi, -0.3), psi)
            mat, ok = project(self.c3, psi, 0.25)
            if not ok or REPAIRED[0]:
                return None
            r = core.strength(self.c3, mat, want_field=False)
            key = ("r", off, k)
            vol = mat.sum() * self.c3.fine.spacing ** 3
            self.cache[key] = (r.get("sf"), vol, mat)
            self.log(f"  {label(key)} vol={vol:8.0f} sf(1/3)={r.get('sf')}")
            if r.get("sf") is not None and r["sf"] >= target:
                return key
        return None

    def judged(self, off):
        """メッシュにして採点と同じ占有化で測る。戻り値 (合格, 公式の安全率, 細かい格子の安全率, v, f)。

        先に採点と同じ標本格子で最小幅を測り、細い点があれば周りを太らせてメッシュを作り直す(最大 5 回)。
        射影の格子(1/3)の太さの判定だけでは、採点の標本(hanger で 0.99 mm)で 2.84 mm と出る所が残った。
        """
        if off in self.judged_cache:
            return self.judged_cache[off]
        sf3, _vol, mat = self.official(off)
        from duocad.topopt import final_width
        h = float(self.c3.grid.spacing)
        req = self.c3.min_width
        for _rep in range(6):
            v, f = write_mesh(self.c3, mat)
            vf, ff = judge.finalized(self.name, v, f)
            width = final_width.measure(vf, ff, spacing=h, required_mm=req)
            width["status_mine"] = width["status"]
            if width["status"] == "pass" or _rep == 5:
                break
            sg = final_width._sampling_grid(vf, h, final_width.MAX_SAMPLES)
            soup = voxelize.TriangleSoup(positions=vf, triangles=ff, face_index=np.zeros(len(ff), dtype=np.int64))
            inside = voxelize.occupancy(soup, sg, allow_empty=True)[0]
            pts, w = thin_points(inside, (req - sg.spacing) / sg.spacing)
            if not len(pts):
                break
            xyz = np.asarray(sg.origin) + (pts + 0.5) * sg.spacing
            ijk = np.clip(np.floor((xyz - np.asarray(self.c3.fine.origin)) / self.c3.fine.spacing).astype(int),
                          0, np.asarray(self.c3.fine.shape) - 1)
            # hanger のボスの縁は穴・通り道・壁に挟まれた厚さ 5 mm で材料を足せる所が無い。環の周りまで太らせると
            # 8 万 mm³ 増えてもなお合格しなかった
            mine = ~self.keep_near()[tuple(ijk.T)]
            pts, w, ijk = pts[mine], w[mine], ijk[mine]
            if not len(pts):
                width["status_mine"] = "pass"
                break
            rad = (req - 0.5 * w * sg.spacing) / self.c3.fine.spacing + 0.5  # 片側だけで要求の太さにする半径
            radius = np.full(mat.shape, -1.0)
            np.maximum.at(radius, tuple(ijk.T), rad)
            dist, ind = ndimage.distance_transform_edt(radius < 0, return_indices=True)
            mat = mat | ((dist <= radius[tuple(ind)]) & self.c3.domain)
            self.log(f"  {label(off)} 幅 {width['min_width_mm']:.2f} mm → 細い {len(pts)} 点の周りを太らせる")
        if mat is not self.cache[off][2]:
            r = core.strength(self.c3, mat, want_field=False)
            sf3 = r.get("sf")
            self.cache[off] = (sf3, mat.sum() * self.c3.fine.spacing ** 3, mat)
        if self.small:
            # 公式格子はメッシュの占有化が mat と一致する(mesh_from_field の契約)ので解き直さない。最後に一度だけ確かめる
            sf_o = sf3
            sf_f = judge.sf_at(self.name, 4, vf, ff)
        else:
            # 採点の格子は採点時の空きメモリで決まる。予測した分割数と 1 段粗い分割数の両方で測り、悪い方を細の欄に置く
            k, _pen = judge.score_factor(self.name, vf, float(mat.sum() * self.c3.fine.spacing ** 3))
            h = float(self.c3.grid.spacing)
            sfs = {}
            # 分割数 5 以上の解析は重い(37 万要素)。粗い格子ほど割り増し後の安全率は低く出る(1/4 で 3.30、1/5 で 3.53)ので、
            # 1/4 で通れば 1/5 も通るとみなす
            for kk in sorted({min(k, 4), max(2, min(k, 4) - 1)} if k <= 3 else {4}):
                sfs[kk] = judge.sf_at(self.name, kk, vf, ff, penalty=final_check.coarse_penalty(h / kk))
            sf_o = sfs[min(k, 4)]
            sf_f = min((v for v in sfs.values() if v is not None), default=None)
            self.log(f"  採点の格子 1/{k}(空き {final_check._available_memory_bytes() / 1e9:.1f} GB)、割り増し込み {sfs}")
        ok = (sf_o is not None and sf_f is not None and sf_o >= SF_MIN and sf_f >= SF_MIN
              and width["status_mine"] == "pass")
        self.log(f"  判定 {label(off)} 幅={width['min_width_mm']:.2f}({width['status']}、足した材料は "
                 f"{width['status_mine']}) 公式={sf_o} 細={sf_f} → {'合格' if ok else '不合格'}")
        self.judged_cache[off] = (ok, sf_o, sf_f, v, f)
        return self.judged_cache[off]

    def secant(self, target, tol=0.02, max_evals=6):
        """1/3 格子の安全率が [target, target·(1+tol)] に入るオフセットを割線法で探す。戻り値は target 以上で
        体積が最小のオフセット(無ければ None)。安全率はオフセットに単調でない(1% 前後で揺れる)ので細かくは詰めない。"""
        pts = sorted(((o, c[0] or 0.0) for o, c in self.cache.items()), key=lambda t: t[0])
        off = min((o for o, sf in pts if sf >= target), default=None)
        if off is None:
            off = max((o for o, _sf in pts), default=0.0)
        for _ in range(max_evals):
            sf = self.official(off)[0]
            if sf is not None and target <= sf <= target * (1 + tol):
                break
            # 解けない(連結が切れる)オフセットは安全率 0 として扱う
            pts = sorted(((o, c[0] or 0.0) for o, c in self.cache.items()), key=lambda t: t[0])
            below = [(o, v) for o, v in pts if v < target]
            above = [(o, v) for o, v in pts if v >= target]
            if below and above:
                (o1, s1), (o2, s2) = max(below, key=lambda t: t[0]), min(above, key=lambda t: t[0])
                nxt = o1 + (target - s1) * (o2 - o1) / (s2 - s1) if o2 > o1 and s2 > s1 else 0.5 * (o1 + o2)
                nxt = min(max(nxt, o1 + 0.2 * (o2 - o1)), o2 - 0.2 * (o2 - o1))
            elif len(above) >= 2 or len(below) >= 2:
                # 片側しか無い: 端の 2 点で外挿する(歩幅 0.05〜0.4)
                side = above if above else below
                (o1, s1), (o2, s2) = (side[0], side[1]) if above else (side[-2], side[-1])
                step = (target - s2) * (o2 - o1) / (s2 - s1) if s2 != s1 and (s2 - s1) * (o2 - o1) > 0 else 0.0
                lim = -1.0 if above else 1.0
                nxt = o2 + lim * min(max(abs(step), 0.05), 0.4)
                if above:
                    nxt = o1 + lim * min(max(abs((target - s1) * (o2 - o1) / (s2 - s1)) if s2 != s1 else 0.1, 0.05), 0.4)
            elif above:
                nxt = min(o for o, _v in above) - 0.1
            elif below:
                nxt = max(o for o, _v in below) + 0.1
            else:  # 1 つも解けていない(連結が切れる)
                nxt = off + 0.15
            off = round(float(nxt), 4)
            if min(abs(off - o) for o in self.cache) < 0.003 or abs(off) > 1.0:
                break
        ok = [(c[1], o) for o, c in self.cache.items() if c[0] is not None and c[0] >= target]
        return min(ok)[1] if ok else None

    def run(self):
        target = SF_MIN * 1.01
        if not self.small:  # 1/3 格子(割り増しなし)で探すので、採点の割り増しの分を最初から見込む
            target *= final_check.coarse_penalty(float(self.c3.grid.spacing) / 3)
        best = None
        for _round in range(3):
            off = self.secant(target)
            if off is None:
                self.log("仕上げ: 1/3 格子で安全率に届かない")
                break
            if off in self.judged_cache:
                break
            if best is not None and self.cache[off][1] > 0.995 * best[0]:
                break  # 合格した形より 0.5% も軽くならないなら測らない
            ok, sf_o, sf_f, v, f = self.judged(off)
            if ok and (best is None or self.cache[off][1] < best[0]):
                best = (self.cache[off][1], off, v, f)
            if sf_o is None or sf_f is None:
                break
            worst = min(sf_o, sf_f)
            if ok and worst < SF_MIN * 1.02:
                break
            # 判定の悪い方が 2.0 にちょうど乗るよう、1/3 格子の目標を比で動かす
            target = max(SF_MIN, self.cache[off][0] * SF_MIN / worst * (1.005 if ok else 1.01))
        # 目標の 9 割以上に届いていて、合格した形より 1.5% 以上軽い形は、高応力の所だけ足して試す
        near = [(c[1], o) for o, c in self.cache.items() if not isinstance(o, tuple) and c[0] is not None
                and 0.9 * target <= c[0] < target and (best is None or c[1] < 0.985 * best[0])]
        if near:
            key = self.reinforce(min(near)[1], target)
            if key is not None and (best is None or self.cache[key][1] < 0.995 * best[0]):
                ok, _so, _sf, v, f = self.judged(key)
                if ok:
                    best = (self.cache[key][1], key, v, f)
        if best is None:
            return None
        vol, off, v, f = best
        if self.small:
            vf, ff = judge.finalized(self.name, v, f)
            occ = judge.occupy(self.name, 3, vf, ff)
            same = occ.shape == self.cache[off][2].shape and bool((occ == self.cache[off][2]).all())
            if not same:
                sf_o = judge.sf_at(self.name, 3, vf, ff, mat=occ)
                self.log(f"仕上げ: 占有化が射影と違う → 公式格子で測り直し {sf_o}")
                if sf_o is None or sf_o < SF_MIN:
                    return None
        self.log(f"仕上げ: {label(off)} 材料 {vol:.0f} mm³")
        INFO["final_vol"] = float(vol)
        INFO["finisher"] = [(label(o), None if c[0] is None else float(c[0]), float(c[1])) for o, c in self.cache.items()]
        return v, f


    def fallback(self):
        """合格が無いとき、1/3 格子で安全率が最も高かった形(参考)。"""
        cands = [k for k, c in self.cache.items() if c[0] is not None]
        if not cands:
            return None
        key = max(cands, key=lambda k: self.cache[k][0])
        if isinstance(key, tuple):
            v, f = write_mesh(self.c3, self.cache[key][2])
        else:
            _ok, _o, _f, v, f = self.judged(key)
        self.log(f"不合格の参考: {label(key)} 材料 {self.cache[key][1]:.0f} mm³ 安全率(1/3) {self.cache[key][0]:.3f}")
        return v, f


def label(key):
    return f"off={key:+.3f}" if not isinstance(key, tuple) else f"off={key[1]:+.3f}+補強{key[2] + 1}"


def write_mesh(c3, mat):
    """材料マスクの符号付き距離を軽く平滑化して切る(lsopt.write_mesh と同じ)。保持・置けない所の面から離す偏りを足す。

    保持ボディ・除外の平面が格子の境に乗ると、メッシュの面がそれと 0.01 mm 以内の同じ面になり、finalize の集合演算で
    細い破片ができて float32 の検査(潰れた三角形・自己交差)に落ちた(dilution120、hanger)。保持のセルは値を下げて面を
    外へ(約 0.25 mm)、置けない所のセルは値を上げて面を手前へ(約 0.1 mm)ずらす。セル中心の符号は変えない。
    """
    sdf = (ndimage.distance_transform_edt(~mat) - 0.5) - (ndimage.distance_transform_edt(mat) - 0.5)
    sdf = np.where(mat, -np.maximum(-sdf, 0.5), np.maximum(sdf, 0.5))
    field = ndimage.gaussian_filter(sdf, 0.8)
    field = np.where(c3.keep, field - 0.6, np.where(~c3.domain, field + 0.2, field))
    return core.mesh_from_field(c3, field, mat)


def resample(psi, a, b, shape, sa=(0.0, 0.0, 0.0), sb=(0.0, 0.0, 0.0)):
    """探索格子の 1/a 格子の場を 1/b 格子へ(セル中心 (i+0.5)/a = (j+0.5)/b、線形補間)。
    sa・sb は両格子の原点の移動量(それぞれの細格子セルの個数)。"""
    coords = [(np.arange(n) + 0.5 + sb[k]) * a / b - 0.5 - sa[k] for k, n in enumerate(shape)]
    g = np.meshgrid(*coords, indexing="ij")
    return ndimage.map_coordinates(psi, g, order=1, mode="nearest")


def main() -> None:
    global UPDATE, QMAX, SHIFT, GOAL
    ap = argparse.ArgumentParser()
    ap.add_argument("case")
    ap.add_argument("--update", default="quant", choices=("quant", "slp"))
    ap.add_argument("--iters1", type=int, default=12, help="2 mm 格子(探索格子)の反復数")
    ap.add_argument("--iters", type=int, default=25, help="1 mm 格子の反復数")
    ap.add_argument("--iters3", type=int, default=0, help="0.667 mm 格子の反復数(0 なら 2回目と同じく仕上げだけ)")
    ap.add_argument("--keep", type=float, default=2.2, help="1 mm 段で持ち越す最良の安全率の下限")
    ap.add_argument("--goal2", type=float, default=20.0, help="quant の目標応力 MPa(上位 4 mm² の値)")
    ap.add_argument("--goalx", type=float, default=1.0, help="目標応力の倍率(quant は goal×、slp は allowable/keep ×)")
    ap.add_argument("--dt", type=float, default=0.3, help="ψ の更新の刻み幅(信頼領域)")
    ap.add_argument("--pnorm", type=float, default=8.0)
    ap.add_argument("--qmax", type=float, default=0.8, help="quant: 分位 q の上限")
    ap.add_argument("--relax", type=float, default=1.0, help="slp: 目標との差を 1 歩で埋める割合")
    ap.add_argument("--kappa-adapt", action="store_true", help="slp: 予測と実測の比で予測を補正する")
    ap.add_argument("--slp-a", type=float, default=1.0, help="slp: 外れるセルの D の倍率(有限差分では 2.4 倍)")
    ap.add_argument("--slp-b", type=float, default=1.0, help="slp: 足されるセルの D の倍率(有限差分では 0.1〜0.2 倍)")
    ap.add_argument("--slp-cap", type=float, default=None, help="slp: 入れ替わるセル数の上限(表面セル数の倍率)")
    ap.add_argument("--slp-fit", action="store_true", help="slp: a・b を歩ごとの実測から当てはめ直す(事前値は --slp-a/--slp-b)")
    ap.add_argument("--slp-tr", action="store_true", help="slp: 上限 cap を予測と実測の合い具合で増減する(初期値 --slp-cap)")
    ap.add_argument("--calib-its", type=int, nargs="*", default=None,
                    help="1 mm 段のこれらの反復で 0.667 mm の安全率を測り、目標応力と持ち越しの下限を合わせ直す(2回目の --calib の複数回版)")
    ap.add_argument("--shift", type=float, nargs=3, default=(0.0, 0.0, 0.0), help="探索の段の格子の原点の移動(セル)")
    ap.add_argument("--from-psi2", default=None, help="保存した 1 mm の場から仕上げだけ行う(試験用)")
    ap.add_argument("--search-only", action="store_true", help="1 mm 段までで止める(仕上げ・採点をしない。開発用)")
    ap.add_argument("--out", default=None, help="出力先(既定 out/<case>.npz)")
    args = ap.parse_args()
    UPDATE, QMAX, SHIFT = args.update, args.qmax, tuple(args.shift)
    core.PNORM = args.pnorm
    SLP.update(relax=args.relax, kappa_adapt=args.kappa_adapt, a=args.slp_a, b=args.slp_b, a0=args.slp_a, b0=args.slp_b, cap=args.slp_cap,
               cap0=args.slp_cap, fit=args.slp_fit, tr=args.slp_tr)
    OUT.mkdir(exist_ok=True)
    SUB.mkdir(exist_ok=True)
    tag = args.case if args.out is None else Path(args.out).stem
    logf = open(OUT / f"{tag}.log", "w", encoding="utf-8")
    t_start = time.time()

    def log(s):
        line = f"[{time.time() - t_start:6.1f}s] {s}"
        print(line, flush=True)
        logf.write(line + "\n")
        logf.flush()

    log(f"== {args.case} {vars(args)}")
    gx = args.goalx
    _q = 0.3
    if args.from_psi2:
        psi = np.load(args.from_psi2)
    else:
        c1 = judge.case_at(args.case, 1, shift=SHIFT)
        psi = lsopt.init_psi(lsopt.hull_mask(c1), 1.0)
        psi, q = evolve(c1, psi, args.iters1, log, last=True, goal=GOAL * gx, dt=args.dt)
        np.save(OUT / f"{tag}_psi1.npy", psi)
        c2 = judge.case_at(args.case, 2, shift=SHIFT)
        psi = resample(psi, 1, 2, c2.fine.shape, SHIFT, SHIFT)
        psi[c2.keep] = -1.0
        psi[~c2.domain] = 1.0
        calib = (judge.case_at(args.case, 3), tuple(args.calib_its)) if args.calib_its else None
        psi, _q = evolve(c2, psi, args.iters, log, q=q, sf_keep=args.keep, goal=args.goal2 * gx, dt=args.dt, calib=calib)
        np.save(OUT / f"{tag}_psi2.npy", psi)
        c2 = None
    c3 = judge.case_at(args.case, 3)
    src_shift = SHIFT if not args.from_psi2 else (0.0, 0.0, 0.0)
    psi3 = resample(psi, 2, 3, c3.fine.shape, src_shift, (0.0, 0.0, 0.0))
    psi3[c3.keep] = -1.0
    psi3[~c3.domain] = 1.0
    if args.iters3 > 0:
        # 採点の格子(0.667 mm)でも更新を続ける(安全率の目標は仕上げの目標 2.04 と同じ)。1 mm の安全率との食い違いを仕上げの一様な足しで
        # 埋める代わりに、更新が直接見る
        psi3, _q3 = evolve(c3, psi3, args.iters3, log, q=_q, sf_keep=SF_MIN * 1.02, goal=args.goal2 * gx * 0.98, dt=args.dt)
        np.save(OUT / f"{tag}_psi3.npy", psi3)
    if args.search_only:
        (OUT / f"{tag}_trace.json").write_text(json.dumps(TRACE, default=str), encoding="utf-8")
        (OUT / f"{tag}_search.json").write_text(json.dumps(dict(seconds=round(time.time() - t_start, 1), args=vars(args), info=INFO),
                                                          ensure_ascii=False, default=str), encoding="utf-8")
        return
    t_search = time.time() - t_start
    fin = Finisher(args.case, psi3, log)
    got = fin.run()
    passed = got is not None
    if not passed:
        log("不合格: 安全率 2 の形が作れない")
        got = fin.fallback()
    seconds = time.time() - t_start
    if got is None:
        return
    v, f = got
    out = Path(args.out) if args.out else SUB / f"{args.case}.npz"
    np.savez(out, vertices=v, faces=f)
    log(f"完了 {seconds:.0f}s → {out}" + ("" if passed else "(不合格の参考)"))
    (OUT / f"{tag}_time.json").write_text(json.dumps(dict(seconds=round(seconds, 1), search_seconds=round(t_search, 1), passed=passed,
                                                         args=vars(args), info=INFO), ensure_ascii=False, default=str),
                                          encoding="utf-8")
    (OUT / f"{tag}_trace.json").write_text(json.dumps(TRACE, default=str), encoding="utf-8")


if __name__ == "__main__":
    main()

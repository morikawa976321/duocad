"""run2d.py(lsc3)の写し(12/19、改善ループの lsc4)。lsc3 は最適化中の射影まで開きを強めたので、r34・m11 で最適化が
安全率に届かなくなった。lsc4 は最適化中の射影を run2c と同じに戻し、開き直しを仕上げ(オフセット探索・補強・幅の修理)
だけに掛ける。開き直しで保持どうしが切れたら開く前の形を使う。以下は元の説明。

2回目の実行口: 5 条件を同じ既定値で解いて submissions2/<case>.npz を書く。

    .venv/Scripts/python.exe ls/run2.py <case> [--iters 40]

1. 1 mm 格子(探索格子の 1/2)で、反応拡散型レベルセットを随伴感度で動かす(lsopt の射影と速度を使う)。
   線形解法は PARDISO(1 回分解して順問題と随伴を後退代入)。
2. 安全率 keep 以上で体積が最小だった場を 1/3 格子へ上げ、一様オフセットを 1/3 格子の安全率で探す。
3. 候補をメッシュにして採点と同じ占有化で 0.5 mm 格子でも測り、両方 2.0 以上・最小幅 pass の最軽量を出す。
"""
from __future__ import annotations

import argparse
import math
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
import tiltlib  # noqa: E402
from duocad.topopt import final_check, finalize, voxelize  # noqa: E402

ROOT = Path(__file__).resolve().parents[1] / "out_ls"
OUT = ROOT / "ls_out2"
SUB = ROOT / "submissions2"
GOAL = 20.0
REINIT = __import__("os").environ.get("LS_REINIT", "1") == "1"  # 試験用の切り替え
SF_MIN = 2.0


REPAIRED = [False]  # 直前の project が経路を足したか(仕上げは足した形を使わない)


def project(case, psi, slack=0.25, keep_seeds=False, final=False):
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
    if final:
        # 太らせは細い点を消さずに新しく作る(r33 でボクセルの細い点が 26→253 と増えた)ので、仕上げではもう一度開く
        mat = reopen(case, mat, r_cells, slack)
    lab, _n = ndimage.label(mat)
    ids = np.unique(lab[keep])
    ids = ids[ids > 0]
    return np.isin(lab, ids), len(ids) == 1


def reopen(case, mat, r_cells, slack=0.25):
    """開き直した形。開きで保持どうしの連結が減ったら(部材が切れたら)開く前の形を返す。"""
    def parts(m):
        lab, _n = ndimage.label(m)
        ids = np.unique(lab[case.keep])
        return int((ids > 0).sum())
    m2 = ndimage.binary_fill_holes(lsopt.open_width(mat, r_cells, slack) | case.keep) & case.domain
    return m2 if parts(m2) <= parts(mat) else mat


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


def evolve(case, psi, iters, log, q=0.3, dt=0.3, smooth=0.7, slack=0.25, sf_keep=2.2, goal=GOAL, last=False,
           calib=None):
    """随伴感度の速度で psi を動かす。戻り値 (psi, q)。psi は安全率 sf_keep 以上で体積が最小の反復のもの
    (無ければ安全率最大)。last(粗い格子の前段)なら、最初に応力が跳ねた所で打ち切り、最後に受け入れた場を返す
    (粗い格子では内部の psi が 0 付近に溜まり、一度に大きく抜けて部材が消える。hanger で 36 万 → 11 万 mm³)。"""
    r_cells = 0.5 * case.min_width / case.fine.spacing
    best, best_any = None, None
    prev = None
    prev_top = None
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
            continue
        prev_top = res["top"]
        if calib is not None and it == calib[1]:
            # 1 mm の安全率は 0.667 mm より甘く、その比は題材と形で 0.86〜0.99 と変わる。一度 1/3 格子で測って、
            # 0.667 mm で 2.04 になるよう目標応力と持ち越しの下限を合わせ直す(それまでの最良は捨てる)
            c3 = calib[0]
            psi3 = resample(psi, 2, 3, c3.fine.shape)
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
        g_ref = max(float(np.quantile(G[surf], q)), 1e-3 * float(np.nanmax(G)))
        V = np.where(Gx >= g_ref, np.minimum(Gx / g_ref - 1.0, 1.5), np.maximum(Gx / g_ref - 1.0, -1.0) * neg)
        near = ndimage.distance_transform_edt(~mat) <= 3.0
        prev = (psi.copy(), mat, V, near)
        psi = np.where(near | mat, psi - dt * V, 1.0)
        psi = np.clip(ndimage.gaussian_filter(psi, smooth), -1.0, 1.0)
        psi[case.keep] = -1.0
        psi[~case.domain] = 1.0
        q = float(np.clip(q + 0.12 * (goal - res["top"]) / goal, 0.02, 0.8))
        log(f"{it}: vol={vol:8.0f} sf={res['sf']:.3f} top={res['top']:.2f} q={q:.2f} dt={dt:.2f} "
            f"t={time.time() - t0:.1f}s")
        dt = min(dt0, dt * 1.2)
    if last:
        return psi, q
    pick = best or best_any
    log(f"段の最良 vol={pick[0]:.0f} sf={pick[2]:.3f}" + ("" if best else f"(安全率 {sf_keep} に届かない)"))
    return pick[1], q


class Finisher:
    """一様オフセット off(psi − off < 0 が材料)を選ぶ。安全率は 1/3 格子(公式)と 0.5 mm 格子の両方で見る。"""

    def __init__(self, name, psi3, log):
        self.name, self.psi3, self.log = name, psi3, log
        self.c3 = judge.case_at(name, 3)
        self.small = not name.startswith("hanger")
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
            mat, ok = project(self.c3, self.shifted(off), 0.25, final=True)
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
            mat, ok = project(self.c3, psi, 0.25, final=True)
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
            mat = ndimage.binary_fill_holes(mat) & self.c3.domain   # run2c: 球を足した後も空洞を埋める
            mat = reopen(self.c3, mat, 0.5 * req / self.c3.fine.spacing)   # 足した球の縁のヒレも開きで落とす
            self.log(f"  {label(off)} 幅 {width['min_width_mm']:.2f} mm → 細い {len(pts)} 点の周りを太らせる")
        if mat is not self.cache[off][2]:
            r = core.strength(self.c3, mat, want_field=False)
            sf3 = r.get("sf")
            self.cache[off] = (sf3, mat.sum() * self.c3.fine.spacing ** 3, mat)
        if self.small:
            # 公式格子はメッシュの占有化が mat と一致する(mesh_from_field の契約)ので解き直さない。最後に一度だけ確かめる
            h = float(self.c3.grid.spacing)   # run2c: 3・4 の決め打ちをやめ、採点(final_check / score2)と同じ分割数にする
            fo, fi = math.ceil(h / .67 - 1e-9), math.ceil(h / .5 - 1e-9)
            sf_o = sf3 if fo == 3 else judge.sf_at(self.name, fo, vf, ff)
            sf_f = sf_o if fi == fo else judge.sf_at(self.name, fi, vf, ff)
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
        cav = bool(finalize.final_mesh_checks(vf, ff)["cavities"])   # run2c: 採点と同じ空洞の判定
        ok = (sf_o is not None and sf_f is not None and sf_o >= SF_MIN and sf_f >= SF_MIN
              and width["status_mine"] == "pass" and not cav)
        if cav:
            self.log("  閉じた空洞あり → 不合格")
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


def resample(psi, a, b, shape):
    """探索格子の 1/a 格子の場を 1/b 格子へ(セル中心 (i+0.5)/a = (j+0.5)/b、線形補間)。"""
    coords = [(np.arange(n) + 0.5) * a / b - 0.5 for n in shape]
    g = np.meshgrid(*coords, indexing="ij")
    return ndimage.map_coordinates(psi, g, order=1, mode="nearest")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("case")
    ap.add_argument("--iters1", type=int, default=12, help="2 mm 格子(探索格子)の反復数")
    ap.add_argument("--iters", type=int, default=25, help="1 mm 格子の反復数")
    ap.add_argument("--keep", type=float, default=2.2, help="1 mm 段で持ち越す最良の安全率の下限")
    ap.add_argument("--goal2", type=float, default=GOAL, help="2 mm・1 mm 段の目標応力 MPa(上位 4 mm² の値)")
    # 較正は dilution300 で段の形を 21,158 mm³ まで太らせ、仕上げで薄くできず 2 万台に留まった(較正なしで 15,799)
    ap.add_argument("--calib", action="store_true", help="1 mm 段の途中で 1/3 格子の安全率に合わせて目標を直す(既定は切)")
    ap.add_argument("--from-psi2", default=None, help="保存した 1 mm の場から仕上げだけ行う(試験用)")
    ap.add_argument("--out", default=None, help="出力先(既定 submissions2/<case>.npz)")
    ap.add_argument("--alpha", type=float, default=0.0, help="荷重の傾き円錐の半角 [度](tilt 担当)。0 は元のまま")
    ap.add_argument("--sf", type=float, default=2.0, help="目標安全率(円錐の最悪方向で)")
    ap.add_argument("--ring-step", type=float, default=5.0)
    ap.add_argument("--n-az", type=int, default=8)
    args = ap.parse_args()
    global SF_MIN
    SF_MIN = args.sf
    core.set_cone(args.alpha, args.ring_step, args.n_az)
    if args.goal2 == GOAL:
        args.goal2 = 40.0 / args.sf  # 許容 40 MPa
    if args.keep == 2.2:
        args.keep = 1.1 * args.sf
    OUT.mkdir(parents=True, exist_ok=True)
    SUB.mkdir(parents=True, exist_ok=True)
    tag = args.case if args.out is None else Path(args.out).stem
    logf = open(OUT / f"{tag}.log", "w", encoding="utf-8")
    t_start = time.time()

    def log(s):
        line = f"[{time.time() - t_start:6.1f}s] {s}"
        print(line, flush=True)
        logf.write(line + "\n")
        logf.flush()

    log(f"== {args.case} {vars(args)}")
    if args.from_psi2:
        psi = np.load(args.from_psi2)
    else:
        c1 = judge.case_at(args.case, 1)
        psi = lsopt.init_psi(lsopt.hull_mask(c1), 1.0)
        psi, q = evolve(c1, psi, args.iters1, log, last=True, goal=args.goal2)
        c2 = judge.case_at(args.case, 2)
        psi = resample(psi, 1, 2, c2.fine.shape)
        psi[c2.keep] = -1.0
        psi[~c2.domain] = 1.0
        psi, _q = evolve(c2, psi, args.iters, log, q=q, sf_keep=args.keep, goal=args.goal2,
                         calib=(judge.case_at(args.case, 3), args.iters * 2 // 5) if args.calib else None)
        np.save(OUT / f"{tag}_psi2.npy", psi)
    c3 = judge.case_at(args.case, 3)
    psi3 = resample(psi, 2, 3, c3.fine.shape)
    psi3[c3.keep] = -1.0
    psi3[~c3.domain] = 1.0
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
    (OUT / f"{tag}_time.json").write_text(json.dumps({"seconds": round(seconds, 1), "passed": passed,
                                                                "peak_mem_gb": round(tiltlib.peak_mem_gb(), 2)}),
                                                encoding="utf-8")


if __name__ == "__main__":
    main()

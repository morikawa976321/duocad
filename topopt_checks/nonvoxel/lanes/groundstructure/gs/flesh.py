"""LP が選んだ棒を 3D に肉付けし、採点と同じ細格子 FEM で棒ごとの太さを合わせる。

形: 棒 = 両端で半径が違う丸棒(端の半径を線形補間した距離場)。棒どうしは多項式 smin でなめらかに合併し、
保持ソリッドとも smin で合併して付け根にフィレットを付ける(2節の案Aが付け根の応力で落ちた対策)。
材料は細格子のセル中心で場が負のところ。閉じた空洞は埋め、保持につながらない塊は捨てる(案Aの空洞の対策)。
"""
from __future__ import annotations

import math

import numpy as np
from scipy import ndimage

from common import Case, TARGET_SF, final_check, strength


def smin(a, b, k):
    if k <= 0:
        return np.minimum(a, b)
    h = np.maximum(k - np.abs(a - b), 0.0) / k
    return np.minimum(a, b) - h * h * k * 0.25


class Flesh:
    def __init__(self, case: Case, hole_cap_mm: float = 3.0):
        self.case = case
        hf = case.fine.spacing
        keep = case.keep_f
        self.keep_sdf = (ndimage.distance_transform_edt(~keep) - ndimage.distance_transform_edt(keep)) * hf
        self.keep_sdf += np.where(keep, 0.5 * hf, -0.5 * hf)
        lab, n = ndimage.label(keep)
        forbid = np.zeros_like(keep)
        for sl in ndimage.find_objects(lab):
            box = np.zeros_like(keep)
            box[sl] = True
            forbid |= box
        # 保持ボディの外接箱の中の穴(拘束のボルト穴など)を、軸に沿って 2 mm ずらした範囲まで延ばす(穴の口の先の柱)。
        # 外接箱だけだと穴の口をフィレットの薄い膜がふさぎ、採点の最小幅が 1.3 mm になった(dilution、穴の縁)。
        # 全方向に膨らませると、底面に付く棒が穴の周りで切られて切り欠きになり、太らせても安全率が 1.8 で止まった。
        hole = forbid & ~keep
        ext = hole.copy()
        for ax in range(3):
            for k in range(1, 4):
                ext |= np.roll(hole, k, axis=ax) | np.roll(hole, -k, axis=ax)
        # 穴の口の先(外接箱の外)は横にも 3 mm(ユークリッド距離)広げる。拘束された穴の壁が終わる縁は応力が発散し、
        # そこへ底面から付く棒は太らせても安全率が上がらなかった(dilution300、山は穴の縁の 1.7 mm 外、z=-0.3)。
        cap = ext & ~forbid
        near_cap = ndimage.distance_transform_edt(~cap) * hf <= hole_cap_mm if hole_cap_mm > 0 else cap
        self.forbid = (ext | near_cap) & ~keep
        self.hole_cap_mm = hole_cap_mm
        self.keep_lab, self.n_keep = lab, n
        self.c = case.centers()
        self.open = True

    def field(self, P0, P1, R0, R1, k_blend):
        shape = self.case.fine.shape
        hf = self.case.fine.spacing
        F = np.full(shape, 1e3)
        best = np.full(shape, 1e3)
        owner = -np.ones(shape, np.int32)
        tpar = np.zeros(shape, np.float32)
        origin = np.asarray(self.case.fine.origin)
        for i in range(len(P0)):
            p0, p1, r0, r1 = P0[i], P1[i], R0[i], R1[i]
            pad = max(r0, r1) + k_blend + 4.0  # 保持とのフィレットまで所有者を付ける
            lo = np.floor((np.minimum(p0, p1) - pad - origin) / hf).astype(int)
            hi = np.ceil((np.maximum(p0, p1) + pad - origin) / hf).astype(int) + 1
            lo, hi = np.clip(lo, 0, shape), np.clip(hi, 0, shape)
            if np.any(hi <= lo):
                continue
            X, Y, Z = np.meshgrid(self.c[0][lo[0]:hi[0]], self.c[1][lo[1]:hi[1]], self.c[2][lo[2]:hi[2]], indexing="ij")
            d = p1 - p0
            dd = float(d @ d)
            t = np.clip(((X - p0[0]) * d[0] + (Y - p0[1]) * d[1] + (Z - p0[2]) * d[2]) / dd, 0.0, 1.0)
            dist = np.sqrt((X - p0[0] - t * d[0]) ** 2 + (Y - p0[1] - t * d[1]) ** 2 + (Z - p0[2] - t * d[2]) ** 2)
            s = dist - (r0 + t * (r1 - r0))
            sl = (slice(lo[0], hi[0]), slice(lo[1], hi[1]), slice(lo[2], hi[2]))
            win = s < best[sl]
            best[sl] = np.where(win, s, best[sl])
            owner[sl] = np.where(win, i, owner[sl])
            tpar[sl] = np.where(win, t, tpar[sl])
            F[sl] = smin(F[sl], s, k_blend)
        return F, owner, tpar

    def material(self, G):
        case = self.case
        m = (G < 0) & case.allowed_f & ~self.forbid
        m |= case.keep_f
        lab, n = ndimage.label(m)
        hit = np.unique(lab[case.keep_f])
        m = np.isin(lab, hit[hit > 0])
        m = ndimage.binary_fill_holes(m)
        m &= ~self.forbid | case.keep_f
        return m

    def opened(self, G, m):
        """半径 rho の球による opening を距離場で取り、G と交わす。smin のフィレットが棒どうし・棒と保持の面の
        あいだに張る薄い膜(採点の最小幅を割る)を消す。凹の隅(フィレットそのもの)は opening で残る。"""
        hf = self.case.fine.spacing
        rho = 0.95 * self.case.min_width / 2
        eroded = ndimage.distance_transform_edt(m) * hf > rho
        d_er = ndimage.distance_transform_edt(~eroded) * hf
        return np.maximum(G, d_er - rho)

    def build(self, P0, P1, R0, R1, k_blend, k_keep):
        F, owner, tpar = self.field(P0, P1, R0, R1, k_blend)
        G = smin(F, self.keep_sdf, k_keep)
        if self.open:
            G = self.opened(G, self.material(G))
        return G, self.material(G), owner, tpar

    def connected_all(self, m):
        lab, n = ndimage.label(m)
        return len(np.unique(lab[self.case.keep_f])) == 1


def group_top(vals, groups, ngroups, k):
    """群ごとに大きい方から k 番目の値(群の値が k 個未満なら最大)。値の無い群は nan。"""
    out = np.full(ngroups, np.nan)
    if len(vals) == 0:
        return out
    o = np.lexsort((-vals, groups))
    g, v = groups[o], vals[o]
    starts = np.searchsorted(g, np.arange(ngroups))
    ends = np.searchsorted(g, np.arange(ngroups), side="right")
    for i in range(ngroups):
        if ends[i] > starts[i]:
            out[i] = v[min(starts[i] + k - 1, ends[i] - 1)]
    return out


def evaluate(fl: Flesh, P0, P1, R0, R1, k_blend, k_keep, tilt_min=0.0):
    """形を作って採点と同じ強度評価。棒の端ごとの上位 4 mm² 応力 top (2M,) も返す。つながらなければ sf=None。"""
    case = fl.case
    hf = case.fine.spacing
    G, mat, owner, tpar = fl.build(P0, P1, R0, R1, k_blend, k_keep)
    vol = float(mat.sum()) * hf ** 3
    out = dict(G=G, mat=mat, vol=vol, sf=None)
    if not fl.connected_all(mat):
        out["reason"] = "disconnected"
        return out
    res = strength(case, mat, tilt_deg=15.0 if tilt_min else None)
    if res.get("sf") is None:
        out["reason"] = res.get("reason")
        return out
    faces, lo = res["faces"], res["lo"]
    sf_nom = res["sf"]
    if tilt_min:
        # 利用率(公称は 許容/目標、傾きは 許容/tilt_min で割る)を、目標の応力に換算し直した面の値で扱う
        s_nom = case.allowable / TARGET_SF
        faces = s_nom * np.fmax(faces / s_nom, res["faces_tilt"] / (case.allowable / tilt_min))
        fv = faces[np.isfinite(faces)]
        res["top_area"] = final_check.top_area_value(fv, final_check.TOP_AREA_MM2, hf)
        res["peak"] = float(fv.max())
        res["sf"] = case.allowable / res["top_area"]
        out["sf_nom"], out["sf_tilt"] = sf_nom, res["sf_tilt"]
    fin = np.isfinite(faces)
    ci = np.nonzero(fin)
    vals = faces[fin]
    gx, gy, gz = ci[0] + lo[0], ci[1] + lo[1], ci[2] + lo[2]
    own = owner[gx, gy, gz]
    end = (tpar[gx, gy, gz] >= 0.5).astype(int)
    ok = own >= 0
    kth = max(1, math.ceil(final_check.TOP_AREA_MM2 / hf ** 2 - 1e-9))
    top = group_top(vals[ok], own[ok] * 2 + end[ok], 2 * len(P0), kth)
    gmax = group_top(vals[ok], own[ok] * 2 + end[ok], 2 * len(P0), 1)
    j = int(np.argmax(vals))
    hot = [float(fl.c[a][(gx, gy, gz)[a][j]]) for a in range(3)]
    out.update(sf=res["sf"], top_area=res["top_area"], peak=res["peak"], top=top, gmax=gmax, hot=hot,
               hot_owner=int(own[j]),
               unowned_peak=float(vals[~ok].max()) if (~ok).any() else 0.0)
    return out


def prune(fl: Flesh, P0, P1, R0, R1, *, k_blend, k_keep, sf_accept, log=print, first=None, tilt_min=0.0):
    """応力の低い棒から外していく(はじめは 1/4 ずつ、外して合格しなければ半分に減らす)。
    LP の棒は釣り合いのために要るが、肉付けした形は節点が剛なので、FEM で合格する限り外してよい。"""
    cur = first or evaluate(fl, P0, P1, R0, R1, k_blend, k_keep, tilt_min)
    nevals = 0 if first else 1
    batch = max(1, len(P0) // 4)
    while batch >= 1 and len(P0) > 1:
        s = np.fmax(cur["top"][0::2], cur["top"][1::2])
        s = np.where(np.isfinite(s), s, -1.0)  # 表面に出ていない棒(保持の中など)は先に外す
        drop = np.argsort(s)[:batch]
        keep = np.setdiff1d(np.arange(len(P0)), drop)
        trial = evaluate(fl, P0[keep], P1[keep], R0[keep], R1[keep], k_blend, k_keep, tilt_min)
        nevals += 1
        ok = trial["sf"] is not None and trial["sf"] >= sf_accept
        log(f"  prune: -{batch} of {len(P0)} -> vol {trial['vol']:.0f} sf {trial['sf'] if trial['sf'] is None else round(trial['sf'], 3)} {'ok' if ok else 'back'}")
        if ok:
            P0, P1, R0, R1, cur = P0[keep], P1[keep], R0[keep], R1[keep], trial
            batch = min(batch, max(1, len(P0) // 4))
        else:
            batch //= 2
    return P0, P1, R0, R1, cur, nevals


def size_members(fl: Flesh, members, *, iters=20, k_blend=1.5, k_keep=2.0, target_ratio=0.93, beta=0.4,
                 r_min=None, sf_accept=2.02, do_prune=True, tilt_min=0.0, log=print):
    case = fl.case
    P0 = np.array([m[0] for m in members], float)
    P1 = np.array([m[1] for m in members], float)
    r_min = case.min_width / 2 + 0.05 if r_min is None else r_min
    R = np.array([max(r_min, math.sqrt(m[2] / math.pi)) for m in members])
    R0, R1 = R.copy(), R.copy()
    s_target = case.allowable / TARGET_SF * target_ratio
    best = None
    history = []
    pruned = not do_prune
    shrink, prev_ok = 0.85, False
    for it in range(iters):
        ev = evaluate(fl, P0, P1, R0, R1, k_blend, k_keep, tilt_min)
        if ev["sf"] is None:
            log(f"  it{it}: {ev['reason']} vol {ev['vol']:.0f}")
            if ev["reason"] != "disconnected":
                break
            R0 *= 1.1; R1 *= 1.1
            continue
        history.append(dict(it=it, n=len(P0), vol=ev["vol"], sf=ev["sf"], top=ev["top_area"], peak=ev["peak"]))
        log(f"  it{it}: n {len(P0)} vol {ev['vol']:.0f} sf {ev['sf']:.3f} top {ev['top_area']:.1f} peak {ev['peak']:.1f} "
            f"R [{min(R0.min(), R1.min()):.2f},{max(R0.max(), R1.max()):.2f}]"
            + (f" (公称 {ev['sf_nom']:.2f} 傾き {ev['sf_tilt']:.2f})" if tilt_min else "")
            + f" hot {np.round(ev['hot'], 1)} #{ev['hot_owner']}")
        if ev["sf"] >= sf_accept and (best is None or ev["vol"] < best["vol"]):
            best = dict(vol=ev["vol"], sf=ev["sf"], G=ev["G"], mat=ev["mat"], P0=P0.copy(), P1=P1.copy(),
                        R0=R0.copy(), R1=R1.copy(), it=it)
        if not pruned and ev["sf"] >= sf_accept:
            P0, P1, R0, R1, ev, n = prune(fl, P0, P1, R0, R1, k_blend=k_blend, k_keep=k_keep, sf_accept=sf_accept,
                                          log=log, first=ev, tilt_min=tilt_min)
            pruned = True
            if ev["vol"] < best["vol"]:
                best = dict(vol=ev["vol"], sf=ev["sf"], G=ev["G"], mat=ev["mat"], P0=P0.copy(), P1=P1.copy(),
                            R0=R0.copy(), R1=R1.copy(), it=it)
            history.append(dict(it=it, n=len(P0), vol=ev["vol"], sf=ev["sf"], pruned=True))
        top = ev["top"]
        ratio = top / s_target
        ratio = np.where(np.isfinite(ratio), ratio, 0.8)
        if ev["sf"] < sf_accept:
            # 全体の安全率が足りない間は、どの群も縮めない(局所の判定だけで縮めると全体の最大が残る)。
            # 全体の上位 4 mm² の山が 2 本の棒の境にまたがると、どちらの群の 9 番目の面も目標を下回るので、
            # 群の最大を全体の「最大 / 上位 4 mm²」の比で割り戻した値でも見る。
            c = ev["peak"] / ev["top_area"]
            ratio = np.fmax(ratio, np.where(np.isfinite(ev["gmax"]), ev["gmax"] / (s_target * c), 0.0))
            ratio = np.maximum(ratio, 1.0)
            if ev["unowned_peak"] > ev["top_area"]:
                log(f"    所有者の無い面に山 {ev['unowned_peak']:.1f} MPa")
        # 合格から不合格へ落ちるたびに縮める幅を半分にする(縮めすぎて安全率が 2.1 ↔ 1.4 を往復した)
        if prev_ok and ev["sf"] < sf_accept:
            shrink = 1.0 - (1.0 - shrink) / 2
        prev_ok = ev["sf"] >= sf_accept
        f = np.clip(ratio ** beta, shrink, 1.6 if ev["sf"] < 0.7 * sf_accept else 1.3)
        nR0 = np.maximum(R0 * f[0::2], r_min)
        nR1 = np.maximum(R1 * f[1::2], r_min)
        if ev["sf"] >= sf_accept and np.allclose(nR0, R0, rtol=0.01) and np.allclose(nR1, R1, rtol=0.01):
            break
        R0, R1 = nR0, nR1
    return best, history

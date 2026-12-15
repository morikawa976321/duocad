"""第 2 段: 細格子(0.667 mm)の露出面 von Mises から境界の速度を作り、網に当てはめ直して形を動かす。

速度 = 境界セルの応力 / 目標 − 1(正なら外へ、負なら内へ。mm/反復は STEP 倍)。応力を測らない所(保持・条件面の境界層)は
最寄りの測ったセルの値を使う。網は新しい目標値 s + |∇s|·移動量 に帯の中で当てはめ直す(当てはめ自体が平滑化になる)。
最小幅より薄い所は削らない(内部の距離の局所最大 ×2 を太さとみなす)。
"""
from __future__ import annotations

import os

os.environ.setdefault("KMP_DUPLICATE_LIB_OK", "TRUE")

import argparse
import json
import time

import numpy as np
import torch
from scipy import ndimage

import common as C
import finish as Fi
import neural as N


def load_net(case, name, it, co=None):
    run = json.loads((N.OUT / f"{name}_run.json").read_text())
    args = argparse.Namespace(**run["args"])
    co = co or N.Coarse(case)
    X = C.centers(case.grid)
    cpts = np.stack([X[k].ravel()[co.design] for k in range(3)], 1)
    h = case.grid.spacing
    net = N.Net(cpts.min(0) - h, cpts.max(0) + h, args.nfreq, args.lam_factor * case.min_width, width=args.width, seed=args.seed)
    net.load_state_dict(torch.load(N.OUT / f"{name}_it{it}.pt"))
    return net


def cell_stress(case, r, shape):
    """strength の faces(切り出し格子)をセルごとの最大にして細格子全体へ戻す。測らないセルは nan。"""
    out = np.full(shape, np.nan)
    f = r["faces"]
    with np.errstate(all="ignore"):
        cm = np.nanmax(np.where(np.isfinite(f), f, -np.inf), axis=-1)
    cm[~np.isfinite(cm)] = np.nan
    lo = r["lo"]
    out[lo[0]:lo[0] + cm.shape[0], lo[1]:lo[1] + cm.shape[1], lo[2]:lo[2] + cm.shape[2]] = cm
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("case")
    ap.add_argument("--it", type=int, required=True)
    ap.add_argument("--iters", type=int, default=20)
    ap.add_argument("--step", type=float, default=0.5, help="速度 1 あたりの移動 mm")
    ap.add_argument("--target", type=float, default=2.08, help="目標の安全率(面ごとの応力の目標 = 許容/これ)")
    ap.add_argument("--band", type=float, default=3.0, help="当てはめる帯の半幅 mm")
    ap.add_argument("--fit_steps", type=int, default=150)
    ap.add_argument("--tag", default="r")
    ap.add_argument("--pnorm", type=float, default=8.0, help="随伴の目的の p ノルムの p")
    ap.add_argument("--init_pt", help="続きから始めるときの重み(nn_out 内のファイル名)")
    ap.add_argument("--mode", choices=["adjoint", "ratio"], default="adjoint")
    ap.add_argument("--kappa", type=float, default=3.0)
    ap.add_argument("--mw_grow", type=float, default=0.6, help="最小幅に満たない所の速度の下限(0 で無効)")
    a = ap.parse_args()
    C.PNORM = a.pnorm
    t0 = time.time()
    case = C.load_case(a.case)
    net = load_net(case, a.case, a.it)
    if a.init_pt:
        net.load_state_dict(torch.load(N.OUT / a.init_pt))
    idx, pts = N.fine_points(case)
    P = torch.from_numpy(pts).float()
    hf = case.fine.spacing
    shape = case.fine.shape
    sig_t = case.allowable / a.target
    opt = torch.optim.Adam(net.parameters(), lr=1e-3)
    best, hist, lam_v = None, [], None
    for k in range(a.iters):
        s = net.eval_np(pts)
        mat = N.fine_shape(case, s, idx, 0.0)
        vol = float(mat.sum()) * hf ** 3
        ncomp = C.n_components(mat)
        r = C.strength(case, mat, adjoint=a.mode == "adjoint") if ncomp == 1 else dict(sf=None)
        rec = dict(k=k, vol=round(vol, 1), sf=r.get("sf"), peak_pos=r.get("peak_pos"), t=round(time.time() - t0, 1))
        hist.append(rec)
        if r.get("sf") and r["sf"] >= Fi.MARGIN and (best is None or vol < best["vol"]):
            best = dict(rec)
            torch.save(net.state_dict(), N.OUT / f"{a.case}_{a.tag}_best.pt")
        if r.get("sf") is None:
            break
        # 境界セルの速度
        cs = cell_stress(case, r, shape)
        inner = mat & ~ndimage.binary_erosion(mat)
        meas = inner & np.isfinite(cs) & ~case.keep_f
        v = np.full(shape, np.nan)
        if a.mode == "adjoint":
            # 形の微分 V = g − Λ(g = −dJ/dρ、Λ は体積の値段)。Λ は安全率が目標を上回れば上げ、下回れば下げる
            gs = cell_stress(case, dict(faces=r["sens"][..., None], lo=r["lo"]), shape)
            gm = gs[meas]
            if lam_v is None:
                # Λ = 1/μ(体積 + μ·J の μ)なので正でなければならない。境界の g の中央値が負の題材では、正の g の中央値から始める
                # (負のまま掛け算で動かすと向きが逆になり、安全率が目標を上回るほど太らせて発散した: dilution300・path600)
                pos = gm[gm > 0]
                lam_v = max(float(np.median(gm)), float(np.median(pos)) if len(pos) else 1e-30)
            else:
                lam_v *= float(np.clip((r["sf"] / a.target) ** a.kappa, 0.5, 2.0))
            sc = float(np.percentile(np.abs(gm - lam_v), 90)) + 1e-30
            v[meas] = np.clip((gm - lam_v) / sc, -1.0, 1.0)
            rec["lam"] = lam_v
        else:
            v[meas] = np.clip(cs[meas] / sig_t - 1.0, -0.6, 1.5)
        # 最小幅: 半径 mw/2 の球が入る芯を mw/2 膨らませた範囲(開き)に入らない材料は薄い。その周りは削らず太らせる
        if a.mw_grow > 0:
            rr = case.min_width / 2
            core = ndimage.distance_transform_edt(mat) * hf > rr
            opened = mat & (ndimage.distance_transform_edt(~core) * hf <= rr + 0.5 * hf)
            thin = mat & ~opened & ~case.keep_f
            near = ndimage.distance_transform_edt(~thin) * hf <= 1.0
            tb = near & meas
            v[tb] = np.maximum(v[tb], a.mw_grow)
            rec["thin_cells"] = int(thin.sum())
        print(json.dumps({k_: v_ for k_, v_ in rec.items()}), flush=True)
        # 測ったセルから帯へ延ばし(最寄り)、ならす
        has = np.isfinite(v)
        _d, ind = ndimage.distance_transform_edt(~has, return_indices=True)
        vext = v[tuple(ind)]
        vext = ndimage.gaussian_filter(vext, 1.0 / hf)
        sdist = (ndimage.distance_transform_edt(~mat) - ndimage.distance_transform_edt(mat)) * hf
        band = (np.abs(sdist) < a.band).ravel()[idx]
        # 目標 s: 境界を外へ d mm 動かす = s を |∇s|·d 上げる
        Pb = P[band].clone().requires_grad_(True)
        sb = net(Pb)
        g = torch.autograd.grad(sb.sum(), Pb)[0].norm(dim=1).detach().numpy()
        g = np.clip(g, np.percentile(g, 5), None)
        d = a.step * vext.ravel()[idx][band]
        target = torch.from_numpy(s[band] + g * d).float()
        Pb = P[band]
        # 帯の外は今の値を保つ(少数を抜き出して当てはめに混ぜる)
        rng = np.random.default_rng(k)
        far = np.flatnonzero(~band)
        far = far[rng.choice(len(far), size=min(len(far), len(Pb) // 2), replace=False)]
        Pf, tf = P[far], torch.from_numpy(s[far]).float()
        tf0 = time.time()
        for _ in range(a.fit_steps):
            opt.zero_grad()
            loss = ((net(Pb) - target) ** 2).mean() + 0.3 * ((net(Pf) - tf) ** 2).mean()
            loss.backward()
            opt.step()
        torch.save(net.state_dict(), N.OUT / f"{a.case}_{a.tag}_last.pt")
        print(json.dumps(dict(k=k, fit_s=round(time.time() - tf0, 1), band_pts=int(band.sum()))), flush=True)
    (N.OUT / f"{a.case}_{a.tag}_refine.json").write_text(json.dumps(dict(best=best, hist=hist, args=vars(a)), default=float))
    print("BEST", json.dumps(best), flush=True)
    case.prob.cleanup()


if __name__ == "__main__":
    main()

"""最適化の途中保存(網の重み)から、閾値 τ を動かして安全率 2.0 を満たす最小体積の形を選び、メッシュを書き出す。"""
from __future__ import annotations

import os

os.environ.setdefault("KMP_DUPLICATE_LIB_OK", "TRUE")

import argparse
import json
from pathlib import Path

import numpy as np
import torch

import common as C
import neural as N

SUB = Path(__file__).resolve().parents[1] / "submissions"
MARGIN = 2.005


def evaluate(case, s, idx, tau, fast=True):
    mat = N.fine_shape(case, s, idx, tau)
    out = dict(tau=round(float(tau), 4), vol=round(float(mat.sum()) * case.fine.spacing ** 3, 1), ncomp=C.n_components(mat))
    if out["ncomp"] == 1:
        r = C.strength(case, mat, fast=fast)
        out.update(sf=r.get("sf"), peak_pos=r.get("peak_pos"))  # faces は大きいので持ち出さない
    else:
        out["sf"] = None
    print(json.dumps(out), flush=True)
    return out, mat


def tune(case, s, idx, taus):
    """τ を粗く走査してから、通る最小体積の τ と落ちる隣の τ の間を二分する(場の一様な上げ下げは単調とは限らない)。"""
    rows = [evaluate(case, s, idx, t)[0] for t in taus]
    ok = [r for r in rows if (r["sf"] or 0) >= MARGIN]
    if not ok:
        return None, rows
    best = min(ok, key=lambda r: r["vol"])
    bad = [r for r in rows if r["tau"] > best["tau"] and r["vol"] < best["vol"]]
    if bad:
        a, b = best["tau"], min(r["tau"] for r in bad)
        for _ in range(4):
            m = 0.5 * (a + b)
            r = evaluate(case, s, idx, m)[0]
            rows.append(r)
            if (r["sf"] or 0) >= MARGIN and r["vol"] < best["vol"]:
                best, a = r, m
            else:
                b = m
    return best, rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("case")
    ap.add_argument("--its", type=int, nargs="*", help="試す途中保存。省略時は run.json の検査で安全率 1.5 以上の最後の 2 つ")
    ap.add_argument("--fracs", type=float, nargs="*", default=[0.0, 0.1, 0.2, 0.35, 0.5, 0.75])
    ap.add_argument("--verify", action="store_true")
    ap.add_argument("--out", help="書き出すメッシュ(省略時は submissions/<case>.npz)")
    ap.add_argument("--pt", help="第 2 段(refine.py)の重み。指定すると --its は無視")
    a = ap.parse_args()
    run = json.loads((N.OUT / f"{a.case}_run.json").read_text())
    args = argparse.Namespace(**run["args"])
    its = a.its or [c["it"] for c in run["checks"] if (c.get("sf") or 0) >= 1.5][-2:]
    case = C.load_case(a.case)
    co = N.Coarse(case)
    X = C.centers(case.grid)
    cpts = np.stack([X[k].ravel()[co.design] for k in range(3)], 1)
    h = case.grid.spacing
    lo, hi = cpts.min(0) - h, cpts.max(0) + h
    idx, pts = N.fine_points(case)
    best = None
    for it in ([a.pt] if a.pt else its):
        net = N.Net(lo, hi, args.nfreq, args.lam_factor * case.min_width, width=args.width, seed=args.seed)
        net.load_state_dict(torch.load(N.OUT / a.pt if a.pt else N.OUT / f"{a.case}_it{it}.pt"))
        s = net.eval_np(pts)
        print("it", it, flush=True)
        # τ は「τ=0 の形の設計部の体積を fr 倍に増やす」値で走査する(s の値の尺度は網ごとに違うため)
        n0 = int((s > 0).sum())
        srt = np.sort(s)[::-1]
        taus = [float(srt[min(len(s) - 1, int(n0 * (1 + fr)))]) for fr in a.fracs]
        taus = sorted(set(taus), reverse=True)
        if a.verify:
            r_cg = evaluate(case, s, idx, taus[0], fast=False)[0]
            r_pd = evaluate(case, s, idx, taus[0], fast=True)[0]
            print("VERIFY cg", r_cg["sf"], "pardiso", r_pd["sf"], flush=True)
        b, _rows = tune(case, s, idx, taus)
        if b and (best is None or b["vol"] < best[0]["vol"]):
            best = (dict(b, it=it), s)
    if best is None:
        print("NO PASS")
        return
    b, s = best
    mat = N.fine_shape(case, s, idx, b["tau"])
    field = np.full(case.fine.shape, 1.0).ravel()
    field[idx] = b["tau"] - s
    field = field.reshape(case.fine.shape)
    field[case.keep_f] = -1.0
    v, f = C.mesh_from_field(case, field, mat)
    SUB.mkdir(exist_ok=True)
    np.savez(a.out or SUB / f"{a.case}.npz", vertices=v, faces=f)
    (N.OUT / f"{a.case}_finish.json").write_text(json.dumps(b, default=float))
    print("BEST", json.dumps(b, default=float))
    case.prob.cleanup()


if __name__ == "__main__":
    main()

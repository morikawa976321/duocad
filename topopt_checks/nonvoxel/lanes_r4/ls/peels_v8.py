"""pH-hull = pG-hull(peels_v7.py)の探索(peel)を替えたもの(12/20)。引数は peels_v4.py と同じ。

第4版までの探索は、毎回、順位の上から丸ごと選び直す。k1・k5 では 0.2% 減らすだけでも保持が切れて、1/1 格子の段が 1 セルも減らずに終わり、
1/2 格子の段では安全率が 1 題材につき 1〜5 回、前の 6 割未満へ急落して、そのたびに足し直していた(k3 は 25 反復で 25.9k → 29.3k)。
1. 今の形から、順位の低いセルを外し、すぐ外(2 セル以内)の順位の高いセルを SWAP だけ入れ替えで戻す。
2. 安全率が目標を割り、前の CRASH 倍未満になったら取り消す。歩幅を半分にし、応力の山の近くで外したセルを HOLD 回は外さない。
3. 外して保持が切れるときは、今の形の中の最短経路のまわりを外さずにやり直す。
値は自分で置いた。
"""
import time

import numpy as np
from scipy import ndimage

import core
import lsopt
import peels_v7

v4 = peels_v7.peels_v6.peels_v5.peels_v4
run2c = v4.run2c
SWAP, CRASH, HOLD = 0.02, 0.7, 6


def peel(case, mat, iters, log, target, step_max=0.12, score="stress"):
    h3 = case.fine.spacing ** 3
    r = 0.5 * case.min_width / case.fine.spacing
    sigma = max(1.0, 0.5 * r)
    edt = ndimage.distance_transform_edt
    mat, ok = run2c.project(case, v4.field(mat), 0.25)
    if not ok:
        raise RuntimeError("出発形で保持がつながらない")
    cur, forced, hist = None, None, None
    best, best_any = None, None
    until = np.zeros(mat.shape, np.int32)      # この反復までは外さない
    step, calm = step_max, 0
    for it in range(iters):
        t0 = time.time()
        res = core.strength(case, mat, want_field=True, adjoint=(score == "adjoint"))
        vol, sf = mat.sum() * h3, res.get("sf")
        crash = sf is None or (cur is not None and sf < target and sf < CRASH * cur["sf"])
        if crash:
            if cur is None:
                raise RuntimeError("出発形が解けない")
            lost = cur["mat"] & ~mat
            if sf is not None and lost.any():
                peak = np.nan_to_num(res["drive"], nan=0.0)
                near = edt(~(peak >= 0.7 * peak.max())) <= 3.0 * r
                until[lost & (near if (lost & near).any() else True)] = it + HOLD
            else:
                until[lost] = it + HOLD
            step = max(0.5 * step, 0.004)
            log(f"{it}: vol={vol:8.0f} sf={0 if sf is None else sf:.3f} 急落 → 取り消して歩幅 {step:.3f} t={time.time() - t0:.1f}s")
        else:
            if forced is None:
                forced = mat & np.isnan(res["drive"])
            if sf >= target and (best is None or vol < best[0]):
                best = (vol, mat.copy(), sf)
            if best_any is None or sf > best_any[2]:
                best_any = (vol, mat.copy(), sf)
            d = np.nan_to_num(res["drive"] if score == "stress" else np.maximum(res["sens"], 0.0), nan=0.0)
            s = ndimage.gaussian_filter(d, sigma)
            hist = s if hist is None else 0.5 * (s + hist)
            step = min(step_max, 1.25 * step) if cur is not None else step
            cur = dict(mat=mat, sf=sf, s=hist)
            log(f"{it}: vol={vol:8.0f} sf={sf:.3f} 歩幅 {step:.3f} t={time.time() - t0:.1f}s")
        base, ratio = cur["mat"], cur["sf"] / target
        calm = calm + 1 if not crash and abs(ratio - 1.0) < 0.03 else 0
        if calm >= 5:
            break
        rim = ndimage.binary_dilation(base, iterations=2) & case.domain & ~base
        guard, moved = np.zeros(mat.shape, bool), False
        for _ in range(5):
            frac = -min(step, 0.25 * (ratio - 1.0)) if ratio >= 1.0 else min(0.5 * step, 0.5 * (1.0 - ratio))
            n, swap = base.sum(), min(SWAP, step)
            free = np.flatnonzero(base & ~forced & ~guard & (until <= it))
            out = free[np.argsort(cur["s"].ravel()[free], kind="stable")[:int(n * (max(-frac, 0.0) + swap))]]
            new = base.copy()
            new.ravel()[out] = False
            far = np.flatnonzero(rim)
            new.ravel()[far[np.argsort(-cur["s"].ravel()[far], kind="stable")[:int(n * (max(frac, 0.0) + swap))]]] = True
            nxt, ok = run2c.project(case, v4.field(new), 0.25)
            if ok and (nxt != base).any():
                mat, moved = nxt, True
                break
            if not ok and not guard.any():
                guard = (edt(~lsopt.link_paths(case, base)) <= r + 0.5) & base
            else:
                step = max(0.5 * step, 0.002)
        if not moved:
            log(f"{it}: これ以上動かせない")
            break
    pick = best or best_any
    log(f"段の最良 vol={pick[0]:.0f} sf={pick[2]:.3f}" + ("" if best else f"(目標 {target} に届かない)"))
    return pick[1]


v4.peel = peel
if __name__ == "__main__":
    v4.main()

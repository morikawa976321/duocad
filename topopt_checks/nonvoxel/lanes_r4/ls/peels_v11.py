"""pK-hull(12/21): pI-hull(peels_v9.py)の応力のぼかしで、設計空間の外のマスを数えない(重みで割る)。pI は外を 0 として平均するので、縁の材料が
実際より効いていないと評価された。設計空間の中の空所は、これまでどおり 0 として数える。引数は同じ。以下は元の説明。
pI-hull = pH-hull(peels_v8.py)の 1/2 格子の反復を 25 → 45 回にしたもの(12/20)。引数は peels_v4.py と同じ。

PEEL_GROW=1 で「減らす回なのに整えた後の体積が増えたら捨てて歩幅を半分にする」を試せる。既定は切:
歩幅が 0.003 まで縮んで止まり、k1〜k6 の骨組みは軽くならなかった(loop/README.md)。PEEL_ITERS で反復数を替える(試験用)。
"""
import os
import time

import numpy as np
from scipy import ndimage

import core
import lsopt
import peels_v7

v4 = peels_v7.peels_v6.peels_v5.peels_v4
run2c = v4.run2c
SWAP, CRASH, HOLD = 0.02, 0.7, 6
GROW = os.environ.get("PEEL_GROW", "0") == "1"


def peel(case, mat, iters, log, target, step_max=0.12, score="stress"):
    h3 = case.fine.spacing ** 3
    if step_max <= 0.06:
        iters = int(os.environ.get("PEEL_ITERS", "45"))
    r = 0.5 * case.min_width / case.fine.spacing
    sigma = max(1.0, 0.5 * r)
    edt = ndimage.distance_transform_edt
    inside = ndimage.gaussian_filter((case.domain | case.keep).astype(float), sigma)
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
            s = ndimage.gaussian_filter(d, sigma) / np.maximum(inside, 0.1)
            hist = s if hist is None else 0.5 * (s + hist)
            step = min(step_max, 1.25 * step) if cur is not None else step
            cur = dict(mat=mat, sf=sf, s=hist)
            log(f"{it}: vol={vol:8.0f} sf={sf:.3f} 歩幅 {step:.3f} t={time.time() - t0:.1f}s")
        base, ratio = cur["mat"], cur["sf"] / target
        calm = calm + 1 if not crash and abs(ratio - 1.0) < 0.03 else 0
        if calm >= 5:
            break
        rim = ndimage.binary_dilation(base, iterations=2) & case.domain & ~base
        guard, moved, light, tried = np.zeros(mat.shape, bool), False, None, step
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
                if GROW and ratio >= 1.05 and nxt.sum() > n and _ < 4:
                    light = nxt if light is None or nxt.sum() < light.sum() else light
                    step = max(0.5 * step, 0.002)
                    continue
                mat, moved = (nxt if light is None or nxt.sum() <= light.sum() else light), True
                break
            if not ok and not guard.any():
                guard = (edt(~lsopt.link_paths(case, base)) <= r + 0.5) & base
            else:
                step = max(0.5 * step, 0.002)
        if light is not None:
            step = max(step, 0.5 * tried)      # 歩幅の縮みは 1 段分だけ次へ持ち越す
            mat, moved = (mat, True) if moved else (light, True)
        if not moved:
            log(f"{it}: これ以上動かせない")
            break
    pick = best or best_any
    log(f"段の最良 vol={pick[0]:.0f} sf={pick[2]:.3f}" + ("" if best else f"(目標 {target} に届かない)"))
    return pick[1]


v4.peel = peel
if __name__ == "__main__":
    v4.main()

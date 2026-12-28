"""pL-hull(12/21): pI-hull(peels_v9.py)+ 減らなくなったら、働きの低い部材を 1 本まるごと外す(drop_member)。表面から外した分を最小幅の太らせが
戻すと、安全率が余ったまま体積が止まる(k4 3.65、k5 3.56、kb04 4.6。目標は 2.2)。まるごと外して急落したら、これまでの取り消しで戻り、その部材は候補から外す。
PEEL_DROP=0 で止められる。しきい値は自分で置いた値。引数は同じ。以下は元の説明。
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
DROP, SPARE, STALL, GAIN, EXTRA = os.environ.get("PEEL_DROP", "1") == "1", 1.15, 4, 0.03, 40
GROW = os.environ.get("PEEL_GROW", "0") == "1"


def members(base, s, forced, dead, r, share=0.4):
    """太さの全部にわたって働きの低いかたまり(= いらない部材の候補)を、働きの低い順に返す。表面だけの低い所は、縮めてから戻す(開き)ので消える。"""
    free = base & ~forced & ~dead
    out = []
    for q in (share, 0.6 * share):      # 低い方から体積の 4 割と 2.4 割。粗い区切りでは隣の部材までつながるので 2 通り見る
        low = free & (s <= np.quantile(s[base], q))
        core_ = ndimage.distance_transform_edt(np.pad(low, 1))[1:-1, 1:-1, 1:-1] > 0.7 * r
        lab, n = ndimage.label(core_, structure=np.ones((3, 3, 3), bool))
        for k in range(1, n + 1):
            m = (ndimage.distance_transform_edt(~(lab == k)) <= r + 0.5) & low
            if m.sum() >= 0.01 * base.sum():
                out.append((float(s[m].mean()), m))
    return [m for _, m in sorted(out, key=lambda x: x[0])]


def drop_member(case, base, s, forced, dead, r, tries=4):
    """部材の候補を 1 つずつ外し、必要な所がつながったまま、外した分の半分以上が減るものを返す。だめだった候補は dead に入れる。"""
    n = base.sum()
    for m in members(base, s, forced, dead, r)[:tries]:
        nxt, ok = run2c.project(case, v4.field(base & ~m), 0.25)
        if ok and nxt.sum() <= n - 0.5 * m.sum():
            return nxt, m
        dead |= m
    return None, None


def peel(case, mat, iters, log, target, step_max=0.12, score="stress"):
    h3 = case.fine.spacing ** 3
    if step_max <= 0.06:
        iters = int(os.environ.get("PEEL_ITERS", "45"))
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
    dead, pending, vols, limit, it = np.zeros(mat.shape, bool), None, [], iters, -1
    while it + 1 < limit:
        it += 1
        t0 = time.time()
        res = core.strength(case, mat, want_field=True, adjoint=(score == "adjoint"))
        vol, sf = mat.sum() * h3, res.get("sf")
        crash = sf is None or (cur is not None and sf < target and sf < CRASH * cur["sf"])
        if crash:
            if cur is None:
                raise RuntimeError("出発形が解けない")
            lost = cur["mat"] & ~mat
            if pending is not None:
                dead |= pending
                log(f"{it}: 外した部材を戻す")
                vols.clear()
            if sf is not None and lost.any():
                peak = np.nan_to_num(res["drive"], nan=0.0)
                near = edt(~(peak >= 0.7 * peak.max())) <= 3.0 * r
                until[lost & (near if (lost & near).any() else True)] = it + HOLD
            else:
                until[lost] = it + HOLD
            step = max(0.5 * step, 0.004) if pending is None else step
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
        pending = None
        base, ratio = cur["mat"], cur["sf"] / target
        calm = calm + 1 if not crash and abs(ratio - 1.0) < 0.03 else 0
        if calm >= 5:
            break
        if not crash:
            vols.append(vol)
        if DROP and ratio >= SPARE and len(vols) > STALL and min(vols[-STALL:]) > (1.0 - GAIN) * min(vols[:-STALL]):
            nxt, m = drop_member(case, base, cur["s"], forced, dead, r)
            if nxt is not None:
                log(f"{it}: 減らないので部材を外す {base.sum() * h3:.0f} → {nxt.sum() * h3:.0f}(かたまり {m.sum() * h3:.0f})")
                mat, pending = nxt, m
                vols.clear()
                limit = max(limit, min(it + 12, iters + EXTRA))      # 外した後に落ち着くまで続ける
                continue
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

"""削る方式の簡単な版(12/19 の試作)。第4版(12/20、タグ pD-*): 第3版に、合格が無いときの最後の段(ladder.py)を足し、
目標に届かない段では安全率が最大の形を渡す(第3版は ha06 で 279k・1.47 を捨てて 117k・1.01 を渡した)。
第3版(12/20、タグ pC-*): 第1版に、足す回で保持が切れたら今の形に足す直しだけを入れた。
応力の低いセルから外していき、外したセルも周りの応力が上がれば戻す(BESO の形)。

    python peels.py <case> --out <npz> [--alpha 15]

1. 出発形は lsc2 と同じ凸包(保持ボディの凸包 ∧ 置ける所)。
2. 毎回: 傾き円錐の最悪方向の応力(core.strength の drive)を、最小幅の半径でならして順位を付け、
   安全率と目標の比で次の体積を決め、上位のセルだけを残す。形は run2c.project(最小幅の開き・太らせ・空洞埋め・連結)で整える。
3. 1/1 格子 → 1/2 格子の順に回し、1/2 格子で目標以上の最軽の形を、run2c の仕上げ(Finisher)へ場として渡す。
   仕上げは lsc2 と同じなので、比べて違うのは探し方だけ。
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
import run2c  # noqa: E402
import ladder  # noqa: E402

ladder.attach(run2c)


def field(mat, band=2.0):
    """材料の符号付き距離(内側が負)を band セルで ±1 に切った場。run2c の psi と同じ尺度。"""
    sdf = (ndimage.distance_transform_edt(~mat) - 0.5) - (ndimage.distance_transform_edt(mat) - 0.5)
    return np.clip(sdf / band, -1.0, 1.0)


def peel(case, mat, iters, log, target, step_max=0.12, score="stress"):
    h3 = case.fine.spacing ** 3
    r_cells = 0.5 * case.min_width / case.fine.spacing
    sigma = max(1.0, 0.5 * r_cells)
    mat, ok = run2c.project(case, field(mat), 0.25)
    if not ok:
        raise RuntimeError("出発形で保持がつながらない")
    forced, hist, prev = None, None, None
    best, best_any = None, None
    calm = 0
    for it in range(iters):
        t0 = time.time()
        res = core.strength(case, mat, want_field=True, adjoint=(score == "adjoint"))
        vol = mat.sum() * h3
        if res.get("sf") is None:
            log(f"{it}: vol={vol:8.0f} 解けない {res.get('reason')} → 前の形へ戻して刻みを半分に")
            if prev is None:
                raise RuntimeError("出発形が解けない")
            mat = prev
            step_max *= 0.5
            continue
        sf = res["sf"]
        if forced is None:
            forced = mat & np.isnan(res["drive"])   # 保持と、固定・荷重の面の層。順位を付けずに残す
        if sf >= target and (best is None or vol < best[0]):
            best = (vol, mat.copy(), sf)
        if best_any is None or sf > best_any[2]:
            best_any = (vol, mat.copy(), sf)
        ratio = sf / target
        frac = -min(step_max, 0.25 * (ratio - 1.0)) if ratio >= 1.0 else min(0.5 * step_max, 0.5 * (1.0 - ratio))
        calm = calm + 1 if abs(frac) < 0.01 else 0
        log(f"{it}: vol={vol:8.0f} sf={sf:.3f} 次 {frac:+.3f} t={time.time() - t0:.1f}s")
        if calm >= 3:
            break
        # stress: その所の応力 / adjoint: その所を削ると一番きつい所(上位 4 mm²)の応力がどれだけ上がるか
        d = np.nan_to_num(res["drive"] if score == "stress" else np.maximum(res["sens"], 0.0), nan=0.0)
        s = ndimage.gaussian_filter(d, sigma)   # 空所は 0 として数える: 応力の高い材料のそばの空所にも値が付き、戻れる
        s = s if hist is None else 0.5 * (s + hist)
        hist = s
        cand = case.domain & ~forced
        n = int(round(mat.sum() * (1.0 + frac))) - int((forced & case.domain).sum())
        idx = np.flatnonzero(cand)
        pick = idx[np.argsort(-s.ravel()[idx], kind="stable")[:max(n, 0)]]
        new = forced.copy()
        new.ravel()[pick] = True
        nxt, ok = run2c.project(case, field(new), 0.25)
        if not ok and frac > 0:   # 足す回でも上位のセルを選び直すので保持が切れることがある(ha08 は出発形の安全率 0.57 から一度も足せなかった)。今の形に足す
            nxt, ok = run2c.project(case, field(new | mat), 0.25)
            if ok:
                log(f"{it}: 選び直しで保持が切れた → 今の形に足す")
        if not ok:
            log(f"{it}: 保持がつながらない → 刻みを半分に")
            step_max *= 0.5
            continue
        prev, mat = mat, nxt
    pick = best or best_any
    log(f"段の最良 vol={pick[0]:.0f} sf={pick[2]:.3f}" + ("" if best else f"(目標 {target} に届かない)"))
    return pick[1]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("case")
    ap.add_argument("--out", required=True)
    ap.add_argument("--alpha", type=float, default=15.0)
    ap.add_argument("--iters1", type=int, default=20)
    ap.add_argument("--iters", type=int, default=25)
    ap.add_argument("--target1", type=float, default=2.3, help="1/1 格子で目指す安全率")
    ap.add_argument("--start", choices=("hull", "domain"), default="hull")
    ap.add_argument("--score", choices=("stress", "adjoint"), default="stress")
    ap.add_argument("--target2", type=float, default=2.2, help="1/2 格子で目指す安全率")
    args = ap.parse_args()
    args.alpha = ladder.feasible_alpha(args.case, args.alpha)
    core.set_cone(args.alpha)
    out = Path(args.out)
    tag = out.stem
    logf = open(run2c.OUT / f"{tag}_peel.log", "w", encoding="utf-8")
    t_start = time.time()

    def log(s):
        line = f"[{time.time() - t_start:6.1f}s] {s}"
        print(line, flush=True)
        logf.write(line + "\n")
        logf.flush()

    log(f"== peels {args.case} {vars(args)}")
    c1 = judge.case_at(args.case, 1)
    m1 = peel(c1, lsopt.hull_mask(c1) if args.start == "hull" else c1.domain.copy(), args.iters1, log, args.target1,
              score=args.score)
    c2 = judge.case_at(args.case, 2)
    m2 = core.refine(m1, 2) & c2.domain | c2.keep
    m2 = peel(c2, m2, args.iters, log, args.target2, step_max=0.06, score=args.score)
    psi2 = field(m2)
    psi2[c2.keep] = -1.0
    psi2[~c2.domain] = 1.0
    p = run2c.OUT / f"{tag}_peel_psi2.npy"
    run2c.OUT.mkdir(parents=True, exist_ok=True)
    np.save(p, psi2)
    search = time.time() - t_start
    log(f"探索 {search:.0f}s → 仕上げへ")
    sys.argv = ["run2c.py", args.case, "--out", str(out), "--alpha", str(args.alpha), "--from-psi2", str(p)]
    run2c.main()
    (run2c.OUT / f"{tag}_peel_time.json").write_text(json.dumps({"search_seconds": round(search, 1),
                                                                 "total_seconds": round(time.time() - t_start, 1)}),
                                                     encoding="utf-8")


if __name__ == "__main__":
    main()

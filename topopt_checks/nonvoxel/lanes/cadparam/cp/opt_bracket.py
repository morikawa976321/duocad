"""板のブラケットの寸法を CMA-ES で最適化する(dilution)。

使い方: python cp/opt_bracket.py <case> [評価回数] [開始の json]
目的 = 体積 + 罰(採点と同じ上位 4mm² 応力が目標を超えた分)。最良の合格形を out/<case>_bracket.json/.npz に書く。
"""
from __future__ import annotations

import json
import math
import sys
import time
from pathlib import Path

import numpy as np
from scipy import ndimage

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cma  # noqa: E402

import common as C  # noqa: E402
import frame as F  # noqa: E402
import plate as PL  # noqa: E402
from cases import DILUTION_KEEPOUTS  # noqa: E402

MARGIN = 0.985  # 目標応力(許容/2)に対する余裕。採点の格子の揺らぎぶん

KEEP_BOXES = {"dilution": [((0.0, 0.0, 0.0), (24.0, 24.0, 12.0)), ((60.0, 7.0, 0.0), (70.0, 17.0, 12.0))]}


def spec_dilution(mw):
    lo_w = mw + 0.5
    # (名前, 下限, 上限, 初期値)
    S = [("zt0", 10, 14, 12), ("zt1", 6, 25, 18), ("zt2", 6, 25, 16), ("zt3", 6, 25, 13), ("zt4", 7, 12, 11),
         ("zb0", -2, 2, 0), ("zb1", -13, 6, -6), ("zb2", -13, 6, -4), ("zb3", -13, 6, -1), ("zb4", 0, 5, 1),
         ("w0", lo_w, 24, 24), ("w2", lo_w, 24, 8), ("w4", lo_w, 12, 10),
         ("r", lo_w, 10, 5), ("tw", lo_w, 10, 5), ("k", 0, 4, 2),
         ("h1x", 28, 56, 36), ("h1z", -8, 20, 6), ("h1r", 0, 8, 0.5),
         ("h2x", 28, 56, 50), ("h2z", -8, 20, 6), ("h2r", 0, 8, 0.5)]
    return S


def to_params(v: dict, mw):
    xs = [24.0, 33.0, 42.0, 51.0, 60.0]
    zt = [v[f"zt{i}"] for i in range(5)]
    zb = [v[f"zb{i}"] for i in range(5)]
    gap = mw + 0.5
    for i in range(5):  # 上辺と下辺の間は最小幅以上
        if zt[i] - zb[i] < gap:
            m = 0.5 * (zt[i] + zb[i]); zt[i] = m + gap / 2; zb[i] = m - gap / 2
    holes = [(v[f"h{j}x"], v[f"h{j}z"], v[f"h{j}r"]) for j in (1, 2) if v[f"h{j}r"] >= 2.0]
    w = [v["w0"], 0.5 * (v["w0"] + v["w2"]), v["w2"], 0.5 * (v["w2"] + v["w4"]), v["w4"]]
    return dict(xs=xs, zt=zt, zb=zb, w=w, yc=12.0, r=v["r"], tw=v["tw"], holes=holes, k=v["k"], x0=20.0, x1=64.0)


def main():
    name = sys.argv[1]
    budget = int(sys.argv[2]) if len(sys.argv) > 2 else 300
    case = C.load_case(name)
    sp = F.Space(case)
    mw = case.min_width
    S = spec_dilution(mw)
    if len(sys.argv) > 3:
        start = json.loads(Path(sys.argv[3]).read_text(encoding="utf-8"))["v"]
        S = [(n, lo, hi, start.get(n, x0)) for n, lo, hi, x0 in S]
    lo = np.array([s[1] for s in S], float); hi = np.array([s[2] for s in S], float)
    x0 = (np.array([s[3] for s in S], float) - lo) / (hi - lo)
    target = case.allowable / 2.0 * MARGIN
    out = Path("out"); tag = f"{name}_bracket"
    log = open(out / f"{tag}.log", "a", encoding="utf-8")
    best = dict(f=math.inf)
    n_eval = 0

    def f(u):
        nonlocal best, n_eval
        u = np.clip(u, 0, 1)
        v = {s[0]: float(lo[i] + u[i] * (hi[i] - lo[i])) for i, s in enumerate(S)}
        P = to_params(v, mw)
        phi = PL.bracket_field(sp, P, KEEP_BOXES["dilution"], DILUTION_KEEPOUTS)
        mat = sp.material(phi)
        n_eval += 1
        if ndimage.label(mat)[1] != 1:
            return 1e6
        r = C.strength(case, mat)
        if r.get("sf") is None:
            return 1e6
        vol = C.volume_mm3(mat, case)
        ratio = r["top_area"] / target
        val = vol + 30000.0 * max(0.0, ratio - 1.0)
        log.write(json.dumps(dict(n=n_eval, vol=round(vol), sf=round(r["sf"], 4), f=round(val))) + "\n"); log.flush()
        if ratio <= 1.0 and val < best["f"]:
            best = dict(f=val, vol=vol, sf=r["sf"], v=v, P=P, n=n_eval)
            (out / f"{tag}.json").write_text(json.dumps(best, default=float, indent=1), encoding="utf-8")
            F.save_phi(sp, phi, out / f"{tag}.npz")
        return val

    es = cma.CMAEvolutionStrategy(x0, 0.2, dict(bounds=[0, 1], maxfevals=budget, verbose=-9, seed=1))
    t0 = time.time()
    while not es.stop():
        X = es.ask()
        es.tell(X, [f(x) for x in X])
        print(f"gen {es.countiter} evals {n_eval} best_vol {best.get('vol', 0):.0f} sf {best.get('sf', 0):.3f} "
              f"pop_min {min(es.fit.fit):.0f} t {time.time() - t0:.0f}s", flush=True)
    case.prob.cleanup()


if __name__ == "__main__":
    main()

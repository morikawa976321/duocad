"""型の変数を CMA-ES で最適化する。

使い方: python cp/opt.py <model> <case> [評価回数] [開始の json(v を持つ)] [--tilt]
目的 = 体積 + 罰(採点と同じ上位 4mm² 応力が目標を超えた分)。単一ソリッドでない・条件面に載らない形は捨てる。
最良の合格形を out/<case>_<model>.json / .npz に書く。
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
from models import MODELS  # noqa: E402

MARGIN = 0.985  # 目標応力(許容/2)に対する余裕。採点の格子の揺らぎぶん
PENALTY = 30000.0


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    model, name = MODELS[args[0]], args[1]
    budget = int(args[2]) if len(args) > 2 else 300
    case = C.load_case(name)
    sp = F.Space(case)
    mw = case.min_width
    S = model.spec(mw)
    if len(args) > 3:
        start = json.loads(Path(args[3]).read_text(encoding="utf-8"))["v"]
        S = [(n, lo, hi, float(np.clip(start.get(n, x0), lo, hi))) for n, lo, hi, x0 in S]
    lo = np.array([s[1] for s in S], float); hi = np.array([s[2] for s in S], float)
    x0 = np.clip((np.array([s[3] for s in S], float) - lo) / (hi - lo), 0.02, 0.98)
    target = case.allowable / 2.0 * MARGIN
    out = Path("out"); tag = f"{name}_{args[0]}"
    log = open(out / f"{tag}.log", "a", encoding="utf-8")
    best = dict(f=math.inf)
    strongest = dict(ratio=math.inf)  # 合格が出ないときのために、応力が一番低い形も残す
    n_eval = 0

    def f(u):
        nonlocal best, strongest, n_eval
        u = np.clip(u, 0, 1)
        v = {s[0]: float(lo[i] + u[i] * (hi[i] - lo[i])) for i, s in enumerate(S)}
        phi = model.field(sp, v, mw)
        mat = sp.material(phi)
        n_eval += 1
        if ndimage.label(mat)[1] != 1:
            return 1e6
        r = C.strength(case, mat)
        if r.get("sf") is None:
            return 1e6
        vol = C.volume_mm3(mat, case)
        ratio = r["top_area"] / target
        val = vol + PENALTY * max(0.0, ratio - 1.0)
        log.write(json.dumps(dict(n=n_eval, vol=round(vol), sf=round(r["sf"], 4), f=round(val))) + "\n"); log.flush()
        if ratio < strongest["ratio"]:
            strongest = dict(ratio=ratio, vol=vol, sf=r["sf"], v=v, n=n_eval, model=args[0], case=name,
                             hot=F.hotspots(sp, r, 4))
            (out / f"{tag}_strongest.json").write_text(json.dumps(strongest, default=float, indent=1), encoding="utf-8")
        if ratio <= 1.0 and val < best["f"]:
            best = dict(f=val, vol=vol, sf=r["sf"], v=v, n=n_eval, model=args[0], case=name)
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

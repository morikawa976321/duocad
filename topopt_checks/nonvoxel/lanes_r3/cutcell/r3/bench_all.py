"""ベンチの一括実行。結果は out/bench_<group>.jsonl に1行ずつ足す。  python bench_all.py <group>"""
import json
import sys
from pathlib import Path

import bench

OUT = Path(__file__).resolve().parent / "out"


def run(fn, label, **kw):
    out, _ = fn(**kw)
    out["label"] = label
    with open(OUT / f"bench_{GROUP}.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps(out, ensure_ascii=False, default=float) + "\n")
    print(label, kw, {k: round(v, 3) for k, v in out.items() if k in ("mid_0.0", "mid_x", "hole_0.0_top4", "hole_0.0_max", "ndof", "seconds", "peak_mb")}, flush=True)


GROUP = sys.argv[1]
if GROUP == "cant":
    for angle in (0.0, 30.0):
        for h, p in ((2, 1), (1, 1), (0.667, 1), (4, 2), (2, 2)):
            run(bench.cantilever, f"cant{int(angle)}", h=h, p=p, n=16, angle=angle)
elif GROUP == "cant_sens":
    base = dict(h=1.0, p=1, n=16, angle=30.0)
    for alpha in (1e-4, 1e-8):
        run(bench.cantilever, f"cant30_alpha{alpha}", **base, alpha=alpha)
    for kappa in (1e2, 1e4):
        run(bench.cantilever, f"cant30_kappa{kappa}", **base, kappa=kappa)
    for sh in ((0.5, 0, 0), (0, 0.5, 0), (0, 0, 0.5), (0.5, 0.5, 0.5), (0.25, 0.1, 0.4)):
        run(bench.cantilever, f"cant30_shift{sh}", **base, shift=sh)
elif GROUP == "hole":
    for h, p in ((2, 1), (1, 1), (4, 2), (2, 2)):
        run(bench.plate_hole, "hole", h=h, p=p, n=16)
elif GROUP == "hole_sens":
    base = dict(h=2.0, p=2, n=16)
    for alpha in (1e-4, 1e-8):
        run(bench.plate_hole, f"hole_alpha{alpha}", **base, alpha=alpha)
    for kappa in (1e2, 1e4):
        run(bench.plate_hole, f"hole_kappa{kappa}", **base, kappa=kappa)
    for sh in ((0.5, 0, 0), (0, 0.5, 0), (0.5, 0.5, 0.5)):
        run(bench.plate_hole, f"hole_shift{sh}", **base, shift=sh)
elif GROUP == "gamma":
    for gamma in (1e-4, 1e-3):
        run(bench.cantilever, f"cant30_g{gamma}", h=2.0, p=2, n=16, angle=30.0, gamma=gamma)
        run(bench.cantilever, f"cant30_g{gamma}", h=1.0, p=1, n=16, angle=30.0, gamma=gamma)
        run(bench.plate_hole, f"hole_g{gamma}", h=2.0, p=2, n=16, gamma=gamma)
        run(bench.plate_hole, f"hole_g{gamma}", h=2.0, p=1, n=16, gamma=gamma)
elif GROUP == "bar":
    for angle in (0.0, 30.0):
        for h, p in ((1, 1), (0.667, 1), (2, 2)):
            run(bench.bar, f"bar{int(angle)}", h=h, p=p, n=16, angle=angle)

if GROUP == "bar":
    import chain_b
    chain_b.loops()

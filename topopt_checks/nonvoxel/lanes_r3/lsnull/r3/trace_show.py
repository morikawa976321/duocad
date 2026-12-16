"""開発用: trace.json の反復ごとの表と、予測と実測の比を出す。  python r3/trace_show.py <tag>"""
import json, sys
from pathlib import Path
import numpy as np
t = json.loads((Path(__file__).parent / "out" / f"{sys.argv[1]}_trace.json").read_text(encoding="utf-8"))
its = [r for r in t if "vol" in r]
pv = [r for r in t if r.get("kind") == "pred_vs_actual"]
for r in its:
    extra = " ".join(f"{k}={float(r[k]):.3g}" for k in ("lam", "pred", "need", "rem", "add", "q_eq", "q", "g_ref") if k in r)
    print(f"s{r['stage']} it{r['it']:2d} vol={r['vol']:8.0f} sf={r['sf']:.3f} top={r['top']:.2f} J={r['J']:.1f} dt={r['dt']:.2f} {extra}")
if pv:
    p = np.array([r["pred"] for r in pv]); a = np.array([r["actual"] for r in pv])
    big = np.abs(p) > 0.15
    print(f"pred vs actual: n={len(p)} (|pred|>0.15: {big.sum()}) corr={np.corrcoef(p[big], a[big])[0,1]:.2f} slope={float(p[big] @ a[big] / (p[big] @ p[big])):.2f}" if big.sum() > 2 else "pred vs actual: 少ない")

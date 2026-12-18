"""開発用: dev2_* の search-only の trace から、2 mm → 1 mm の更新の様子を 1 行にまとめる。  python r3/dev_table.py [接頭辞]"""
import json, glob, os, sys
import numpy as np
pre = sys.argv[1] if len(sys.argv) > 1 else "dev2_"
OUT = os.path.join(os.path.dirname(__file__), "out")
print(f"{'tag':26s} {'sf1mm min/med/max':>20s} feas  best(sf>=2.2)  corr  slope")
for f in sorted(glob.glob(os.path.join(OUT, f"{pre}*_trace.json"))):
    t = json.load(open(f, encoding="utf-8"))
    its = [r for r in t if "vol" in r]
    pv = [r for r in t if r.get("kind") == "pred_vs_actual"]
    s2 = [r for r in its if r["stage"] == 2]
    sf = [r["sf"] for r in s2]
    ok = [r for r in s2 if r["sf"] >= 2.2]
    best = min(ok, key=lambda r: r["vol"]) if ok else None
    p = np.array([r["pred"] for r in pv]); a = np.array([r["actual"] for r in pv])
    big = np.abs(p) > 0.15
    corr = np.corrcoef(p[big], a[big])[0, 1] if big.sum() > 2 else float("nan")
    slope = float(p[big] @ a[big] / (p[big] @ p[big])) if big.sum() > 2 else float("nan")
    s = f"{min(sf):.2f}/{np.median(sf):.2f}/{max(sf):.2f}" if sf else "-"
    print(f"{os.path.basename(f)[:-11]:26s} {s:>20s} {len(ok):4d}  {int(best['vol']) if best else 0:12d}  {corr:5.2f} {slope:5.2f}")

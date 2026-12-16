"""trace.json から、1 歩の応力変化の実測 ΔT を ΔT = a·R − b·A(R: 外れたセルの D の和、A: 足したセルの D の和)で当てはめる。
    python r3/fit_ab.py <tag> [<tag> ...]   (1 mm 段(stage=2)の、予測が付いた歩だけを使う)
"""
import json, sys
from pathlib import Path
import numpy as np
from scipy.optimize import nnls
rows = []
for tag in sys.argv[1:]:
    t = json.loads((Path(__file__).parent / "out" / f"{tag}_trace.json").read_text(encoding="utf-8"))
    last = None
    for r in t:
        if "vol" not in r:
            continue
        if last is not None and "R" in last and last["stage"] == r["stage"] and last["it"] == r["it"] - 1:
            rows.append((last["R"], last["A"], r["top"] - last["top"], last["stage"], tag))
        last = r
if not rows:
    sys.exit("対になる歩が無い")
M = np.array([[r[0], -r[1]] for r in rows]); y = np.array([r[2] for r in rows])
for st in (None, 2):
    sel = np.array([st is None or r[3] == st for r in rows])
    if sel.sum() < 4:
        continue
    (a, b), res = nnls(M[sel], y[sel])
    pred = M[sel] @ np.array([a, b])
    r2 = 1 - ((y[sel] - pred) ** 2).sum() / max(((y[sel] - y[sel].mean()) ** 2).sum(), 1e-12)
    print(f"stage={st}: n={sel.sum()} a={a:.2f} b={b:.2f} R2={r2:.2f}  (a=b=1 の素の予測の相関 {np.corrcoef(M[sel] @ [1, 1], y[sel])[0, 1]:.2f})")

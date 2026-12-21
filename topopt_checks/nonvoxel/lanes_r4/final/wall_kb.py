"""第4版と第14版の完成形を壁厚法 P1(wall4.p1)で測り直す。仕上げが採点の幅の数え方に合わせすぎて、実際の壁が薄くなっていないかを見る。
    python wall_kb.py <出力.json>      lanes/tilt の .venv
"""
import json, sys, time
from pathlib import Path
import numpy as np
import wall4  # noqa: F401  題材の登録も行う
from wall4 import p1, judge, cases4
HERE = Path(__file__).resolve().parent; DIRS = (HERE.parent / "loop/mac/out", HERE / "out")
PRE = ("s4-corec10", "q4-pH-hull", "q4-lsc9", "sE-corec10", "qE-pI-hull", "qE-lsc9")
CASES = [f"kb{i:02d}" for i in range(18)] + [f"k{i}" for i in range(1, 7)]
dst = Path(sys.argv[1]); rows = json.loads(dst.read_text(encoding="utf-8")) if dst.exists() else {}
for c in CASES:
    for m in PRE:
        tag = f"{m}_{c}_s0"
        if tag in rows: continue
        d = next((x for x in DIRS if (x / f"{tag}.score2.json").exists() and (x / f"{tag}.npz").exists()), None)
        if d is None: continue
        s = json.loads((d / f"{tag}.score2.json").read_text(encoding="utf-8"))
        if not s.get("valid"): continue
        kw = cases4.NEW[c]["kw"]; req, h = kw["min_width_mm"], kw["element_size_mm"]; t0 = time.time(); z = np.load(d / f"{tag}.npz")
        try: v, f = judge.finalized(c, z["vertices"], z["faces"]); r = p1(v, f, req, h / 4)
        except Exception as e: r = dict(error=f"{type(e).__name__}: {e}"[:200])  # noqa: BLE001
        r.update(method=m, case=c, req=req, product_w=s.get("min_width_mm"), vol=s.get("volume_mm3"), seconds=round(time.time() - t0, 1)); rows[tag] = r
        print(tag, {k: (round(x, 3) if isinstance(x, float) else x) for k, x in r.items() if k in ("thin", "area", "min_L", "product_w", "error")}, flush=True)
        dst.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")

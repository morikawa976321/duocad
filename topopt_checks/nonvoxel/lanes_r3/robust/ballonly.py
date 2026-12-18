"""今の方式の完成形に、最小幅の球だけを足す(傾いた荷重なし)。python ballonly.py <case> <形.npz> <出力.npz>"""
import json, sys, time
from pathlib import Path
import numpy as np
import peelplus as P
case, src, out = sys.argv[1:4]; own = case in P.cases4.NEW; d = np.load(src); p = P.T.load_case(case, None if own else "A"); t = time.perf_counter()
v, f, rec = P.fix_width(p, d["vertices"], d["faces"]); p.cleanup(); np.savez_compressed(out, vertices=v, faces=f)
Path(out).with_suffix(".json").write_text(json.dumps(dict(state="done", width=rec, search_seconds=round(time.perf_counter() - t, 1)), ensure_ascii=False, default=float), encoding="utf-8")

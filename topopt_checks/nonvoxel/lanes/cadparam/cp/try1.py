"""型を 1 つ選んで満応力の寸法決めを回し、メッシュと記録を out/ に書く(試行用)。

使い方: python cp/try1.py <case> <型> [iters] [json で節点の上書き]
"""
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as C
import cases
import frame as F

name, kind = sys.argv[1], sys.argv[2]
iters = int(sys.argv[3]) if len(sys.argv) > 3 else 6
over = json.loads(sys.argv[4]) if len(sys.argv) > 4 else {}
kw = json.loads(sys.argv[5]) if len(sys.argv) > 5 else {}
out = Path("out"); out.mkdir(exist_ok=True)
t0 = time.time()
case = C.load_case(name)
sp = F.Space(case)
fr = getattr(cases, kind)({k: tuple(v) for k, v in over.items()}, **kw)
dmin = case.min_width + 0.5
best, hist = F.size_frame(sp, fr, target_mpa=case.allowable / 2.0 * 0.98, dmin=dmin, dmax=16.0, iters=iters)
tag = f"{name}_{kind}"
if best:
    F.save_mesh(sp, best[0], out / f"{tag}.npz")
    F.dump(best[0], out / f"{tag}.json", volume=best[1], sf=best[2], hist=hist)
    print("BEST", round(best[1]), round(best[2], 3))
else:
    F.dump(fr, out / f"{tag}.json", hist=hist)
    print("NO PASS")
print("sec", round(time.time() - t0))
case.prob.cleanup()

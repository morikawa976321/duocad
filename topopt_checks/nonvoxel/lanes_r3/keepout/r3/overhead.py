"""自動の域を作る時間(auto_zones + zone_shapes)。探索の評価回数は手置きと同じなので、自動の除外が足す時間はこれだけ。
使い方: .venv/Scripts/python.exe r3/overhead.py <model.json> [<rules>]  (文書を開く時間は含めない。5回の最小と中央値)"""
import statistics, sys, time
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / "r3"))
from inspect_models import open_doc
from r3_rules import parse_rules
from duocad.topopt import auto_keepout as ak

model = sys.argv[1]; rules = parse_rules(sys.argv[2] if len(sys.argv) > 2 else "S2")
doc, tmp = open_doc(model)
ts = []
for _ in range(5):
    t0 = time.perf_counter()
    zones, notes = ak.auto_zones(doc, rules)
    shapes = ak.zone_shapes(zones)
    ts.append(time.perf_counter() - t0)
print(model, "zones", len(zones), "shapes", len(shapes), "min %.3f s median %.3f s" % (min(ts), statistics.median(ts)))

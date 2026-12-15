"""out/<tag>.json の形を評価して応力の高い所を出す。 python cp/diag.py <case> <tag> [tilt]"""
import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as C
import frame as F
case = C.load_case(sys.argv[1]); sp = F.Space(case)
fr = F.Frame.from_json(json.loads(Path(f"out/{sys.argv[2]}.json").read_text(encoding="utf-8"))["frame"])
tilt = float(sys.argv[3]) if len(sys.argv) > 3 else None
r = F.evaluate(sp, fr, tilt=tilt)
print("sf", round(r["sf"], 3), "vol", round(r["volume"]), "sf_tilt", r.get("sf_tilt"))
for p, v in F.hotspots(sp, r, 12):
    print(" ", p, v)
case.prob.cleanup()

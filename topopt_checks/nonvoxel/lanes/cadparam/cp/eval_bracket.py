"""開始値の形を 1 回評価して応力の高い所を出す。 python cp/eval_bracket.py <case> [json]"""
import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as C, frame as F, plate as PL, opt_bracket as O
from cases import DILUTION_KEEPOUTS
case = C.load_case(sys.argv[1]); sp = F.Space(case)
S = O.spec_dilution(case.min_width)
v = {s[0]: s[3] for s in S}
if len(sys.argv) > 2:
    v.update(json.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))["v"])
P = O.to_params(v, case.min_width)
phi = PL.bracket_field(sp, P, O.KEEP_BOXES["dilution"], DILUTION_KEEPOUTS)
r = F.evaluate_phi(sp, phi)
print("sf", round(r["sf"], 3), "vol", round(r["volume"]))
for p, val in F.hotspots(sp, r, 8):
    print(" ", tuple(float(x) for x in p), val)
F.save_phi(sp, phi, "out/tmp.npz")
case.prob.cleanup()

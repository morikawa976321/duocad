"""置ける所を全部埋めた形を、採点と同じ2つの格子で測る(その題材に合格形がありうるかの目安)。coresdf の .venv。
    python fullfill.py r00 r01 ...   -> full/<題材>.json"""
import json, sys, traceback
from pathlib import Path
import numpy as np
HERE = Path(__file__).resolve().parent; LAB = HERE.parents[1]; sys.path.insert(0, str(HERE)); import cases4, fixmem
p = LAB / "lanes/coresdf/r3"; sys.path.insert(0, str(p)); src = (p / "run_sdf.py").read_text(encoding="utf-8"); import core, geo, judge, fastfem, widthloc, sdf_v2
keep = list(sys.path); sys.path.insert(0, str(LAB / "lanes/tilt/r3")); import tiltlib; sys.path[:] = keep; fixmem.install()
import sdf_v3
for k, v in cases4.NEW.items(): core.CASES[k] = (v["model"], v["kw"])
g = {"__name__": "run_sdf_wrapped", "__file__": str(p / "run_sdf.py")}; exec(compile(src, str(p / "run_sdf.py"), "exec"), g)
for k, v in cases4.NEW.items(): g["CASES"][k] = (v["model"], v["kw"])
class Got(BaseException): pass
def catch(core_, ctx, **k): raise Got(ctx)
sdf_v3.core_to_phi = catch; O = HERE / "full"; O.mkdir(exist_ok=True)
for c in sys.argv[1:]:
    if (O / f"{c}.json").exists(): continue
    sys.argv = ["run_sdf.py", c, "--out", str(O / "_tmp.npz"), "--module", "sdf_v3"]
    try: g["main"](); print(c, "途中で止まらなかった"); continue
    except Got as e: ctx = e.args[0]
    except Exception: traceback.print_exc(); continue
    phi = np.minimum(np.where(ctx.keep_mask, np.maximum(ctx.phi_design, ctx.phi_keep), ctx.phi_design), ctx.phi_cap); ev = sdf_v3.RealEval(c, ctx.grid); r = ev(phi, factors=ev.fine, want_width=True, n_az=8); r.pop("v", 0); r.pop("f", 0)
    r["case"] = c; (O / f"{c}.json").write_text(json.dumps(r, ensure_ascii=False, default=float), encoding="utf-8"); print("FULL", c, r.get("ok"), r.get("reason"), round(r.get("vol") or 0), r.get("sf"), (r.get("width") or {}).get("status"), (r.get("width") or {}).get("min_width_mm"), flush=True)

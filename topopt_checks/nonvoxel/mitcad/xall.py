"""xrun と同じ検出(同じ関数・同じ種)に掛け、同じ .xb_s0.json に加えて全部の球を .xall.npz に残し、細い所の広さと、とがった縁を除いた細さを足す。 python xall.py <題材> <形.npz>"""
import json, sys, time
from pathlib import Path
import numpy as np
LAB = Path(__import__("os").environ["DUOCAD_LAB"]); sys.path.insert(0, str(LAB / "lanes/loop/diag21")); import xball; from xball import truewidth  # noqa
sys.path.insert(0, str(LAB / "lanes/final")); import cases4, fixmem  # noqa
sys.path.insert(0, str(LAB / "ref")); import score  # noqa
from duocad.topopt import finalize  # noqa
fixmem.install()
for k, v in cases4.NEW.items(): score.CASES[k] = (v["model"], v["kw"])
case, src = sys.argv[1], Path(sys.argv[2]).resolve(); t0 = time.time(); prob = score.load_case(case); um = truewidth.user_mesh(list(prob.keep_shapes) + list(prob.exclude_shapes), truewidth.user_box(prob)); mw = float(prob.resolved.min_width.requested_mm)
q = np.load(src); v, f = finalize.finalize(np.asarray(q["vertices"], float), np.asarray(q["faces"], np.int64), prob.keep_shapes, prob.exclude_shapes); v, f = np.asarray(v, float), np.asarray(f, np.int64)
out, info = xball.detect(v, f, mw, um=um, seed=0); out.sort(key=lambda x: x["w"]); R = lambda x: [round(float(y), 4) for y in x]
w, ang, kind, c = np.array([x["w"] for x in out]), np.array([x["ang"] for x in out]), np.array([x["kind"] for x in out]), np.array([x["c"] for x in out]).reshape(-1, 3)
np.savez(src.with_suffix(".xall.npz"), w=w, ang=ang, kind=kind, c=c)
T = v[f]; area = float(0.5 * np.linalg.norm(np.cross(T[:, 1] - T[:, 0], T[:, 2] - T[:, 0]), axis=1).sum()); per = area / max(info["face_pts"], 1); fa = kind == 0; par = ang >= 170      # 170° 以上 = 両側の面がほぼ平行(板・棒)。それ未満は、薄くなっていく縁を含む
s = dict(area=area, thin_area={str(t): round(float((fa & (w < t)).sum() * per), 1) for t in (5, 4.5, 4, 3, 2, 1)}, par_n=int(par.sum()), par_min=float(w[par].min()) if par.any() else None, par_area={str(t): round(float((fa & par & (w < t)).sum() * per), 1) for t in (5, 4.5, 4, 3, 2, 1)})
d = dict(case=case, shape=src.name, seed=0, req=mw, n=len(out), n_face=int(fa.sum()), n_edge=int((~fa).sum()), min=float(w[0]) if len(w) else None, wide=s, balls=[dict(w=round(x["w"], 4), c=R(x["c"]), p=R(x["p"]), q=R(x["q"]), ang=round(x["ang"], 2), kind=x["kind"]) for x in out[:300]], info=info, seconds=round(time.time() - t0, 1))
src.with_suffix(".xb_s0.json").write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8"); print(src.name, d["n"], d["min"], s, d["seconds"])

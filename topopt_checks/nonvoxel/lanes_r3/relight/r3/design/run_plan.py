"""設計候補の計画(JSON)を順に評価する。 <python> run_plan.py <plan.json>
plan: [{"case": "path600", "module": "path", "func": "two_bar_w", "factor": 3, "width": true, "tilt": false, "tag": "p6a",
        "cands": [{"name": "...", "kw": {...}}, ...]}, ...]
結果は標準出力(1候補1行 + 応力の高い所)と out/<tag>_<name>.npz。"""
import sys, json, importlib
from pathlib import Path
import numpy as np
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import geom as g, evaluate as ev  # noqa: E402

plan = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
out_dir = HERE.parent / "out"
out_dir.mkdir(exist_ok=True)
cases = {}
for grp in plan:
    name = grp["case"]
    if name not in cases:
        cases[name] = ev.Case(name)
    case = cases[name]
    fn = getattr(importlib.import_module(grp["module"]), grp["func"])
    for c in grp["cands"]:
        try:
            s = fn(**c["kw"])
            v, f = g.to_arrays(s)
            np.savez(out_dir / f"{grp['tag']}_{c['name']}.npz", vertices=v, faces=f)
            r = case.analyze(v, f, factor=grp.get("factor", 3), tilt=grp.get("tilt", False), width=grp.get("width", False))
            print(grp["tag"], c["name"], ev.fmt(r), flush=True)
        except Exception as e:  # noqa: BLE001
            print(grp["tag"], c["name"], "ERROR", str(e)[:300], flush=True)
for c in cases.values():
    c.close()

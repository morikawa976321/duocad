"""設計候補(関数 + 引数)を作って応力を見る。 <python> run_designs.py <case> <module> <func> <candidates.json> [--tilt] [--width] [--save tag]
candidates.json: [{"name": "...", "kw": {...}}, ...]  結果は out/<tag>_<name>.npz と標準出力へ。"""
import sys, json, importlib
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import geom as g, evaluate as ev  # noqa: E402

case_name, modname, funcname, cand_file = sys.argv[1:5]
flags = set(a for a in sys.argv[5:] if a.startswith("--"))
tag = sys.argv[sys.argv.index("--save") + 1] if "--save" in sys.argv else None
mod = importlib.import_module(modname)
fn = getattr(mod, funcname)
cands = json.loads(Path(cand_file).read_text(encoding="utf-8"))
case = ev.Case(case_name)
out_dir = HERE.parent / "out"
out_dir.mkdir(exist_ok=True)
for c in cands:
    try:
        s = fn(**c["kw"])
        v, f = g.to_arrays(s)
        if tag:
            import numpy as np
            np.savez(out_dir / f"{tag}_{c['name']}.npz", vertices=v, faces=f)
        r = case.analyze(v, f, tilt="--tilt" in flags, width="--width" in flags)
        print(c["name"], ev.fmt(r), flush=True)
    except Exception as e:  # noqa: BLE001
        print(c["name"], "ERROR", str(e)[:300], flush=True)
case.close()

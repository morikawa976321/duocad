import json, subprocess, sys, itertools
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
PY = str(ROOT / ".venv/Scripts/python.exe")
jobs = []
for model, spacings in (("topopt_idle_dilution_small.json", (2.0, 1.0)), ("topopt_idle_path_small.json", (2.0, 1.0))):
    for sp in spacings:
        for rs in ("S0", "S1", "S2", "S2+L4", "S2+LI", "S2+NL"):
            jobs.append((model, sp, rs))
for model, spacings in (("hanger_bar_attachment_200n.json", (3.969, 2.0)), ("hanger_bar_attachment.json", (3.969,)), ("hanger_test.json", (3.969,))):
    for sp in spacings:
        for rs in ("S0", "S1", "S2", "S2+NL"):
            jobs.append((model, sp, rs))
only = sys.argv[1] if len(sys.argv) > 1 else ""
for model, sp, rs in jobs:
    if only and only not in model:
        continue
    out = ROOT / "r3/out/zones" / f"{model[:-5]}__{sp}__{rs.replace('+','_')}.json"
    if out.exists():
        continue
    r = subprocess.run([PY, str(ROOT / "r3/eval_zones.py"), model, str(sp), rs, "--json", str(out)], capture_output=True, text=True, cwd=ROOT)
    print(model, sp, rs, "rc", r.returncode, (r.stderr or "")[-300:] if r.returncode else "", flush=True)

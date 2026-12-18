"""queue.jsonl を作る/足す: python r3/mkqueue.py <cond,cond..> <cfg,cfg..> [coarse_mem finish_mem]"""
import json, sys
from pathlib import Path
conds, cfgs = sys.argv[1].split(","), sys.argv[2].split(",")
cm = float(sys.argv[3]) if len(sys.argv) > 3 else 2.0
fm = float(sys.argv[4]) if len(sys.argv) > 4 else 5.5
short = {"dilution120": "d120", "dilution300": "d300", "path600": "p600", "path3000": "p3000", "hanger90": "h90"}
q = Path(__file__).resolve().parent / "queue.jsonl"
have = {json.loads(l)["name"] for l in q.read_text(encoding="utf-8").splitlines() if l.strip()} if q.exists() else set()
py = ".venv/Scripts/python.exe"
rows = []
for cfg in cfgs:
    for c in conds:
        n = f"lshybrid-{short[c]}-{cfg}"
        tag = f"{c}__{cfg}"
        rows.append(dict(name=n + "-c", mem=cm, threads=2, cmd=[py, "r3/ls/ms.py", c, cfg, "--stage", "coarse"]))
        rows.append(dict(name=n + "-f", mem=fm, threads=2, cmd=[py, "r3/ls/ms.py", c, cfg, "--stage", "finish"], after=n + "-c"))
with open(q, "a", encoding="utf-8") as f:
    for r in rows:
        if r["name"] not in have:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
print(len(rows), "rows")

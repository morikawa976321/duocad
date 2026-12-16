"""手設計の探索(r3/design/search2.py)の最良を score2 で採った結果にする。 <python> score_designs.py <plan.json> [<job名>]
探索の最良 npz が出るか、job が終わるまで待つ。採点結果は r3/scores/NOCLIP-<tag>_<case>.json(切らない: 設計が置けない所を避けているか採点が見る)"""
import json, subprocess, sys, time
from pathlib import Path
HERE = Path(__file__).resolve().parent
plan = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
job = sys.argv[2] if len(sys.argv) > 2 else None
LAB = HERE.parents[2]
for spec in plan:
    tag, case = spec["tag"], spec["case"]
    npz = HERE / "out" / f"{tag}_best.npz"
    sj = HERE / "scores" / f"NOCLIP-{tag}_{case}.json"
    if sj.exists():
        continue
    for _ in range(360):
        if npz.exists():
            break
        if job:
            jj = LAB / "jobs" / f"{job}.json"
            if jj.exists() and json.loads(jj.read_text(encoding="utf-8")).get("state") in ("done", "killed", "dead"):
                break
        time.sleep(10)
    if not npz.exists():
        print("no best shape for", tag, flush=True)
        continue
    r = subprocess.run([sys.executable, str(HERE / "rescore1.py"), f"NOCLIP-{tag}", case, str(npz)], cwd=HERE.parent)
    print("scored", tag, r.returncode, flush=True)

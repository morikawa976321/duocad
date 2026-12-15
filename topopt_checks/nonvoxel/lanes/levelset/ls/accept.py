"""候補 ls_out/cand_<case>.npz を採点し、合格かつ今の提出物より体積が小さければ submissions/ へ差し替える。"""
import json, shutil, subprocess, sys
from pathlib import Path
root = Path(__file__).resolve().parents[1]
case = sys.argv[1]
cand, sub = root / "ls_out" / f"cand_{case}.npz", root / "submissions" / f"{case}.npz"
out = root / "ls_out" / f"score_cand_{case}.json"
subprocess.run([sys.executable, str(root.parents[1] / "ref" / "score.py"), case, str(cand), "--json", str(out)],
               check=True, stdout=subprocess.DEVNULL)
new = json.loads(out.read_text(encoding="utf-8"))
cur_path = root / "ls_out" / f"score_{case}.json"
cur = json.loads(cur_path.read_text(encoding="utf-8")) if cur_path.exists() and sub.exists() else None
better = new["valid"] and (cur is None or not cur["valid"] or new["volume_mm3"] < cur["volume_mm3"])
if better:
    shutil.copy(cand, sub)
    shutil.copy(out, cur_path)
keys = ("valid", "reasons", "volume_mm3", "safety_factor", "sf_tilt15_worst", "min_width_mm")
print(case, "採用" if better else "不採用", {k: new.get(k) for k in keys})

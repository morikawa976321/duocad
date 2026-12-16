"""score2 を荷重倍率を変えて呼ぶ(path3000 を軽い荷重で採点する用。ref は読むだけで書き換えない)。

使い方: .venv/Scripts/python.exe r3/score_scaled.py <case> <load_scale> <形.npz> --json out.json
"""
import json, sys
from pathlib import Path
import numpy as np
sys.path.insert(0, "<lab>/ref")
import score, score2  # noqa: E402

case, scale, mesh = sys.argv[1:4]
out_json = sys.argv[sys.argv.index("--json") + 1] if "--json" in sys.argv else None
model, kw = score.CASES[case]
score.CASES[case] = (model, dict(kw, load_scale=float(scale)))
d = np.load(mesh)
res = score2.score2(case, d["vertices"], d["faces"])
res["load_scale_used"] = float(scale)
text = json.dumps(res, ensure_ascii=False, indent=2, default=float)
print(text)
if out_json:
    Path(out_json).write_text(text, encoding="utf-8")

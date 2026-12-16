"""原点ずらし 7 通りの揺れ: ボクセル 0.667 mm(vox_shift)と切断セル Q1 h=1 γ=1e-3(real_all --shifts)。  python summ_jitter.py"""
import json
from pathlib import Path

OUT = Path(__file__).resolve().parent / "out"
for shape in ("dil120_A", "dil120_L2", "path600_L2"):
    v = OUT / f"vox_shift_{shape}.json"
    c = OUT / f"real_{shape}_q1h1g3_shifts.json"
    q2 = OUT / f"real_{shape}_q2h2g4_shifts.json"
    line = [shape]
    if v.exists():
        sf = [r["sf"] for r in json.loads(v.read_text(encoding="utf-8"))]
        line.append(f"voxel0.667 n={len(sf)} min={min(sf):.3f} max={max(sf):.3f} spread={(max(sf) / min(sf) - 1) * 100:.1f}%")
    for tag, p in (("cutQ1", c), ("cutQ2", q2)):
        if p.exists():
            rows = json.loads(p.read_text(encoding="utf-8"))
            for k in ("S", "T", "X", "T_PM"):
                x = [r["reading"][k]["sf"] for r in rows]
                line.append(f"{tag}-{k} n={len(x)} min={min(x):.3f} max={max(x):.3f} spread={(max(x) / min(x) - 1) * 100:.1f}%")
    print(" | ".join(line))

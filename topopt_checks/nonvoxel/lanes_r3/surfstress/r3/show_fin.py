"""仕上げ(finish_fine.py)の結果を並べる。  python r3/show_fin.py [接頭辞]"""
import json
import sys
from pathlib import Path

OUT = Path(__file__).resolve().parent / "out"
prefix = sys.argv[1] if len(sys.argv) > 1 else "fin_"
for p in sorted(OUT.glob(f"{prefix}*.json")):
    if p.stem.endswith("_score2"):
        continue
    d = json.loads(p.read_text(encoding="utf-8"))
    if "start_sf" not in d:
        continue
    sc = OUT / f"{p.stem}_score2.json"
    s = json.loads(sc.read_text(encoding="utf-8")) if sc.exists() else {}
    removed = 100 * (1 - d["end_cells"] / d["start_cells"])
    print(f"{p.stem:24s} idx={d['index']:3d} rank={d['rank']:6s} start_sf={d['start_sf']:.3f} end_sf={d['end_sf']:.3f} "
          f"cells {d['start_cells']}->{d['end_cells']} ({removed:.1f}% 軽い) solves={d['solves']} fine_s={d['fine_seconds']:.0f} "
          f"| score2 vol={s.get('volume_mm3', float('nan')):.0f} sf667={s.get('safety_factor', float('nan')):.3f} "
          f"sf500={s.get('safety_factor_fine', float('nan')):.3f} width={s.get('min_width_mm', float('nan')):.2f} reasons={s.get('reasons')}")

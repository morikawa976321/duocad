"""case ごとに、score2 を通った形を体積の軽い順に並べる(通らなかった形は、落ちた項目つきで軽い順の上位だけ)。"""
import json
from pathlib import Path
HERE = Path(__file__).resolve().parent
rows = {}
for p in sorted((HERE / "scores").glob("*.json")):
    r = json.loads(p.read_text(encoding="utf-8"))
    rows.setdefault(r["case"], []).append(r)
for case, rs in sorted(rows.items()):
    ok = sorted([r for r in rs if r.get("valid")], key=lambda r: r["volume_mm3"])
    ng = sorted([r for r in rs if not r.get("valid") and r.get("volume_mm3")], key=lambda r: r["volume_mm3"])
    print(f"== {case}  合格 {len(ok)} / 全 {len(rs)}")
    for r in ok[:6]:
        print(f"  OK  {r['tag']:34s} {r['volume_mm3']:8.0f}  sf {r['safety_factor']:.2f}/{r['safety_factor_fine']:.2f}  w {r['min_width_mm']:.2f}")
    for r in ng[:5]:
        print(f"  NG  {r['tag']:34s} {r['volume_mm3']:8.0f}  sf {r.get('safety_factor') or 0:.2f}/{r.get('safety_factor_fine') or 0:.2f}  w {r.get('min_width_mm') or 0:.2f}  {','.join(r['reasons'])[:50]}")

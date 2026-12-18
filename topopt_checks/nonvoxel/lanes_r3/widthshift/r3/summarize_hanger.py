"""hanger90 を原点ずらしで探索した形(out/shift/hanger90_<ずらし>.json)の採点を並べる。使い方: python r3/summarize_hanger.py"""
import json
from pathlib import Path

OUT = Path(__file__).resolve().parent / "out"
print("| ずらし | 体積 mm³ | 安全率 | 15°最悪 | 最小幅 | 細い点 | 理由(不合格) | 探索秒 | 評価回数 |")
print("|---|---|---|---|---|---|---|---|---|")
for tag in ("s0", "x10", "c05"):
    d = json.loads((OUT / "score" / f"hanger90_{tag}.json").read_text(encoding="utf-8"))
    p = OUT / "shift" / f"hanger90_{tag}.json"
    s = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    print(f"| {tag} | {d['volume_mm3']:.0f} | {d['safety_factor']:.3f} | {d['sf_tilt15_worst']:.3f} | {d['min_width_mm']:.2f} | {d['thin_points']} | "
          f"{','.join(d['reasons'])} | {s.get('search_seconds', '-')} | {s.get('evaluations', '-')} |")

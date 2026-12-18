"""ループの出力の一覧(score2 の JSON、切断セル Q2 の最終確認、所要秒)。  python summ_loops.py"""
import json
from pathlib import Path

OUT = Path(__file__).resolve().parent / "out"
for p in sorted(OUT.glob("score2_*.json")):
    tag = p.stem[len("score2_"):]
    d = json.loads(p.read_text(encoding="utf-8"))
    line = [tag, f"vol={d.get('volume_mm3', 0):.0f}", f"sf0.667={d.get('safety_factor', 0):.3f}", f"sf0.5={d.get('safety_factor_fine') or 0:.3f}",
            f"15deg={d.get('sf_tilt15_worst') or 0:.3f}", f"minw={d.get('min_width_mm') or 0:.2f}({d.get('min_width_requested_mm')})",
            f"valid={d.get('valid')}", f"reasons={d.get('reasons')}"]
    q = OUT / f"real_{tag}_q2h2g4.json"
    if q.exists():
        r = json.loads(q.read_text(encoding="utf-8"))[0]
        rd = r["reading"]
        line.append("cutQ2 " + " ".join(f"{k}={rd[k]['sf']:.3f}" for k in ("S", "T", "X", "T_PM") if k in rd) + f" ({r['seconds']}s)")
    s = OUT / "ls2" / f"{tag}_stat.json"
    if s.exists():
        st = json.loads(s.read_text(encoding="utf-8"))
        line.append(f"loop {st['seconds']}s cut_calls={list(st['cut_calls'].values())}")
    print(" | ".join(line))

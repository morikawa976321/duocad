"""out/ の全 run を 1 行ずつ表にする(体積は score2 の値)。  python r3/summarize.py [接頭辞]"""
import json, sys, re
from pathlib import Path
OUT = Path(__file__).parent / "out"
pre = sys.argv[1] if len(sys.argv) > 1 else ""
print(f"{'tag':28s} {'valid':5s} {'vol':>7s} {'sf0.667':>7s} {'sf0.5':>6s} {'minw':>5s} | {'best2':>6s} {'sf2':>5s} {'feas':>4s} | {'off0vol':>7s} {'final':>6s} | {'sec':>4s} {'search':>6s}")
for p in sorted(OUT.glob(f"{pre}*_time.json")):
    tag = p.name[:-len("_time.json")]
    t = json.loads(p.read_text(encoding="utf-8"))
    s2p = OUT / f"{tag}_s2.json"
    s = json.loads(s2p.read_text(encoding="utf-8")) if s2p.exists() else {}
    i = t["info"]; b = i.get("best2", {})
    off0 = next((v for l, sf, v in i.get("finisher", []) if l == "off=+0.000"), float("nan"))
    print(f"{tag:28s} {str(s.get('valid')):5s} {s.get('volume_mm3', float('nan')):7.0f} {s.get('safety_factor') or 0:7.3f} {s.get('safety_factor_fine') or 0:6.3f} "
          f"{s.get('min_width_mm') or 0:5.2f} | {b.get('vol', float('nan')):6.0f} {b.get('sf', float('nan')):5.2f} {str(b.get('feasible'))[0]:>4s} | "
          f"{off0:7.0f} {i.get('final_vol', float('nan')):6.0f} | {t['seconds']:4.0f} {t.get('search_seconds', 0):6.0f}")

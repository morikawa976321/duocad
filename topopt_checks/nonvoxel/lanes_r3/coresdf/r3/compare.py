"""v2c(と p0 / pf)を、今の方式とレベルセット2回目に並べる。今の方式・LS2 の数字は briefs/r3/_common.md と coresdf.md から。"""
import json
from pathlib import Path

OUT = Path(__file__).resolve().parent / "out"
PEEL = {"dilution120": (15091, 2.13, 1.28, 2.28), "dilution300": (19524, 2.21, 1.48, 2.10), "path600": (10403, 3.07, 0.95, 4.22)}
LS2 = {"dilution120": 13334, "dilution300": 18423, "path600": 11905}
for case in PEEL:
    pv, psf, ptilt, pw = PEEL[case]
    print(f"{case}: 今の方式 {pv:,} / {psf} / {ptilt} / {pw}   LS2 {LS2[case]:,}")
    for tag in ("p0", "pf2", "v2c", "v2c10", "v2c25", "v2c35", "v2c45", "v2c5"):
        p = OUT / f"{tag}_{case}.score.json"
        if not p.exists():
            continue
        sc = json.loads(p.read_text(encoding="utf-8"))
        if "volume_mm3" not in sc:
            continue
        v = sc["volume_mm3"]
        print(f"  {tag:6s} {'通る' if sc['valid'] else '落ち ' + ','.join(sc['reasons']):12s} {v:8,.0f}  今の方式比 {100 * (v / pv - 1):+5.1f}%  LS2比 {100 * (v / LS2[case] - 1):+5.1f}%  "
              f"sf {sc['safety_factor']:.2f}/{sc.get('safety_factor_fine') or 0:.2f}  15° {sc.get('sf_tilt15_worst') or 0:.2f}")

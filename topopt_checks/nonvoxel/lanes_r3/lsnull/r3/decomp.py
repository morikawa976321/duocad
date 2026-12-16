"""散らばりの原因の分離: 最終体積(score2)の散らばりのうち、探索の段(1 mm 段の最良)・仕上げのオフセット・幅の修理が何割か。
   最終体積 = best2 + (仕上げで増えた分)。分散の分解は 共分散で按分する(各成分と最終体積の共分散 / 最終体積の分散)。
   python r3/decomp.py [接頭辞]"""
import json, re, sys
from pathlib import Path
import numpy as np
OUT = Path(__file__).parent / "out"
pre = sys.argv[1] if len(sys.argv) > 1 else "quant"

def comps(tag):
    L = (OUT / f"{tag}.log").read_text(encoding="utf-8").splitlines()
    best2 = next(float(m.group(1)) for l in L if (m := re.search(r"段の最良 vol=(\d+)", l)))
    offs = {}
    for l in L:
        m = re.search(r"off=([+-]\d\.\d+)(\+補強\d)? vol=\s*(\d+)", l)
        if m and not m.group(2) and m.group(1) not in offs:
            offs[m.group(1)] = float(m.group(3))
    m = None
    for l in reversed(L):
        m = re.search(r"仕上げ: off=([+-]\d\.\d+)(\+補強\d)? 材料 (\d+)", l)
        if m:
            break
    off, final = m.group(1), float(m.group(3))
    off0 = offs["+0.000"]
    chosen = offs.get(off, final)
    return dict(best2=best2, up=off0 - best2, offset=chosen - off0, width=final - chosen,
                score2=json.loads((OUT / f"{tag}_s2.json").read_text(encoding="utf-8"))["volume_mm3"], tag=tag)

for case in ("dilution120", "dilution300", "path600"):
    rows = [comps(p.stem[:-3]) for p in sorted(OUT.glob(f"{pre}_{case}_S*_s2.json"))]
    if len(rows) < 3:
        continue
    f = np.array([r["score2"] for r in rows])
    tot = np.array([r["best2"] + r["up"] + r["offset"] + r["width"] for r in rows])
    print(f"{case}: n={len(rows)} score2 mean={f.mean():.0f} std={f.std(ddof=1):.0f} ({f.std(ddof=1)/f.mean()*100:.1f}%)")
    for k, lab in (("best2", "1 mm 段の最良"), ("up", "0.667 mm に上げた差(オフセット0)"), ("offset", "仕上げのオフセット"), ("width", "幅の修理・補強")):
        x = np.array([r[k] for r in rows])
        share = np.cov(x, tot)[0, 1] / np.var(tot, ddof=1) if np.var(tot, ddof=1) > 0 else float("nan")
        print(f"   {lab:22s} 平均 {x.mean():7.0f}  std {x.std(ddof=1):6.0f}  最終の分散への寄与 {share*100:5.0f}%")

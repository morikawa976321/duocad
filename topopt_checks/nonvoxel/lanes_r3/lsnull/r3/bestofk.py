"""「K 通りの設定で解いて、合格のうち最軽量を採る」の期待値と時間(順に解く)。 python r3/bestofk.py <方式の接頭辞>
   期待値 = 設定 S0.. から K 個を選ぶ全組み合わせの平均(全部不合格の組み合わせは数えず、その割合を併記)。
   時間 = 1 本の壁時計(search + 仕上げ + score2 を含まない = *_time.json の seconds)の平均 × K。"""
import itertools, json, sys
from pathlib import Path
import numpy as np
OUT = Path(__file__).parent / "out"
pre = sys.argv[1] if len(sys.argv) > 1 else "quant"
for case in ("dilution120", "dilution300", "path600"):
    runs = []
    for p in sorted(OUT.glob(f"{pre}_{case}_S*_s2.json")):
        tag = p.stem[:-3]
        s2 = json.loads(p.read_text(encoding="utf-8"))
        tm = OUT / f"{tag}_time.json"
        if not tm.exists():
            continue
        runs.append((float(s2["volume_mm3"]) if s2.get("valid") else None, json.loads(tm.read_text(encoding="utf-8"))["seconds"]))
    if len(runs) < 3:
        continue
    sec = np.mean([r[1] for r in runs])
    print(f"{pre} {case}: n={len(runs)} 1 本あたり平均 {sec:.0f} s")
    for K in range(1, len(runs) + 1):
        vals, none = [], 0
        for sub in itertools.combinations(range(len(runs)), K):
            ok = [runs[i][0] for i in sub if runs[i][0] is not None]
            if ok:
                vals.append(min(ok))
            else:
                none += 1
        print(f"   K={K}: 期待値 {np.mean(vals):7.0f}  最悪 {max(vals):7.0f}  全不合格の組 {none}/{none + len(vals)}  時間 {K * sec:5.0f} s")

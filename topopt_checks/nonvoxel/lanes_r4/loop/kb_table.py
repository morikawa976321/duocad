"""未見の 18 題材の、題材ごとの表(markdown)と、3 系統の中で一番軽い形との比。読む先は mac/out だけ。
python kb_table.py <剥がし,芯骨格,レベルセット> [比べる前の版 3 つ]"""
import sys
from pathlib import Path
import numpy as np, cmp
cmp.DIRS[:] = [Path(__file__).resolve().parent / "mac/out"]
NEW = sys.argv[1].split(","); OLD = sys.argv[2].split(",") if len(sys.argv) > 2 else None; CS = [f"kb{i:02d}" for i in range(18)]; LAB = ("剥がし", "芯骨格", "レベルセット")
g = lambda m, c: cmp.one(f"{m}_{c}_s0")
ran = lambda r: r["ok"] or not {"未", "採点前"} & set(r["why"])
N = {(m, c): g(m, c) for m in NEW for c in CS}; O = {(m, c): g(m, c) for m in OLD or [] for c in CS}
s = lambda r: f"{r['vol'] / 1000:.1f}" if r["ok"] else ("—" if not ran(r) else "×")
full = [c for c in CS if all(ran(N[m, c]) for m in NEW)]; print(f"3 系統とも流した題材 {len(full)}/18")
print("| 題材 | " + " | ".join(LAB) + " | 一番軽い |\n|---|---|---|---|---|")
for c in full:
    ok = {l: N[m, c]["vol"] for l, m in zip(LAB, NEW) if N[m, c]["ok"]}
    print(f"| {c} | " + " | ".join((s(O[OLD[i], c]) + " → " if OLD else "") + s(N[m, c]) for i, m in enumerate(NEW)) + f" | {min(ok, key=ok.get) if ok else 'なし'} |")
best = {c: min([N[m, c]["vol"] for m in NEW if N[m, c]["ok"]], default=None) for c in full}
for l, m in zip(LAB, NEW):
    r = np.array([N[m, c]["vol"] / best[c] for c in full if N[m, c]["ok"]]); p = sum(N[m, c]["ok"] for c in full)
    if len(r): print(f"{l}: 合格 {p}/{len(full)}、一番軽い {int((r == 1).sum())} 題材、2% 以内 {int((r <= 1.02).sum())}、一番軽い形との比 中央 {np.median(r):.3f} 平均 {r.mean():.3f} 最悪 {r.max():.3f}")
for i in range(3):      # 1 系統を外したときの損
    k = [m for j, m in enumerate(NEW) if j != i]; r = [min([N[m, c]["vol"] for m in k if N[m, c]["ok"]], default=np.inf) / best[c] for c in full if best[c]]
    if r: print(f"{LAB[i]}を外すと: 一番軽い形が 平均 {np.mean(r):.3f} 倍、最悪 {max(r):.3f} 倍")

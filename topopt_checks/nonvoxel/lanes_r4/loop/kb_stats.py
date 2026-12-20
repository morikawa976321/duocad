"""未見の 18 題材で、同じ系統の版どうしの体積の比(新/旧)を題材ごとに取り、中央・幾何平均・題材を単位にした 95% 区間を出す。
両方が合格した題材だけを数える。python kb_stats.py <旧:新,...> [題材...]   読む先は mac/out だけ(機械を混ぜない)。"""
import sys
from pathlib import Path
import numpy as np, cmp
cmp.DIRS[:] = [Path(__file__).resolve().parent / "mac/out"]
cs = sys.argv[2:] or [f"kb{i:02d}" for i in range(18)]; rng = np.random.default_rng(0)
for pair in sys.argv[1].split(","):
    a, b = pair.split(":"); A, B = ({c: cmp.one(f"{m}_{c}_s0") for c in cs} for m in (a, b)); ran = [c for c in cs if not {"未", "採点前"} & set(A[c]["why"] if not A[c]["ok"] else []) and not {"未", "採点前"} & set(B[c]["why"] if not B[c]["ok"] else [])]
    both = [c for c in ran if A[c]["ok"] and B[c]["ok"]]; pa, pb = (sum(x[c]["ok"] for c in ran) for x in (A, B))
    print(f"{a} → {b}: 合格 {pa}→{pb} / 両方流した {len(ran)} 題材、両方合格 {len(both)}")
    if not both: continue
    l = np.log([B[c]["vol"] / A[c]["vol"] for c in both]); bs = np.exp(l[rng.integers(0, len(l), (10000, len(l)))].mean(1)); r = np.exp(l)
    print(f"   体積の比 中央 {np.median(r):.3f} 幾何平均 {np.exp(l.mean()):.3f} (95% 区間 {np.quantile(bs, .025):.3f}〜{np.quantile(bs, .975):.3f}) 最小 {r.min():.3f} 最大 {r.max():.3f} 軽くなった {int((r < 0.99).sum())} 同じ(±1%) {int((abs(r - 1) <= 0.01).sum())} 重くなった {int((r > 1.01).sum())}")
    print("  ", " ".join(f"{c[2:]}:{x:.2f}" for c, x in zip(both, r)), "| 片方だけ合格:", {c: (A[c]["why"] or B[c]["why"])[0][:40] for c in ran if A[c]["ok"] != B[c]["ok"]})

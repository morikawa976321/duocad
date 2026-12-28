"""骨組みの「細い割合」で方式を 1 つ選んだときの当たり方と損。選び方は結果を見る前に決めた(一番高いものを採る)。"""
import re, sys, collections, numpy as np; sys.path.insert(0, "../loop")
import json; from pathlib import Path
S = collections.defaultdict(dict)
for f in ("old/len_stat_k.txt", "old/len_stat_psi.txt", "old/len_stat_skel_kb.txt"):
    for l in open(f, encoding="utf-8", errors="replace"):
        m = re.match(r"(k\w+) (\S+)\s+体積\s+(\d+) 保持の外\s+(\d+) 長さ\s+(\d+).*<5.8mm ([\d.]+)", l)
        if m and not (f.endswith("_k.txt") and m[2] in ("lsc9", "pI-hull")): S[m[1]][m[2]] = dict(V=int(m[3]), O=int(m[4]), L=int(m[5]), thin=float(m[6]))
def fin(d, tag):
    p = Path(d) / f"{tag}.score2.json"
    if not p.exists(): return None
    j = json.loads(p.read_text(encoding="utf-8")); return j["volume_mm3"] if j["valid"] else np.inf
def go(name, d, cases, lines):
    rows = []
    for c in cases:
        x = [(k, S[c].get(s), fin(d, f"{t}_{c}_s0")) for k, s, t in lines]
        if any(a is None or b is None for _, a, b in x): continue
        rows.append((c, x))
    print(f"\n{name}: {len(rows)} 題材")
    rules = {"細い割合が最高": lambda x: max(x, key=lambda q: q[1]["thin"]), "骨組みの体積が最小": lambda x: min(x, key=lambda q: q[1]["V"]), "中心線が最長": lambda x: max(x, key=lambda q: q[1]["L"]), **{f"いつも{k}": (lambda x, k=k: next(q for q in x if q[0] == k)) for k, _, _ in lines}}
    for r, f in rules.items():
        q = [f(x)[2] / min(y[2] for y in x) for _, x in rows]; print(f"  {r:12s} 当たり {sum(a < 1.0005 for a in q)} 平均 {np.mean(q):.3f} 最悪 {max(q):.3f}  " + " ".join(f"{c[1:] if c[1]=='b' else c}:{f(x)[0][0]}{a:.2f}" for (c, x), a in zip(rows, q) if a > 1.0005))
    return rows
K = [f"k{i}" for i in range(1, 7)]; B = [f"kb{i:02d}" for i in range(18)]
go("k1〜k6 第14版(規則を見つけた題材)", "out", K, [("芯", "corec10", "sE-corec10"), ("剥", "pI-hull", "qE-pI-hull"), ("レ", "lsc9", "qE-lsc9")])
go("kb 第4版", "../loop/mac/out", B, [("芯", "corec10", "s4-corec10"), ("剥", "pH-hull", "q4-pH-hull"), ("レ", "lsc9", "q4-lsc9")])
go("kb 第14版", "../loop/mac/out", B, [("芯", "corec10", "sE-corec10"), ("剥", "pI-hull", "qE-pI-hull"), ("レ", "lsc9", "qE-lsc9")])

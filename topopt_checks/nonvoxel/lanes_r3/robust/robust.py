"""堅牢さの集計。PROTOCOL.md の順に出す。robust.json に保存。python robust.py [--fix]"""
import json, math, sys
from pathlib import Path
import numpy as np
from collect4 import one, H, O, rd
R = [f"r{i:02d}" for i in range(32)]; X = ["shelf4", "hook4", "stand4", "twist4"]
def wilson(k, n, z=1.96):
    if not n: return (0, 1)
    p = k / n; d = 1 + z * z / n; c = (p + z * z / 2 / n) / d; h = z * math.sqrt(p * (1 - p) / n + z * z / 4 / n / n) / d; return (max(0, c - h), min(1, c + h))
def mcnemar(a, b):
    m, n = sum(x and not y for x, y in zip(a, b)), sum(y and not x for x, y in zip(a, b)); k = min(m, n); t = m + n
    return m, n, (min(1.0, 2 * sum(math.comb(t, i) for i in range(k + 1)) / 2 ** t) if t else 1.0)
def table(methods, cases):
    return {m: {c: one(f"{m}_{c}_s0") for c in cases} for m in methods}
def summary(T, cases, methods):
    done = [c for c in cases if all(T[m][c]["why"] not in (["未"], ["採点前"]) for m in methods)]; best = {c: min([T[m][c]["vol"] for m in methods if T[m][c]["ok"]] or [None], key=lambda v: v or 9e9) for c in done}; S = {}
    for m in methods:
        g = [T[m][c] for c in done]; k = sum(r["ok"] for r in g); rat = [T[m][c]["vol"] / best[c] for c in done if T[m][c]["ok"]]; t = [r["t15f"] for r in g if r.get("t15f")]; w = [r["w"] / r["req"] for r in g if r.get("w")]; sf = [min(r["sf"], r["sf05"] or 9) for r in g if r.get("sf")]
        S[m] = dict(n=len(done), ok=k, ci=wilson(k, len(done)), noshape=sum(r["why"] == ["形なし"] for r in g), ratio=sorted(rat), med=float(np.median(rat)) if rat else None, worst=max(rat) if rat else None, within15=sum(x <= 1.5 for x in rat), t15=[float(np.min(t)), float(np.percentile(t, 10)), float(np.median(t))] if t else None, t15_ge1=sum(x >= 1 for x in t), wmin=min(w) if w else None, sfmin=min(sf) if sf else None, why={})
        for r in g:
            for q in r["why"] if not r["ok"] else []: S[m]["why"][q.split(":")[0]] = S[m]["why"].get(q.split(":")[0], 0) + 1
    return done, best, S
N = [f"r{i:02d}" for i in range(32, 56)]
if __name__ == "__main__":
    old, new = ["peel", "plus", "core", "ls", "lsc"] + sys.argv[1:], ["peel", "plus", "plus2", "core", "corec", "lsc"]; T = table(sorted(set(old + new)), R + N + X); out = {}
    for name, cs, ms in (("はじめ32", R, old), ("新しい24", N, new), ("手作り4", X, ["peel", "plus", "core", "ls", "lsc"])):
        done, best, S = summary(T, cs, ms); out[name] = dict(done=done, best=best, S=S); print(f"== {name}: 全方式そろった題材 {len(done)}")
        for m in ms:
            s = S[m]; ok = [T[m][c] for c in done if T[m][c]["ok"]]; s["tilt"] = {k: sum((r.get("t15f") or 0) >= k for r in ok) for k in (1, 1.5, 2)}; s["tnone"] = sum(not r.get("t15f") for r in ok)
            print(f"{m:6} 合格 {s['ok']}/{s['n']} [{s['ci'][0]:.0%}-{s['ci'][1]:.0%}] 形なし {s['noshape']} 1.5倍以内 {s['within15']} 倍率 中央 {s['med'] and round(s['med'], 2)} 最悪 {s['worst'] and round(s['worst'], 2)} 合格かつ15° {s['tilt']} 15°の値なし {s['tnone']} 15°(不合格も) {s['t15']} 理由 {s['why']}")
        s = {}
        for a in range(len(ms)):
            for b in range(a): s[f"{ms[a]}/{ms[b]}"] = mcnemar([T[ms[a]][c]["ok"] for c in done], [T[ms[b]][c]["ok"] for c in done])
        out[name]["mcnemar"] = s; print("  ", {k: (v[0], v[1], round(v[2], 4)) for k, v in s.items()})
    f = lambda r: (f"{r['vol'] / 1000:6.1f}{'○' if r['ok'] else '×'}" if r.get("vol") else ("  形なし" if r["why"] == ["形なし"] else "   ―  "))
    for c in R + N + X: print(c, *[f"{m}:{f(T[m][c])}" for m in ["peel", "plus", "plus2", "core", "corec", "ls", "lsc"] if m in T])
    out["T"] = T; (H / "robust.json").write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")

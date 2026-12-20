"""改善ループの比較表。方式ごとの結果(score2・tilt)を out/ と out_x/ から読み、題材ごとに並べる。
python cmp.py [--dir <out>] <方式,...> <題材...>   方式名はタグの頭(例 lsc2 / corec / pA-hull)。"""
import json, sys
from pathlib import Path
import numpy as np
F = Path(__file__).resolve().parents[1] / "final"; DIRS = [F / "out", F / "out_x", Path(__file__).resolve().parent / "out"]
rd = lambda p: json.loads(p.read_text(encoding="utf-8"))
def one(tag):
    for d in DIRS:
        s = d / f"{tag}.score2.json"
        if s.exists():
            s = rd(s); t = d / f"{tag}.tilt.json"; t = rd(t).get("factor3", {}) if t.exists() else {}
            tm = d / f"{tag}_time.json"
            return dict(ok=s["valid"], why=s["reasons"], vol=s.get("volume_mm3"), sf=s.get("safety_factor"), sf05=s.get("safety_factor_fine"), t15=(t.get("cone") or {}).get("15"), w=s.get("min_width_mm"), req=s.get("min_width_requested_mm"))
        for n in (f"{tag}.json", f"{tag}.npz"):
            if (d / n).exists(): return dict(ok=False, why=["形なし"] if n.endswith("json") else ["採点前"])
    return dict(ok=False, why=["未"])
def run(ms, cs):
    T = {m: {c: one(f"{m}_{c}_s0") for c in cs} for m in ms}
    best = {c: min([T[m][c]["vol"] for m in ms if T[m][c]["ok"]] or [None], key=lambda v: v or 9e9) for c in cs}
    f = lambda r, c: (f"{r['vol']/1000:6.1f}{'○' if r['ok'] else '×'}{(r.get('t15') or 0):3.1f}" if r.get("vol") else f"{str(r['why'])[:10]:>10}")
    print("題材".ljust(12), *[m[:10].rjust(11) for m in ms])
    for c in cs: print(c.ljust(12), *[f(T[m][c], c).rjust(11) for m in ms])
    for m in ms:
        g = [T[m][c] for c in cs]; rat = [T[m][c]["vol"] / best[c] for c in cs if T[m][c]["ok"] and best[c]]
        why = {}
        for r in g:
            for q in (r["why"] if not r["ok"] else []): why[q.split(":")[0]] = why.get(q.split(":")[0], 0) + 1
        n15 = sum(bool(r["ok"] and (r.get("t15") or 0) >= 2.0) for r in g)   # t15 は 1/3 格子・割り増し込みの値
        print(f"{m:12} 合格(0°) {sum(r['ok'] for r in g)}/{len(g)} うち15°でも2.0以上 {n15} 倍率 中央 {np.median(rat) if rat else float('nan'):.2f} 最悪 {max(rat) if rat else float('nan'):.2f} 理由 {why}")
    return T
if __name__ == "__main__":
    a = sys.argv[1:]
    if a[0] == "--dir":   # 1つの機械の結果だけで比べる(例 --dir mac/out)。方式の比較は機械を混ぜない
        DIRS[:] = [Path(a[1]).resolve()]; a = a[2:]
    run(a[0].split(","), a[1:])

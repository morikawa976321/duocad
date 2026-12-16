"""格子の原点ずらしごとに、構成(測り方×係数)を並べる。同じ原点どうしで比べ、原点による雑音を差し引く。

    python r3/paired.py
各セル: 体積(score2)/ 評価回数 / score2 の不合格(width 以外)。原点 0 は基準線と掃引の本来の実行。
"""
import json
import statistics
from pathlib import Path

OUT = Path(__file__).resolve().parent / "out"
SHIFTS = ["0", "0.125", "0.25", "0.375", "0.5", "0.75"]
CASES = {"dilution120": "dil120", "path600": "path600"}
CONFIGS = [("ctr", 2.4), ("ctr", 2.0), ("ctr", 1.8), ("h8f-q4", 2.4), ("h8f-q4", 2.0), ("h8f-q4", 1.8), ("h8f-q4", 1.6)]


def tag(case, meas, fac, shift):
    short = CASES[case]
    if meas == "ctr" and fac == 2.4:
        return f"base_{short}" if shift == "0" else f"noise_{short}_s{shift}"
    if shift == "0":
        return f"r_{case}_{meas}_f{fac}"
    return f"noise_{short}_{meas}_f{fac}_s{shift}"


def cell(t):
    p, s = OUT / f"{t}.json", OUT / f"{t}_score2.json"
    if not (p.exists() and s.exists()):
        return None
    run, sc = json.loads(p.read_text(encoding="utf-8")), json.loads(s.read_text(encoding="utf-8"))
    bad = [r for r in sc.get("reasons") or [] if r != "width"]
    bt = run.get("backtrack") or {}
    return dict(vol=sc.get("volume_mm3"), evals=run.get("evaluations"), bad=bad, back=bt.get("steps_back") or 0)


for case in CASES:
    print(f"\n**{case}**(体積 mm³ / 評価回数 / width 以外の不合格 / 戻り段)\n")
    print("| 原点 | " + " | ".join(f"{m} {f}" for m, f in CONFIGS) + " |")
    print("|---|" + "---|" * len(CONFIGS))
    cols = {c: [] for c in CONFIGS}
    for sh in SHIFTS:
        out = []
        for c in CONFIGS:
            r = cell(tag(case, c[0], c[1], sh))
            if r is None:
                out.append("-")
                continue
            cols[c].append(r)
            out.append(f"{r['vol']:.0f} / {r['evals']} / {','.join(r['bad']) or 'OK'} / {r['back']}")
        print(f"| {sh} | " + " | ".join(out) + " |")
    print("| 平均(体積 / 評価回数 / score2 OK / 戻りが要った実行) | " + " | ".join(
        (f"{statistics.mean(r['vol'] for r in v):.0f} / {statistics.mean(r['evals'] for r in v):.0f} / {sum(1 for r in v if not r['bad'])}/{len(v)} / 戻り{sum(1 for r in v if r['back'])}/{len(v)}" if v else "-")
        for v in cols.values()) + " |")

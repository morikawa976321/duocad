"""格子の原点ずらしの結果を表にする(問い2)。使い方: python r3/summarize_shift.py [case ...]"""
import json
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
OUT = HERE / "out"
TAGS = ["s0", "x05", "x10", "x15", "y05", "y10", "z05", "z10", "c05", "c10", "x025", "y025", "c025"]


def load(p):
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def stat(xs):
    xs = [x for x in xs if x is not None]
    if not xs:
        return "-"
    a = np.array(xs, float)
    sd = a.std(ddof=1) if len(a) > 1 else 0.0
    return f"{a.min():.3g} / {np.median(a):.3g} / {a.max():.3g} / {sd:.3g}"


def ok_spacing(s):
    return abs((s.get("spacing_mm") or 0) - 2 / 3) < 0.01 and abs((s.get("spacing_fine_mm") or 0) - 0.5) < 0.01


def main():
    cases = sys.argv[1:] or ["path600", "dilution120", "dilution300"]
    for case in cases:
        rows = []
        for t in TAGS:
            m, s = load(OUT / "shift" / f"{case}_{t}.json"), load(OUT / "score" / f"{case}_{t}.json")
            if m and s:
                rows.append((t, m, s))
        if not rows:
            continue
        print(f"\n### {case}: ずらして別に探索した形({len(rows)} 通り)")
        print("| ずらし | 体積 mm³ | SF 0.667 | SF 0.5 | 15°最悪 | 最小幅 | 理由(不合格) | 探索秒 | 評価回数 | 格子OK |")
        print("|---|---|---|---|---|---|---|---|---|---|")
        for t, m, s in rows:
            print(f"| {t} | {s['volume_mm3']:.0f} | {s['safety_factor']:.3f} | {s['safety_factor_fine']:.3f} | {s['sf_tilt15_worst']:.3f} | "
                  f"{s['min_width_mm']:.2f} | {','.join(s['reasons']) or '-'} | {m['search_seconds']:.0f} | {m['evaluations']} | {ok_spacing(s)} |")
        vol = [s["volume_mm3"] for _, _, s in rows]
        print("\n最小 / 中央 / 最大 / 標準偏差(標本):")
        for name, key in (("体積", "volume_mm3"), ("SF 0.667", "safety_factor"), ("SF 0.5", "safety_factor_fine"),
                          ("15°最悪", "sf_tilt15_worst"), ("最小幅", "min_width_mm")):
            print(f"- {name}: {stat([s[key] for _, _, s in rows])}")
        v = np.array(vol)
        print(f"- 体積の相対標準偏差 {100 * v.std(ddof=1) / v.mean():.1f}%、最大-最小の幅 {100 * (v.max() - v.min()) / np.median(v):.1f}%(中央値比)")
        print(f"- 探索秒の平均 {np.mean([m['search_seconds'] for _, m, _ in rows]):.0f}、採点秒の平均 {np.mean([s['referee_seconds'] for _, _, s in rows]):.0f}")
        s0 = next((s for t, _, s in rows if t == "s0"), None)
        passing = [(t, s) for t, _, s in rows if set(s["reasons"]) <= {"width"} and ok_spacing(s)]
        print(f"- 合格(最小幅だけは問わない・格子OK): {len(passing)}/{len(rows)}")
        if passing and s0:
            best = min(passing, key=lambda x: x[1]["volume_mm3"])
            print(f"- 一番軽い合格 {best[0]} {best[1]['volume_mm3']:.0f} mm³ = ずらしなし {s0['volume_mm3']:.0f} 比 {100 * (best[1]['volume_mm3'] / s0['volume_mm3'] - 1):+.1f}%")
        # 「いくつかずらして解き、合格の中で一番軽いものを採る」の期待値(観測した形から N 個を選ぶ全組み合わせ。復元なし)
        if len(rows) >= 4:
            import itertools
            allv = [s["volume_mm3"] for _, _, s in rows]
            ok = [bool(set(s["reasons"]) <= {"width"}) for _, _, s in rows]
            times = [m["search_seconds"] + s["referee_seconds"] for _, m, s in rows]
            print(f"\n最良選択(観測 {len(rows)} 通りから N 個を選ぶ全組み合わせの平均。合格 = 最小幅だけは問わない):")
            print("| N | 合格が1つ以上ある確率 | 選んだ体積の平均 | N=1(合格した1回)の平均比 | ずらしなし比 | 時間(探索+採点の合計)の平均 / 1回 |")
            print("|---|---|---|---|---|---|")
            s0v = next((s["volume_mm3"] for t, _, s in rows if t == "s0"), None)
            base1 = None
            for n in (1, 2, 3, 4):
                if n > len(rows):
                    break
                vs, hit, tt, tot = [], 0, [], 0
                for comb in itertools.combinations(range(len(rows)), n):
                    good = [allv[i] for i in comb if ok[i]]
                    tt.append(sum(times[i] for i in comb))
                    tot += 1
                    if good:
                        hit += 1
                        vs.append(min(good))
                if vs:
                    base1 = np.mean(vs) if n == 1 else base1
                    print(f"| {n} | {hit / tot:.2f} | {np.mean(vs):.0f} | {100 * (np.mean(vs) / base1 - 1):+.1f}% | "
                          f"{'-' if s0v is None else format(100 * (np.mean(vs) / s0v - 1), '+.1f') + '%'} | {np.mean(tt) / np.mean(times):.1f} 倍 |")
        # 採点の格子だけずらした
        rs = []
        for t in TAGS:
            s = load(OUT / "score" / f"{case}_s0_on_{t}.json") if t != "s0" else load(OUT / "score" / f"{case}_s0.json")
            if s:
                rs.append((t, s))
        if len(rs) > 1:
            print(f"\n同じ形(ずらしなし)を採点の格子だけずらして測り直した({len(rs)} 通り):")
            print("| 採点の格子 | SF 0.667 | SF 0.5 | 15°最悪 | 体積 | 格子OK |")
            print("|---|---|---|---|---|---|")
            for t, s in rs:
                print(f"| {t} | {s['safety_factor']:.3f} | {s['safety_factor_fine']:.3f} | {s['sf_tilt15_worst']:.3f} | {s['volume_mm3']:.0f} | {ok_spacing(s)} |")
            for name, key in (("SF 0.667", "safety_factor"), ("SF 0.5", "safety_factor_fine"), ("15°最悪", "sf_tilt15_worst")):
                print(f"- {name}: {stat([s[key] for _, s in rs])}")


if __name__ == "__main__":
    main()

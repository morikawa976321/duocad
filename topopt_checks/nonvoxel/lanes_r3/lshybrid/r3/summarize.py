"""lshybrid r3 の集計(REPORT_r3.md の表の元)。 python r3/summarize.py [case ...]

analyze.py の読み込み・指標・K 通りの計算をそのまま使い、表を Markdown で出す。
合格の線と指標は analyze.py の冒頭に書いた(結果の前にコミット済み)。ここで足したもの:
  - 設定 × 題材の体積表(score2 があればその値、無ければ自己判定。どちらかを * で示す)
  - 全題材をならした K 通りの最良(各題材の今の方式に対する比)
  - 粗い段で上位だけ仕上げる省き方(K 個を粗い段まで解き、指標の小さい上位 M 個だけ仕上げる)の期待値と時間
  - 核生成の判定(同じ題材の設定違いの平均との比)
"""
from __future__ import annotations

import itertools
import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import analyze as A  # noqa: E402

CASES = ["dilution120", "dilution300", "path600"]
BASEV = {c: A.BASE[c][0] for c in CASES}


def vol_of(d):
    """(体積, 'score2'|'self'|None)。合格しないものは体積 None。"""
    s = d.get("score2")
    if s is not None:
        return (float(s["volume_mm3"]) if s.get("valid") else None), "score2"
    if d.get("passed") and d.get("result"):
        return float(d["result"][1]), "self"
    return None, "self"


def main():
    cases = sys.argv[1:] or CASES
    R = {c: A.load(c) for c in cases}
    print("## 設定 × 題材(体積 mm³。* は score2 未採点の自己判定、× は不合格、— は未実行)")
    cfgs = sorted({n for c in cases for n in R[c]}, key=lambda n: (n[0] not in "HPXLT", n))
    print("| 設定 | " + " | ".join(f"{c} 体積 / 粗+仕上 s" for c in cases) + " |")
    print("|---|" + "---|" * len(cases))
    for n in cfgs:
        cells = []
        for c in cases:
            d = R[c].get(n)
            if d is None:
                cells.append("—")
                continue
            v, src = vol_of(d)
            t = f"{d['t_coarse']:.0f}+{d['t_finish']:.0f}"
            cells.append(("×" if v is None else f"{v:,.0f}{'*' if src == 'self' else ''}") + f" / {t}")
        print(f"| {n} | " + " | ".join(cells) + " |")
    print()

    V = {c: {n: vol_of(d)[0] for n, d in R[c].items()} for c in cases}
    n_score = {c: sum(1 for d in R[c].values() if d.get("score2") is not None) for c in cases}
    print("## 設定違い(hull の 10 通り)の体積のばらつき")
    for c in cases:
        hv = [V[c][n] for n in A.GROUPS["hull"] if V[c].get(n)]
        if hv:
            print(f"- {c}: 合格 {len(hv)}/10、最小 {min(hv):,.0f}・平均 {np.mean(hv):,.0f}・最大 {max(hv):,.0f}、"
                  f"最大/最小 {max(hv) / min(hv):.2f}、標準偏差 {np.std(hv) / np.mean(hv):.1%}、今の方式 {BASEV[c]:,}")
    print()
    print("## 仕上げの自己判定と score2 の突き合わせ(合格の一致と体積の差)")
    agree = dis = 0
    diffs = []
    for c in cases:
        for n, d in R[c].items():
            sc = d.get("score2")
            if sc is None:
                continue
            ok_self = bool(d.get("passed"))
            if ok_self == bool(sc.get("valid")):
                agree += 1
            else:
                dis += 1
                print(f"- 不一致 {c} {n}: 自己判定 {'合格' if ok_self else '不合格'}、score2 {'valid' if sc.get('valid') else sc.get('reasons')} "
                      f"(score2 体積 {sc['volume_mm3']:,.0f}、自己判定 {format(round(d['result'][1]), ',') if d['result'] else '解なし'})")
            if ok_self and sc.get("valid") and d.get("result"):
                diffs.append(sc["volume_mm3"] / d["result"][1] - 1)
    if diffs:
        print(f"- 合格の一致 {agree} / 不一致 {dis}。両方合格の体積の差(score2/自己判定-1): 平均 {np.mean(diffs):+.2%}、範囲 {min(diffs):+.2%}〜{max(diffs):+.2%}(n={len(diffs)})")
    print()
    print("score2 採点済み:", n_score, "/ 行数:", {c: len(R[c]) for c in cases})
    print()

    print("## 設定の組(木から出発する 10 通りと、既存の形から出発する 3 通りを足した 13 通り)での K 通りの最良")
    for gname, group in A.GROUPS.items():
        print(f"\n### グループ {gname}: {group}")
        print("| 題材 | K | 合格率 | 期待最良 mm³ | 今の方式比 | 最悪 | 壁時計 s(負荷の下) | 単独換算 s | 今の方式 s |")
        print("|---|---|---|---|---|---|---|---|---|")
        for c in cases:
            rows = {n: d for n, d in R[c].items() if n in group}
            if len(rows) < 2:
                continue
            vols = {n: V[c][n] for n in rows}
            times = {n: rows[n]["t_total"] for n in rows}
            for r in A.best_of_k(vols, times):
                b = A.BASE[c]
                ratio = r["exp_best"] / b[0] if r["exp_best"] else None
                print(f"| {c} | {r['K']} | {r['pass_rate']:.2f} | {r['exp_best'] and round(r['exp_best']):,} | "
                      f"{ratio and f'{ratio:.3f}'} | {r['worst'] and round(r['worst']):,} | {r['time']:.0f} | "
                      f"{r['K'] * A.SOLO[c]} | {b[1]} |")

    print("\n## 粗い段で見分ける: 粗い指標と仕上げ後の体積の Spearman 相関(合格した設定のみ)")
    print("| 題材 | 指標 | n | rho | 仕上げ後の最良の粗い順位 |")
    print("|---|---|---|---|---|")
    pooled = {k: ([], []) for k in ("a_vol1mm", "b_vol1mm_sf", "c_first3")}
    for c in cases:
        ok = [n for n in R[c] if V[c][n]]
        for key in pooled:
            xs = [(A.coarse_proxies(R[c][n]).get(key), V[c][n], n) for n in ok if A.coarse_proxies(R[c][n]).get(key)]
            if len(xs) >= 4:
                rho = A.spearman([a for a, _, _ in xs], [b for _, b, _ in xs])
                best = min(xs, key=lambda t: t[1])[2]
                order = [t[2] for t in sorted(xs, key=lambda t: t[0])]
                print(f"| {c} | {key} | {len(xs)} | {rho:.2f} | {order.index(best) + 1} / {len(xs)} |")
                # 題材ごとの順位に直してから混ぜる
                rk_x = np.argsort(np.argsort([a for a, _, _ in xs])) / (len(xs) - 1)
                rk_y = np.argsort(np.argsort([b for _, b, _ in xs])) / (len(xs) - 1)
                pooled[key][0].extend(rk_x)
                pooled[key][1].extend(rk_y)
    for key, (x, y) in pooled.items():
        if len(x) >= 6:
            print(f"- 全題材をならした順位相関 {key}: rho={np.corrcoef(x, y)[0, 1]:.2f} (n={len(x)})")

    print("\n## 粗い段で上位 M 個だけ仕上げる省き方(K 個を粗い段まで解く。時間 = 粗い段 K 本 + 仕上げ M 本の壁時計の合計)")
    print("| 題材 | 指標 | K | M | 合格率 | 期待最良 mm³ | 時間 s | (参考)全部仕上げる K 本 |")
    print("|---|---|---|---|---|---|---|---|")
    for c in cases:
        group = A.GROUPS["all"]
        rows = {n: d for n, d in R[c].items() if n in group and A.coarse_proxies(d)}
        if len(rows) < 6:
            continue
        vols = V[c]
        for key in ("a_vol1mm", "c_first3"):
            rr = {n: d for n, d in rows.items() if key in A.coarse_proxies(d)}
            if len(rr) < 6:
                continue
            extra = (lambda d, c=c: 0.0)
            for k in (4, 6):
                if k > len(rr):
                    continue
                for m in (1, 2, 3):
                    s = A.screen(rr, vols, lambda d, key=key: A.coarse_proxies(d).get(key), k, m, extra)
                    full = A.best_of_k({n: vols[n] for n in rr}, {n: rr[n]["t_total"] for n in rr}, ks=(k,))[0]
                    print(f"| {c} | {key} | {k} | {m} | {s['pass_rate']:.2f} | {s['exp_best'] and round(s['exp_best']):,} | "
                          f"{s['time']:.0f} | {full['exp_best'] and round(full['exp_best']):,} / {full['time']:.0f} s |")

    print("\n## 核生成(N1: 2 mm 段 / N2: 1 mm 段 / N3: 両方)と、同じ題材の設定違い(H0〜H6・X1)の平均との比")
    for c in cases:
        ref = [V[c][n] for n in R[c] if n in ("H0", "H1", "H2", "H3", "H4", "H5", "H6", "X1") and V[c].get(n)]
        if not ref:
            continue
        m = float(np.mean(ref))
        out = []
        for n in ("N1", "N2", "N3"):
            if V[c].get(n):
                out.append(f"{n}={V[c][n]:,.0f} ({V[c][n] / m - 1:+.1%})")
        print(f"- {c}: 設定違い {len(ref)} 個の平均 {m:,.0f}。" + " / ".join(out))

    print("\n## 今の方式の完成形からの出発(B0: 1 mm 段 25 反復 / B2: 8 反復 / B1: 0 反復=仕上げだけ)")
    for c in cases:
        print(f"- {c}: 今の方式 {BASEV[c]:,}(最小幅で不合格)→ " + " / ".join(
            f"{n}={'×' if not V[c].get(n) else format(round(V[c][n]), ',')}" + (f" ({V[c][n] / BASEV[c] - 1:+.1%})" if V[c].get(n) else "")
            for n in ("B0", "B2", "B1") if n in V[c]))


def hanger():
    """hanger90 の候補(今の方式 142,418 mm³・最小幅 2.84 / 要求 11.9)。幅は保持ボディ由来(4.16 mm)を除いた値も並べる。"""
    out = A.OUT
    print("\n## hanger90(今の方式の参考値 142,418 mm³、安全率 2.78)")
    print("| 設定 | 体積 mm³ | 安全率(0.794 mm) | 15° 傾き最悪 | 最小幅 全体 / 保持由来を除く mm(要求 11.9) | score2 | 粗い段+仕上げ s |")
    print("|---|---|---|---|---|---|---|")
    for p in sorted(out.glob("hanger90__*.score2.json")):
        t = p.stem.split(".")[0]
        sc = json.loads(p.read_text(encoding="utf-8"))
        d = json.loads((out / f"{t}.json").read_text(encoding="utf-8"))
        wp = out / f"{t}.width.json"
        w = json.loads(wp.read_text(encoding="utf-8")) if wp.exists() else None
        wtxt = f"{w['all']['min_width_mm']:.2f} / {w['excluding_keep']['min_width_mm']:.2f}({w['excluding_keep']['status']})" if w else "—"
        print(f"| {t.split('__')[1]} | {sc['volume_mm3']:,.0f}({sc['volume_mm3'] / 142418 - 1:+.1%}) | {sc['safety_factor']:.2f} | "
              f"{sc.get('sf_tilt15_worst'):.2f} | {wtxt} | {'valid' if sc['valid'] else sc['reasons']} | {d['t_coarse']:.0f}+{d['t_finish']:.0f} |")


if __name__ == "__main__":
    main()
    hanger()

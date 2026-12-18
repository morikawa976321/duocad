"""係数を振った探索(r_*.json と base_*.json)を、条件×測り方×係数の表(markdown)にする。

    python r3/sweep_table.py
列: 体積(score2)・今の方式(h8c-q1・係数2.4)比・最終安全率(0.667 / 0.5 mm / 15°)・score2 の不合格の理由(width は基準線も落ちるので別扱い)・
探索の秒・評価数・さかのぼり(探索の最終形が完成形検査を通らず手戻した段数 / 落ちた最終検査の回数 / 空隙埋めで落ちた回数)。
"""
from __future__ import annotations

import json
from pathlib import Path

OUT = Path(__file__).resolve().parent / "out"
BASE = {"dilution120": "base_dil120", "dilution300": "base_dil300", "path600": "base_path600", "path3000": "base_path3000"}


def load(tag):
    run = json.loads((OUT / f"{tag}.json").read_text(encoding="utf-8"))
    p = OUT / f"{tag}_score2.json"
    sc = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    return run, sc


def main():
    rows = []
    for p in sorted(OUT.glob("*.json")):
        t = p.stem
        if t.endswith("_score2") or t.startswith(("eval_", "fin_")) or not (t.startswith("r_") or t.startswith("base_") or t.startswith("rank_") or t.startswith("noise_")):
            continue
        run, sc = load(t)
        rows.append((t, run, sc))
    base_vol = {}
    for case, tag in BASE.items():
        if (OUT / f"{tag}_score2.json").exists():
            base_vol[case] = load(tag)[1].get("volume_mm3")
    order = {"dilution120": 0, "dilution300": 1, "path600": 2, "path3000": 3}
    def key(r):
        t, run, sc = r
        return (order.get(run.get("case"), 9), str(run.get("measure")), -(run.get("factor") or 0), t)
    print("| 名前 | 条件 | 測り方 | 係数 | 順位 | 上限 | 体積 mm³ | 基準比 | sf0.667 | sf0.5 | 15° | 最小幅 | 不合格の理由(width 以外) | 探索 s | 評価 | 戻り段 | 最終検査で落ちた回 | 空隙埋めで落ちた回 |")
    print("|" + "---|" * 18)
    for t, run, sc in sorted(rows, key=key):
        bt = run.get("backtrack") or {}
        ff = bt.get("first_final_safety_factor")
        vol = sc.get("volume_mm3")
        bv = base_vol.get(run.get("case"))
        rel = f"{100 * (vol / bv - 1):+.1f}%" if vol and bv else "-"
        reasons = [r for r in (sc.get("reasons") or []) if r != "width"]
        checks = bt.get("checks") or []
        nfail = sum(1 for c in checks if c.get("stage") == "full" and c.get("verdict") != "pass")
        nfill = sum(1 for c in checks if c.get("verdict") == "fill_infeasible")
        cap = run.get("max_evals")
        shift = run.get("origin_shift")
        fac = run.get("factor")
        meas = run.get("measure")
        if shift:
            meas = f"{meas} 原点{shift}"
        def f(v, n=3):
            return "-" if v is None else f"{v:.{n}g}"
        print(f"| {t} | {run.get('case')} | {meas} | {f(fac)} | {run.get('rank')} | {cap or '1000'} | {f(vol, 5)} | {rel} | {f(sc.get('safety_factor'))} | "
              f"{f(sc.get('safety_factor_fine'))} | {f(sc.get('sf_tilt15_worst'))} | {f(sc.get('min_width_mm'))} | {','.join(reasons) or '-'} | "
              f"{f(run.get('search_seconds'), 4)} | {run.get('evaluations')} | {bt.get('steps_back', 0) if bt else 0} | {nfail} | {nfill} |")


def summary():
    """測り方×係数ごとに、条件をまたいだ要約(体積比・評価回数比・落ちた割合)。時間は評価回数(FEM を解いた回数)で見る
    (基準線は GPU 化の前に、掃引は後に走ったので秒は比べられない)。"""
    base = {}
    for case, tag in BASE.items():
        if (OUT / f"{tag}.json").exists():
            run, sc = load(tag)
            base[case] = dict(vol=sc.get("volume_mm3"), evals=run.get("evaluations"))
    groups = {}
    for p in sorted(OUT.glob("r_*.json")):
        t = p.stem
        if t.endswith(("_score2", "_accepted")):
            continue
        run, sc = load(t)
        if run.get("max_evals"):
            continue
        key = (run.get("measure"), run.get("factor"))
        groups.setdefault(key, []).append((run, sc))
    print("| 測り方 | 係数 | 条件 | 体積比(基準=今の方式2.4) | 評価回数比 | 戻りが要った | 空隙埋めで落ちた | width 以外で score2 不合格 | 10%以上軽く width 以外で合格 |")
    print("|---|---|---|---|---|---|---|---|---|")
    for (meas, fac), items in sorted(groups.items(), key=lambda kv: (str(kv[0][0]), -(kv[0][1] or 0))):
        cases, vr, er, back, fill, bad, win = [], [], [], 0, 0, 0, 0
        for run, sc in items:
            c = run.get("case")
            b = base.get(c)
            if c == "path3000" or not b or not sc.get("volume_mm3"):
                continue  # path3000 の基準線は評価上限で打ち切られて比べられない
            cases.append(c.replace("dilution", "d").replace("path", "p"))
            v = sc["volume_mm3"] / b["vol"]
            vr.append(v)
            er.append(run.get("evaluations") / b["evals"] if b["evals"] else float("nan"))
            bt = run.get("backtrack") or {}
            checks = bt.get("checks") or []
            back += 1 if (bt.get("steps_back") or 0) > 0 else 0
            fill += 1 if any(ch.get("verdict") == "fill_infeasible" for ch in checks) else 0
            other = [r for r in (sc.get("reasons") or []) if r != "width"]
            bad += 1 if other else 0
            win += 1 if (not other and v <= 0.9) else 0
        n = len(vr)
        if not n:
            continue
        print(f"| {meas} | {fac} | {'/'.join(cases)} | {' / '.join(f'{x:.2f}' for x in vr)} | {' / '.join(f'{x:.2f}' for x in er)} | "
              f"{back}/{n} | {fill}/{n} | {bad}/{n} | {win}/{n} |")


if __name__ == "__main__":
    import sys as _sys
    if "--summary" in _sys.argv:
        summary()
    else:
        main()

"""第16版の題材ごとの結果と、2方式を前半で選ぶ規則(README「kb18〜kb35 の評価の決まり」)の当たり。
    python hold_eval.py <題材の始め> <終わり> [壁厚法の json]      例: python hold_eval.py 18 35 eval_hold.json
    出力は mac/out と ../final/out の両方から探す。
"""
import json, math, os, sys

DIRS = ("mac/out", "../final/out")
LINES = {"芯骨格": "sG-corec11", "剥がし": "qG-pI-hull", "レベルセット": "sG-lsc11"}


def load(tag, kind):
    for d in DIRS:
        p = f"{d}/{tag}.{kind}.json"
        if os.path.exists(p): return json.load(open(p, encoding="utf-8")), d
    return None, None


def early(run):
    """周0の最初の 11 歩(laps[0] まで)で、lack ≥ 0.9 の歩の vol/min(1,lack)^0.6 の最小。"""
    e = run.get("extra") or {}; h = e.get("hist") or []; laps = e.get("laps")
    h = h[:min(11, laps[0])] if laps else h[:11]
    xs = [v / min(1.0, l) ** 0.6 for v, l in h if l >= 0.9]
    return min(xs) if xs else None


def main(a, b, wall=None):
    W = json.load(open(wall, encoding="utf-8")) if wall and os.path.exists(wall) else {}
    rows = []
    for i in range(a, b + 1):
        c = f"kb{i:02d}"; r = dict(case=c)
        for name, m in LINES.items():
            t = f"{m}_{c}_s0"; s, d = load(t, "score2"); run, _ = load(t, "run"); w = W.get(t, {})
            ok = bool(s and s.get("valid")) and not w.get("thin", False)
            r[name] = dict(vol=s and s["volume_mm3"], score2=bool(s and s.get("valid")), ok=ok, p1=w.get("area30"), p45=w.get("area45"), dir=d,
                           early=early(run) if run else None, al=((run or {}).get("extra") or {}).get("al"), laps=((run or {}).get("extra") or {}).get("laps"))
        s, _ = load(f"plus2_{c}_s0", "score2"); r["plus2"] = dict(vol=s and s["volume_mm3"], ok=bool(s and s.get("valid")))
        two = {k: r[k] for k in ("芯骨格", "剥がし")}
        good = {k: v["vol"] for k, v in two.items() if v["ok"]}; r["best2"] = min(good, key=good.get) if good else None
        e = {k: v["early"] for k, v in two.items() if v["early"] is not None}
        pick = min(e, key=e.get) if e else "芯骨格"; other = "剥がし" if pick == "芯骨格" else "芯骨格"
        r["pick"] = pick; r["got"] = pick if two[pick]["ok"] else (other if two[other]["ok"] else None)
        rows.append(r)
    print("題材 | 芯骨格 | 剥がし | レベルセット | plus2 | 規則の選択 → 採った | 一番軽い(2方式)")
    for r in rows:
        f = lambda k: (f"{r[k]['vol'] / 1000:.2f}" if r[k]["vol"] else "-") + ("" if r[k]["ok"] else "×")
        print(r["case"], f("芯骨格"), f("剥がし"), f("レベルセット"), f("plus2"), r["pick"], "→", r["got"], r["best2"])
    gm = lambda xs: math.exp(sum(map(math.log, xs)) / len(xs)) if xs else None
    rule, core, hit = [], [], 0
    for r in rows:
        if not r["best2"] or not r["got"]: continue
        best = r[r["best2"]]["vol"]; rule.append(r[r["got"]]["vol"] / best); hit += r["got"] == r["best2"]
        if r["芯骨格"]["ok"]: core.append(r["芯骨格"]["vol"] / best)
    print("2方式の両方か片方が合格した題材", len(rule), "規則の当たり", hit, "規則/一番軽い 平均", rule and round(sum(rule) / len(rule), 4), "最悪", rule and round(max(rule), 3),
          "| 常に芯骨格 平均", core and round(sum(core) / len(core), 4), "最悪", core and round(max(core), 3), len(core))
    for name in LINES:
        n = sum(r[name]["score2"] for r in rows); n2 = sum(r[name]["ok"] for r in rows)
        bestv = [r[name]["vol"] / r[r["best2"]]["vol"] for r in rows if r["best2"] and r[name]["ok"]]
        print(name, "score2 合格", n, "score2 と P1 の両方", n2, "/", len(rows), "2方式の一番軽い形との比 幾何平均", bestv and round(gm(bestv), 3), "最悪", bestv and round(max(bestv), 3))
    pr = [r["plus2"]["vol"] / r[r["best2"]]["vol"] for r in rows if r["best2"] and r["plus2"]["ok"]]
    print("plus2 / 2方式の一番軽い形 幾何平均", pr and round(gm(pr), 3), "範囲", pr and (round(min(pr), 2), round(max(pr), 2)), len(pr), "plus2 合格", sum(r["plus2"]["ok"] for r in rows))
    json.dump(rows, open(f"hold_eval_{a}_{b}.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main(int(sys.argv[1]), int(sys.argv[2]), sys.argv[3] if len(sys.argv) > 3 else None)

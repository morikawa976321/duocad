"""r3/out/*.tilt.json から「体積 対 保証する傾き」の表を作る。

    <python> r3/curves.py [case] [--md]

行 = 1 つの形。方式(peel の円錐 / peel の今のまま+上乗せ / LS)と、設計の傾き α・目標安全率 T は tag から読む:
  p_<case>_a<α>_t<T>        peel の円錐(α=0 は今の方式)
  s_<case>_a_t<T>           今の方式の目標安全率だけ上げる (a)
  s_<case>_b_x / b_xy       今の方式 + 横荷重(x / x と y) (b)
  s_<case>_c_w<W>           今の方式で最小幅だけ上げる (c)
  ls_<case>_a<α>_t<T>       レベルセット 2 回目(円錐入り)
列: 体積 mm³、基準(今の方式 T=2.0 の ref/baseline_keepout/A_<case>)に対する増減 %、0.667 mm 格子の 0°・5°・10°・15° の最悪安全率(15° の方位は 24 方位)、
各傾きで安全率 T 以上を保つか(◯)。
"""
import json
import math
import re
import sys
from pathlib import Path

OUT = Path(__file__).resolve().parent / "out"
LAB = Path(__file__).resolve().parents[3]
BASE_V = {"dilution120": 15090.8, "dilution300": 19524.0, "path600": 10403.1}


def load(p):
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def parse(tag):
    m = re.fullmatch(r"p_(\w+?)_a(\d+(?:\.\d+)?)_t(\d+(?:\.\d+)?)(?:_e(mean|max))?(?:_stf(\d+(?:\.\d+)?))?", tag)
    if m:
        kind = "peel-cone" if float(m[2]) > 0 else "(a)raise-T"
        kind = kind + (f"-energy-{m[4]}" if m[4] else "") + (f"-stf{m[5]}" if m[5] else "")
        return m[1], kind, float(m[2]), float(m[3])
    m = re.fullmatch(r"ls_(\w+?)_a(\d+(?:\.\d+)?)_t(\d+(?:\.\d+)?)", tag)
    if m:
        return m[1], "levelset-cone", float(m[2]), float(m[3])
    m = re.fullmatch(r"s_(\w+?)_a_t(\d+(?:\.\d+)?)", tag)
    if m:
        return m[1], "(a)raise-T", 0.0, float(m[2])
    m = re.fullmatch(r"s_(\w+?)_b_(\w+)", tag)
    if m:
        return m[1], f"(b)lateral-{m[2]}", 0.0, 2.0
    m = re.fullmatch(r"s_(\w+?)_c_w(\d+(?:\.\d+)?)", tag)
    if m:
        return m[1], f"(c)min-width-{m[2]}", 0.0, 2.0
    return None


def rows(case=None):
    for p in sorted(OUT.glob("t1_*.json")):  # 今の方式の形(ref/baseline_keepout/A_*)を同じ格子で測った行
        t = load(p)
        c = t["case"]
        if (case and c != case) or "factor3" not in t:
            continue
        f3 = t["factor3"]
        yield dict(tag=f"A_{c}", case=c, kind="baseline(now)", alpha=0.0, T=2.0, vol=t["volume_mm3"],
                   n0=f3["nominal"], r5=f3["ring"]["5"], r10=f3["ring"]["10"], r15=f3["ring"]["15"])
    for p in sorted(OUT.glob("*.tilt.json")):
        tag = p.name[: -len(".tilt.json")]
        info = parse(tag)
        if not info or (case and info[0] != case):
            continue
        t = load(p)
        f3 = t["factor3"]
        yield dict(tag=tag, case=info[0], kind=info[1], alpha=info[2], T=info[3], vol=t["volume_mm3"],
                   n0=f3["nominal"], r5=f3["ring"]["5"], r10=f3["ring"]["10"], r15=f3["ring"]["15"])


def interp(points, target):
    """(sf, vol) の点列を「軽くて強い」ものだけに絞り、sf が target になる体積(対数-対数の線形)を返す。挟めなければ None。"""
    pareto, best = [], 0.0
    for sf, vol in sorted(points, key=lambda x: (x[1], -x[0])):  # 軽い順に見て、安全率が上がる点だけ残す(重いのに弱い点は捨てる)
        if sf > best:
            pareto.append((sf, vol))
            best = sf
    pts = sorted(pareto)
    for (s0, v0), (s1, v1) in zip(pts, pts[1:]):
        if s0 <= target <= s1 and s1 > s0:
            w = (math.log(target) - math.log(s0)) / (math.log(s1) - math.log(s0))
            return math.exp(math.log(v0) + w * (math.log(v1) - math.log(v0)))
    return None


def guarantee(r, T):
    """安全率が T 以上を保つ最大の傾き(度)。0°・5°・10°・15° の最悪値の折れ線で内挿。15° でも T 以上なら 15、公称でも未満なら 0。"""
    pts = [(0.0, r["n0"]), (5.0, r["r5"]), (10.0, r["r10"]), (15.0, r["r15"])]
    if pts[0][1] < T:
        return 0.0
    for (a0, s0), (a1, s1) in zip(pts, pts[1:]):
        if s1 < T <= s0:
            return a0 + (a1 - a0) * (s0 - T) / (s0 - s1)
    return 15.0


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    case = args[0] if args else None
    rs = list(rows(case))
    print("case | kind | alpha | T | vol | dV% | nominal | 5deg | 10deg | 15deg | holds(T) | guarantee_deg(SF>=2.0 / 1.5 / 1.2)")
    for r in sorted(rs, key=lambda r: (r["case"], r["kind"], r["alpha"], r["T"])):
        base = BASE_V.get(r["case"])
        d = f"{(r['vol'] / base - 1) * 100:+.1f}" if base else "-"
        holds = "".join(("o" if v >= r["T"] else "x") for v in (r["n0"], r["r5"], r["r10"], r["r15"]))
        print(f"{r['case']} | {r['kind']} | {r['alpha']:g} | {r['T']:g} | {r['vol']:.0f} | {d} | {r['n0']:.2f} | "
              f"{r['r5']:.2f} | {r['r10']:.2f} | {r['r15']:.2f} | {holds} | {guarantee(r, 2.0):.1f} / {guarantee(r, 1.5):.1f} / {guarantee(r, 1.2):.1f}")
    print()
    print("実測した形のうち、15° まで(公称・5°・10°・15° のどれも)安全率 L 以上を保つ最も軽いもの(内挿なし)")
    for c in sorted({r["case"] for r in rs}):
        for kind in sorted({r["kind"] for r in rs if r["case"] == c and r["kind"] != "baseline(now)"}):
            out = []
            for L in (2.0, 1.5, 1.2):
                ok = [r for r in rs if r["case"] == c and r["kind"] == kind and min(r["n0"], r["r5"], r["r10"], r["r15"]) >= L]
                b = min(ok, key=lambda r: r["vol"]) if ok else None
                out.append("-" if b is None else f"{b['vol']:.0f}" + (f"({(b['vol'] / BASE_V[c] - 1) * 100:+.0f}%)" if c in BASE_V else "")
                           + f"[{b['tag']}]")
            print(f"{c} | {kind} | " + " | ".join(out))
    print()
    print("体積が 15° の最悪安全率 = 目標(2.0 / 1.5 / 1.2)になる点(方式ごと。挟めなければ -)")
    for c in sorted({r["case"] for r in rs}):
        for kind in sorted({r["kind"] for r in rs if r["case"] == c}):
            pts = [(r["r15"], r["vol"]) for r in rs if r["case"] == c and (r["kind"] == kind or r["kind"] == "baseline(now)")]
            if kind == "baseline(now)":
                continue
            out = []
            for tg in (2.0, 1.5, 1.2):
                v = interp(pts, tg)
                out.append("-" if v is None else (f"{v:.0f}({(v / BASE_V[c] - 1) * 100:+.0f}%)" if c in BASE_V else f"{v:.0f}"))
            print(f"{c} | {kind} | {' | '.join(out)} | n={len(pts)}")


main()

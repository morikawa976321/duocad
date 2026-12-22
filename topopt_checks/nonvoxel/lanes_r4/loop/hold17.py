"""第17版の未見の題材(kb36〜kb53)の評価。固めた版のファイルには触らない。
    python hold17.py pol <始め> <終わり>      3 方式の一番軽い形(合格・15°)の場を pol1 の入力に置き、続き削りの一覧を書く(mac_pol17.txt / ../final/q_pol17.txt)
    python hold17.py report <始め> <終わり> [保持の体積.json] [壁厚.json]
"""
import json, math, os, random, shutil, sys, statistics as st
from pathlib import Path
HERE = Path(__file__).resolve().parent; DIRS = {"mac": HERE / "mac/out", "win": HERE.parent / "final/out"}
M3 = {"芯": "sH-corec11_{c}_cgfe5", "剥": "qH-pI-hull_{c}_cgfe5", "梁": "sH-beamh1_{c}_cgfe5"}; POL = "sH-pol1_{c}_cgfemos5"; PROD = "plus2_{c}_s0"


def get(tag):
    """(体積, 合格かつ傾きの目標 15°, 機械, 秒) か None。"""
    for k, d in DIRS.items():
        p = d / f"{tag}.score2.json"
        if p.exists():
            s = json.loads(p.read_text(encoding="utf-8")); r = d / f"{tag}.run.json"; e = (json.loads(r.read_text(encoding="utf-8")).get("extra") or {}) if r.exists() else {}
            h = d / f"{tag}.host.txt"; sec = next((float(l.split("=")[1]) for l in h.read_text(encoding="utf-8").splitlines() if l.startswith("seconds=")), None) if h.exists() else None
            ok = bool(s["valid"]) and (e.get("al") == 15 or tag.startswith("plus2"))
            return dict(vol=s["volume_mm3"], ok=ok, mach=k, sec=sec, al=e.get("al"), dir=d)
    return None


def cases(a, b): return [f"kb{i:02d}" for i in range(int(a), int(b) + 1)]


def pol(a, b):
    L = {"mac": [], "win": []}
    for c in cases(a, b):
        r = {k: get(t.format(c=c)) for k, t in M3.items()}; ok = {k: x for k, x in r.items() if x and x["ok"]}
        if len(r) != sum(1 for x in r.values() if x): print(c, "まだ揃っていない", {k: bool(x) for k, x in r.items()}); continue
        if not ok: print(c, "合格が無い"); continue
        k = min(ok, key=lambda k: ok[k]["vol"]); x = ok[k]; src = x["dir"] / (M3[k].format(c=c) + ".phi.npy")
        shutil.copy2(src, x["dir"] / f"pol1_{c}_s0.phi.npy"); L[x["mach"]].append((c, k, round(x["vol"])))
    if L["mac"]: (HERE / "mac_pol17.txt").write_text("".join(f"sH-pol1 {c} {POL.format(c=c)}\n" for c, _, _ in L["mac"]), encoding="utf-8", newline="\n")
    if L["win"]: (HERE.parent / "final/q_pol17.txt").write_text("".join(f"sH-pol1 {c} cgfemos5\n" for c, _, _ in L["win"]), encoding="utf-8", newline="\n")
    print({k: v for k, v in L.items()})


def gm(x): return math.exp(sum(math.log(v) for v in x) / len(x))


def ci(x, n=4000, seed=0):
    rng = random.Random(seed); b = sorted(gm([rng.choice(x) for _ in x]) for _ in range(n)); return b[int(0.025 * n)], b[int(0.975 * n)]


def report(a, b, keep=None, wall=None):
    K = json.loads(Path(keep).read_text(encoding="utf-8")) if keep else {}; Wl = json.loads(Path(wall).read_text(encoding="utf-8")) if wall else {}
    T = {}; n_ok = {k: 0 for k in [*M3, "pol", "製品"]}; secs = {k: [] for k in n_ok}
    for c in cases(a, b):
        r = {k: get(t.format(c=c)) for k, t in M3.items()}; r["pol"] = get(POL.format(c=c)); r["製品"] = get(PROD.format(c=c))
        for k, x in r.items():
            if x and x["ok"]: n_ok[k] += 1
            if x and x["sec"]: secs[k].append(x["sec"])
        v = {k: x["vol"] for k, x in r.items() if x and x["ok"]}
        bad = {k: (round(x["vol"]), x["ok"], x["al"]) if x else None for k, x in r.items() if k in M3 and k not in v}
        if bad: print(c, "合格(15°)でない方式", bad)
        if not any(k in v for k in M3): continue
        I = float("inf"); P3 = min(v.get(k, I) for k in M3); T[c] = dict(製品=v.get("製品"), 芯剥=min(v.get("芯", I), v.get("剥", I)), 三方式=P3, 続き削り=min(P3, v.get("pol", P3)), **{k: v.get(k, I) for k in M3})
    n = len(T); print(f"\n比べられた題材 {n}。合格(15°)の本数:", n_ok, " 1 本の秒の中央値:", {k: round(st.median(s)) for k, s in secs.items() if s})
    print("\n題材   製品    芯      剥      梁    三方式  続き削り  勝った方式")
    for c, t in T.items(): print(c, " ".join(f"{t[k]:7,.0f}" if t[k] and t[k] < float("inf") else "   形なし" for k in ("製品", "芯", "剥", "梁", "三方式", "続き削り")), "  ", min(M3, key=lambda k: t[k]))
    print("製品の方式が形を作れなかった題材:", [c for c, t in T.items() if not t["製品"]])
    for base in ("製品", "芯剥"):
        print(f"\n{base} に対する比(幾何平均 [95% ブートストラップ]、中央値、勝ち/負け、最悪)")
        for k in ("芯剥", "梁", "三方式", "続き削り"):
            if k == base: continue
            C = [c for c in T if T[c][base] and T[c][base] < float("inf") and T[c][k] < float("inf")]; x = [T[c][k] / T[c][base] for c in C]; lo, hi = ci(x); w = sum(v < 0.999 for v in x); l = sum(v > 1.001 for v in x)
            line = f"  {k:5} ({len(C)} 題材) {gm(x):.4f} [{lo:.4f}, {hi:.4f}]  中央 {st.median(x):.4f}  {w}/{l}  最悪 {max(x):.3f}"
            if K: y = [(T[c][k] - K[c]) / (T[c][base] - K[c]) for c in C if c in K]; line += f"   削れる部分の比 {gm(y):.4f}"
            print(line)
    print("\n三方式から 1 つ抜いたときの悪化(平均、最大)")
    for k in M3:
        g = [min(T[c][j] for j in M3 if j != k) / T[c]["三方式"] - 1 for c in T]; print(f"  {k} {sum(g)/n:+.2%} {max(g):+.1%}")
    if Wl: print("\n壁厚法 P1 30° で細い完成形:", [t for t, r in Wl.items() if r.get("thin")], " 調べた本数", len(Wl))


if __name__ == "__main__":
    {"pol": lambda: pol(*sys.argv[2:4]), "report": lambda: report(*sys.argv[2:6])}[sys.argv[1]]()

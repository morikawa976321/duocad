"""r3/out/ の結果を 1 行 1 形の表にする。

    <python> r3/summarize.py [接頭辞(例 p_dilution120)]  [--md]
列: tag / 状態 / 体積(score2) / 安全率 0.667 / 0.5 / 最小幅 / valid / 傾き(0.667 mm、24 方位)の公称・5°・10°・15° のリング最悪 /
採点流儀(1.0 mm + 割り増し、4 方位)の 15° / 探索の秒・評価回数
"""
import json
import sys
from pathlib import Path

OUT = Path(__file__).resolve().parent / "out"


def load(p):
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def f(x, n=2):
    return "-" if x is None else f"{x:.{n}f}"


def rows(prefix=""):
    tags = sorted({p.name.split(".")[0] for p in OUT.glob(f"{prefix}*.json")})
    for tag in tags:
        run, s2, tl = load(OUT / f"{tag}.json"), load(OUT / f"{tag}.score2.json"), load(OUT / f"{tag}.tilt.json")
        f3 = (tl or {}).get("factor3") or {}
        f2 = (tl or {}).get("factor2") or {}
        yield dict(
            tag=tag, state=(run or {}).get("state"), vol=(s2 or {}).get("volume_mm3") or (tl or {}).get("volume_mm3"),
            sf=(s2 or {}).get("safety_factor"), sf_fine=(s2 or {}).get("safety_factor_fine"),
            width=(s2 or {}).get("min_width_mm"), valid=(s2 or {}).get("valid"),
            reasons=",".join((s2 or {}).get("reasons") or []),
            n0=f3.get("nominal"), r5=(f3.get("ring") or {}).get("5"), r10=(f3.get("ring") or {}).get("10"),
            r15=(f3.get("ring") or {}).get("15"), c15=(f3.get("cone") or {}).get("15"),
            b15=(f2.get("ring4") or {}).get("15"), n1=f2.get("nominal"),
            sec=(run or {}).get("seconds"), ev=(run or {}).get("evaluations"))


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    prefix = args[0] if args else ""
    print("tag | vol | sf667 | sf500 | width | valid | nominal | r5 | r10 | r15 | (1mm+pen: nominal | 15deg 4az) | sec | ev")
    for r in rows(prefix):
        print(f"{r['tag']} | {f(r['vol'],0)} | {f(r['sf'])} | {f(r['sf_fine'])} | {f(r['width'])} | "
              f"{r['valid']}{'(' + r['reasons'] + ')' if r['reasons'] else ''} | {f(r['n0'])} | {f(r['r5'])} | "
              f"{f(r['r10'])} | {f(r['r15'])} | ({f(r['n1'])} | {f(r['b15'])}) | {f(r['sec'],0)} | {r['ev']}")


main()

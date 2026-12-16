"""r3/out の採点(score2_*.json)と四面体の物差し(m_*.json)を1表にする。

    .venv/Scripts/python.exe r3/table.py [prefix ...]
"""
import json
import sys
from pathlib import Path

OUT = Path(__file__).resolve().parent / "out"


def f(x, n=2):
    return "—" if x is None else (f"{x:.{n}f}" if isinstance(x, float) else str(x))


def main():
    pre = sys.argv[1:] or [""]
    names = sorted({p.stem[len("score2_"):] for p in OUT.glob("score2_*.json")} | {p.stem[2:] for p in OUT.glob("m_*.json")})
    print("| 形 | 体積 mm³ | SF_V 0.667 | 0.5 | 15° | 幅 | SF_T 反復の網目 | 包絡 0.02 | 細かい | 丸め+細かい | 点法(細かい) |")
    print("|---|---|---|---|---|---|---|---|---|---|---|")
    for n in names:
        if not any(n.startswith(p) for p in pre):
            continue
        s = OUT / f"score2_{n}.json"
        m = OUT / f"m_{n}.json"
        sd = json.loads(s.read_text(encoding="utf-8")) if s.exists() else {}
        md = json.loads(m.read_text(encoding="utf-8")) if m.exists() else {}
        g = lambda k, key="sf": (md.get(k) or {}).get(key)
        print(f"| {n} | {f(sd.get('volume_mm3'), 0)} | {f(sd.get('safety_factor'))} | {f(sd.get('safety_factor_fine'))} | "
              f"{f(sd.get('sf_tilt15_worst'))} | {f(sd.get('min_width_mm'))}({sd.get('width_status', '—')}) | "
              f"{f(g('loop'))} | {f(g('e02'))} | {f(g('fine'))} | {f(g('round'))} | {f(g('fine', 'sf_pm'))} |")


if __name__ == "__main__":
    main()

"""r3/out/<tag>_<case>.score.json と .run.json から、タグ × 題材の表を出す(数字は JSON から取る)。"""
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "r3" / "out"
CASES = ["dilution120", "dilution300", "path600", "path3000", "hanger90"]
want = sys.argv[1:]
rows = []
for p in sorted(OUT.glob("*.score.json")):
    m = re.match(r"(.+?)_(" + "|".join(CASES) + r")\.score\.json", p.name)
    if not m:
        continue
    tag, case = m.groups()
    if want and tag not in want:
        continue
    sc = json.loads(p.read_text(encoding="utf-8"))
    rp = OUT / f"{tag}_{case}.run.json"
    run = json.loads(rp.read_text(encoding="utf-8")) if rp.exists() else {}
    rows.append((tag, CASES.index(case), case, sc, run))
rows.sort(key=lambda r: (r[0], r[1]))


def vol_at(run, target=2.10):
    """finish の探索履歴(c, 0.667 mm の安全率, 体積)から、安全率 target を挟む隣り合う2点の体積を線形補間する(推定)。
    安全率は c に滑らかでない(隣の点で 1.4 → 2.7 に跳ぶ)ので、採点した形の体積との差は跳びの大きさに近い。"""
    tr = [t for t in ((run.get("extra") or {}).get("finish_trace") or []) if t.get("sf3") and t.get("vol") and "final_try" not in t]
    tr.sort(key=lambda t: t["vol"])
    best = None
    for a, b in zip(tr, tr[1:]):
        if a["sf3"] < target <= b["sf3"]:
            v = a["vol"] + (target - a["sf3"]) / (b["sf3"] - a["sf3"]) * (b["vol"] - a["vol"])
            if best is None or b["vol"] - a["vol"] < best[1]:
                best = (v, b["vol"] - a["vol"])
    return None if best is None else best[0]

f = lambda v, n=2: "-" if v is None else f"{v:.{n}f}"  # noqa: E731
print("| tag | case | 判定 | 体積 mm3 | 安全率 0.667 | 0.5 | 15度 | 最小幅/要求 | 探索 s | 体積@2.10(補間) |")
print("|---|---|---|---|---|---|---|---|---|---|")
for tag, _, case, sc, run in rows:
    if "volume_mm3" not in sc:
        why = "単一ソリッドでない" if "single_solid" in json.dumps(sc, ensure_ascii=False) else "採点が止まった"
        print(f"| {tag} | {case} | 落ち: {why} | - | - | - | - | - | {f(run.get('search_seconds'), 0)} | - |")
        continue
    verdict = "通る" if sc["valid"] else "落ち: " + ",".join(sc["reasons"] or [])
    print(f"| {tag} | {case} | {verdict} | {sc['volume_mm3']:,.0f} | {f(sc['safety_factor'])} | {f(sc.get('safety_factor_fine'))} | "
          f"{f(sc.get('sf_tilt15_worst'))} | {f(sc['min_width_mm'])}/{f(sc['min_width_requested_mm'], 1)} | "
          f"{f(run.get('search_seconds'), 0)} | {f(vol_at(run), 0)} |")

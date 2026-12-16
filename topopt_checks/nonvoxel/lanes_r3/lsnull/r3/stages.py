"""run のログから、体積がどの段で増減したかを分ける。
   best2   : 1 mm 段の最良(1 mm 格子のセル数×体積)
   off0    : 0.667 mm に上げただけ(オフセット 0)の体積
   chosen  : 採用したオフセットの、幅の修理の前の体積(0.667 mm 格子)
   final   : 完成形の体積(幅の修理・補強の後、仕上げの出力。score2 の体積とは約 3% ずれる)
   python r3/stages.py [接頭辞]
"""
import json, re, sys
from pathlib import Path
OUT = Path(__file__).parent / "out"
pre = sys.argv[1] if len(sys.argv) > 1 else ""
print(f"{'tag':26s} {'best2':>6s} {'off0':>6s} {'chosen':>6s} {'final':>6s} {'repairs':>7s} {'width+':>6s} {'offset+':>7s} {'score2':>6s}")
for lp in sorted(OUT.glob(f"{pre}*.log")):
    tag = lp.stem
    if tag.startswith(("dev", "fd_")) or not (OUT / f"{tag}_time.json").exists():
        continue
    L = lp.read_text(encoding="utf-8").splitlines()
    best2 = next((float(m.group(1)) for l in L if (m := re.search(r"段の最良 vol=(\d+)", l))), float("nan"))
    offs = {}
    for l in L:
        m = re.search(r"off=([+-]\d\.\d+)(\+補強\d)? vol=\s*(\d+) sf\(1/3\)=(\S+)", l)
        if m and not m.group(2) and m.group(1) not in offs:
            offs[m.group(1)] = float(m.group(3))
    fin = next((l for l in reversed(L) if "仕上げ: off=" in l), "")
    m = re.search(r"仕上げ: off=([+-]\d\.\d+)(\+補強\d)? 材料 (\d+)", fin)
    chosen_off, final = (m.group(1), float(m.group(3))) if m else (None, float("nan"))
    chosen = offs.get(chosen_off, float("nan"))
    rep = sum(1 for l in L if "細い" in l and "太らせる" in l)
    t = json.loads((OUT / f"{tag}_time.json").read_text(encoding="utf-8"))
    s2 = OUT / f"{tag}_s2.json"
    sv = json.loads(s2.read_text(encoding="utf-8")).get("volume_mm3", float("nan")) if s2.exists() else float("nan")
    print(f"{tag:26s} {best2:6.0f} {offs.get('+0.000', float('nan')):6.0f} {chosen:6.0f} {final:6.0f} {rep:7d} {final - chosen:6.0f} {chosen - offs.get('+0.000', float('nan')):7.0f} {sv:6.0f}")

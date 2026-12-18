"""lsnull の結果の集計。測る前に決めた合否の線をここに固定する(結果を見てから変えたら、変えたことを報告に書く)。

仮説(LAB/shared/r3_survey.md B): 2回目の体積のばらつきの原因は、応力感度の分位 q を応力の差で動かす手作りの体積制御にある。
更新を「体積最小・応力 ≤ 目標」の制約つき最適化(slp)に替えると、揺れが小さく、軽くなる。

比べ方: 同じ初期形・同じ格子の段・同じ射影・同じ仕上げで、速度の決め方だけを替えた対(quant = 2回目、slp)。
題材 dilution120 / dilution300 / path600 で、設定(刻み幅 dt、p ノルムの p、格子の原点の半セル移動、目標応力の倍率、
quant には分位の上限)を揺らし、体積の平均・最小・最大と score2 の合格率を並べる。

    .venv/Scripts/python.exe r3/analyze.py [--tags-glob 'out/*.json']
"""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

import numpy as np

OUT = Path(__file__).resolve().parent / "out"

# --- 事前に決めた線(指示書どおり) ---
PASS_RATIO_MAX = 1.05      # 合格: 体積の最大/最小 ≤ 1.05、全部が score2 を通る、平均が2回目以下
FAIL_RATIO = 1.10          # 失敗: 最大/最小 > 1.10、または不合格が混じる
SECOND_ROUND_MM3 = {"dilution120": 13334, "dilution300": 18423, "path600": 11905}   # 2回目(REPORT2.md)
CASES = ("dilution120", "dilution300", "path600")


def load(tag: str):
    t = OUT / f"{tag}_time.json"
    s = OUT / f"{tag}_s2.json"
    if not t.exists():
        return None
    d = json.loads(t.read_text(encoding="utf-8"))
    sc = json.loads(s.read_text(encoding="utf-8")) if s.exists() else None
    return d, sc


def volume_of(sc) -> float | None:
    if sc is None:
        return None
    return float(sc["volume_mm3"]) if "volume_mm3" in sc else None


def passed_of(sc) -> bool | None:
    if sc is None:
        return None
    return bool(sc["valid"]) if "valid" in sc else None


def verdict(vols: list[float], all_pass: bool, mean_ref: float) -> str:
    if not vols:
        return "-"
    r = max(vols) / min(vols)
    if not all_pass or r > FAIL_RATIO:
        return "失敗"
    if r <= PASS_RATIO_MAX and float(np.mean(vols)) <= mean_ref:
        return "合格"
    return "どちらでもない"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--update", nargs="*", default=["quant", "slp", "q3"])
    ap.add_argument("--settings", nargs="*", default=None, help="数える設定(例 S0 S1 S2 S3)。既定は全部")
    a = ap.parse_args()
    rows = {}
    for p in sorted(OUT.glob("*_time.json")):
        tag = p.name[: -len("_time.json")]
        m = re.match(r"(?P<upd>quant|slp|q3)_(?P<case>\w+?)_(?P<setting>S\w+)$", tag)
        if not m:
            continue
        got = load(tag)
        if got is None:
            continue
        d, sc = got
        if a.settings and m["setting"] not in a.settings:
            continue
        rows.setdefault((m["case"], m["upd"]), []).append((m["setting"], d, sc))
    for case in CASES:
        for upd in a.update:
            R = rows.get((case, upd), [])
            if not R:
                continue
            vols = [volume_of(sc) for _s, _d, sc in R if volume_of(sc) is not None]
            ok = [passed_of(sc) for _s, _d, sc in R]
            allpass = all(o is True for o in ok) and len(ok) == len(R)
            print(f"{case} {upd}: n={len(R)} vols={[round(v) for v in vols]} "
                  + (f"mean={np.mean(vols):.0f} min={min(vols):.0f} max={max(vols):.0f} ratio={max(vols) / min(vols):.3f} "
                     f"pass={sum(bool(o) for o in ok)}/{len(ok)} → {verdict(vols, allpass, SECOND_ROUND_MM3[case])}" if vols else ""))


if __name__ == "__main__":
    main()

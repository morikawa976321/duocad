"""r3/out/ の探索の記録(<tag>.json)と採点(<tag>_score2.json)を1つの表にする。

    python r3/collect.py [--prefix r_] [--md]
列: 条件・測り方・係数・順位・体積(採点)・最終安全率(0.667 / 0.5 mm / 15°)・最小幅・不合格の理由・探索秒・評価数・
探索の最後の形の最終安全率(`first_final`。戻りが要ったか)・戻りの段数。
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

OUT = Path(__file__).resolve().parent / "out"


def load(tag: str):
    run = json.loads((OUT / f"{tag}.json").read_text(encoding="utf-8"))
    sc_path = OUT / f"{tag}_score2.json"
    sc = json.loads(sc_path.read_text(encoding="utf-8")) if sc_path.exists() else {}
    bt = run.get("backtrack") or {}
    first = bt.get("first_final_safety_factor")
    checks = bt.get("checks") or []
    bt_fill = sum(1 for c in checks if c.get("verdict") == "fill_infeasible")
    bt_fail = sum(1 for c in checks if c.get("stage") == "full" and c.get("verdict") != "pass")
    final_sf = run.get("final_safety_factor")
    return dict(
        tag=tag, case=run.get("case"), ko=run.get("ko"), measure=run.get("measure"), factor=run.get("factor"),
        rank=run.get("rank"), cap=run.get("max_evals"), state=run.get("state"),
        volume=sc.get("volume_mm3"), sf667=sc.get("safety_factor"), sf500=sc.get("safety_factor_fine"),
        sf15=sc.get("sf_tilt15_worst"), width=sc.get("min_width_mm"), valid=sc.get("valid"), reasons=",".join(sc.get("reasons") or []),
        search_s=run.get("search_seconds"), evals=run.get("evaluations"), term=run.get("termination"),
        first_final=first, backtrack_steps=bt.get("steps_back", bt.get("steps")), bt_fill=bt_fill if bt else None,
        bt_final_fail=bt_fail if bt else None, product_sf=final_sf,
        search_best_sf=run.get("search_best_sf"), n_accepted=run.get("n_accepted"))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--prefix", default="")
    ap.add_argument("--md", action="store_true")
    args = ap.parse_args()
    rows = []
    for p in sorted(OUT.glob(f"{args.prefix}*.json")):
        name = p.stem
        if name.endswith("_score2") or name.endswith("_accepted") or name.startswith("eval_") or name.startswith("fin_"):
            continue
        try:
            rows.append(load(name))
        except Exception as error:  # noqa: BLE001
            print("skip", name, error)
    rows.sort(key=lambda r: (str(r["case"]), str(r["measure"]), -(r["factor"] or 0), str(r["rank"]), str(r["cap"])))
    cols = ["tag", "volume", "sf667", "sf500", "sf15", "width", "reasons", "search_s", "evals", "term", "first_final", "backtrack_steps", "bt_fill", "bt_final_fail"]
    def f(v):
        if v is None: return "-"
        if isinstance(v, float): return f"{v:.4g}" if abs(v) < 1000 else f"{v:.0f}"
        return str(v)
    if args.md:
        print("| " + " | ".join(cols) + " |"); print("|" + "---|" * len(cols))
        for r in rows: print("| " + " | ".join(f(r[c]) for c in cols) + " |")
    else:
        for r in rows: print("  ".join(f"{c}={f(r[c])}" for c in cols))


if __name__ == "__main__":
    main()

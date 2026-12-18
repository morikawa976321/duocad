"""out/width/*.json を表にする(問い1)。使い方: python r3/summarize_width.py [label前置きの絞り込み]"""
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
files = sorted((HERE / "out" / "width").glob("*.json"))
only = sys.argv[1:]
print("| 形 | 要求 | 製品の最小幅 | 細い点 | 塊 | 本当に細い | 保持体 | 拾いすぎ | 本当に細い塊の弦の最小 | 保持体の塊で弦も細い | P1の塊(面積大) | うち中軸が拾った | 中軸の塊のうち P1 が確認 |")
print("|---|---|---|---|---|---|---|---|---|---|---|---|---|")
for p in files:
    d = json.loads(p.read_text(encoding="utf-8"))
    if only and not any(d["label"].startswith(o) for o in only):
        continue
    cl = d["clusters"]
    req, tol = d["required_mm"], d["tolerance_mm"]
    thin = [c for c in cl if c["klass"] == "thin"]
    keep = [c for c in cl if c["klass"] == "keep"]
    over = [c for c in cl if c["klass"] == "overpick"]
    keep_thin = [c for c in keep if c["aligned_chord_min"] < req - tol]
    p1 = d.get("p1", {})
    p1c = p1.get("clusters", [])
    hit = sum(1 for c in p1c if c["medial_hit"])
    conf = sum(1 for c in cl if c.get("p1_confirmed"))
    mn = min((c["aligned_chord_min"] for c in thin), default=None)
    print(f"| {d['label']} | {req} | {d['min_width_mm'] and round(d['min_width_mm'], 2)} | {d['thin_points']} | {len(cl)} | {len(thin)} | {len(keep)} | {len(over)} | "
          f"{'-' if mn is None else round(mn, 2)} | {len(keep_thin)}/{len(keep)} | {len(p1c)} | {hit} | {conf}/{len(cl)} |")

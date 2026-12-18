"""報告用の表(markdown)を標準出力へ出す。数字はすべて r3/out/ の JSON から取り直す。

    python r3/build_report.py
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
OUT = HERE / "out"
sys.path.insert(0, str(HERE))
import analyze  # noqa: E402
from shape_eval import FINE_MEASURES, SEARCH_MEASURES  # noqa: E402

PY = sys.executable
NAMES = {"h8c-q1": "h8c-q1 (今)"}


def r_tables():
    paths = sorted(OUT.glob("eval_*.jsonl"))
    rows = analyze.load(paths)
    parts = []
    for label, band in (("探索の帯(記録した探索SF 9.6 以下)", 9.6), ("全部", None)):
        for group, names, grid in (("search", SEARCH_MEASURES, "2 mm(探索の格子)"), ("fine2", FINE_MEASURES, "1 mm(同じ形を2分割)")):
            sel, out = analyze.table(rows, band, "min", group, names)
            lines = [f"**{label} / {grid} / 形 {len(sel)}**", "",
                     "| 測り方 | n | 最小 | 5% | 中央 | 95% | 最大 | sd(ln R) | 最大/最小 |", "|---|---|---|---|---|---|---|---|---|"]
            for name, s in sorted(out.items(), key=lambda kv: kv[1]["sd_ln"]):
                lines.append(f"| {NAMES.get(name, name)} | {s['n']} | {s['min']:.2f} | {s['p5']:.2f} | {s['med']:.2f} | {s['p95']:.2f} | {s['max']:.2f} | "
                             f"{s['sd_ln']:.3f} | {s['maxmin']:.2f} |")
            parts.append("\n".join(lines))
    return "\n\n".join(parts), rows


def sample_summary(rows):
    by = {}
    for r in rows:
        by.setdefault(r["case"], []).append(r)
    lines = ["| 条件 | 形 | 立方セル数 | 記録した探索SF | 最終検査 sf0.667 | 最終検査 sf0.5 |", "|---|---|---|---|---|---|"]
    for case, rs in by.items():
        c = [r["cells"] for r in rs]
        s = [r["search_sf_recorded"] for r in rs]
        a = [r["truth"].get("sf667") for r in rs if r["truth"].get("sf667")]
        b = [r["truth"].get("sf500") for r in rs if r["truth"].get("sf500")]
        lines.append(f"| {case} | {len(rs)} | {min(c)}〜{max(c)} | {min(s):.2f}〜{max(s):.2f} | {min(a):.2f}〜{max(a):.2f} | {min(b):.2f}〜{max(b):.2f} |")
    return "\n".join(lines)


def run(script, *args):
    env = {**__import__("os").environ, "PYTHONIOENCODING": "utf-8"}
    p = subprocess.run([PY, str(HERE / script), *args], capture_output=True, text=True, encoding="utf-8", env=env, cwd=ROOT)
    return "\n".join(l for l in p.stdout.splitlines() if not l.startswith("peak_memory_gb"))


def fin_starts():
    out = {}
    for p in (HERE / "tasks_done").glob("*.json"):
        d = json.loads(p.read_text(encoding="utf-8"))
        cmd = d.get("cmd") or []
        if any(str(c).endswith("finish_fine.py") for c in cmd) and "--tag" in cmd and d.get("exit") == 0:
            out[cmd[cmd.index("--tag") + 1]] = Path(cmd[cmd.index("--rec") + 1]).stem.replace("_accepted", "")
    return out


def fin_table():
    starts = fin_starts()
    base = {"dilution120": 15091.0, "path600": 10403.0, "dilution300": 19524.0}
    lines = ["| 名前 | 出発の形 | 削る順 | 最小幅の規則 | 出発 sf | 終わり sf | セル数 | 軽くなった | 解いた回数 | 秒 | score2 体積 | 基準比 | sf0.667 | sf0.5 | 最小幅 | 理由 |",
             "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for p in sorted(OUT.glob("fin_*.json")):
        if p.stem.endswith("_score2"):
            continue
        d = json.loads(p.read_text(encoding="utf-8"))
        if "start_sf" not in d:
            continue
        sp = OUT / f"{p.stem}_score2.json"
        s = json.loads(sp.read_text(encoding="utf-8")) if sp.exists() else {}
        case = d.get("case") or ("dilution120" if "dil120" in p.stem else "path600")
        vol = s.get("volume_mm3")
        rel = f"{100 * (vol / base[case] - 1):+.1f}%" if vol else "-"
        start = starts.get(p.stem, "-")
        nomw = "なし" if "nomw" in p.stem else "あり"
        invalid = "sf_below_target" in (s.get("reasons") or [])
        lines.append(f"| {p.stem} | {start}[{d['index']}] | {d['rank']} | {nomw} | {d['start_sf']:.3f} | {d['end_sf']:.3f} | {d['start_cells']}→{d['end_cells']} | "
                     f"{100 * (1 - d['end_cells'] / d['start_cells']):.1f}% | {d['solves']} | {d['fine_seconds']:.0f} | "
                     f"{vol:.0f} | {rel} | {s.get('safety_factor', float('nan')):.3f} | {s.get('safety_factor_fine', float('nan')):.3f} | "
                     f"{s.get('min_width_mm', float('nan')):.2f} | {','.join(s.get('reasons') or []) or '-'}{' (出発の形が最終検査で不合格: 無効)' if invalid else ''} |")
    return "\n".join(lines)


def main():
    """表を標準出力へ(markdown)。報告の文章は書かない(数字の取り直しだけ)。"""
    rt, rows = r_tables()
    print("### 標本\n\n" + sample_summary(rows))
    print("\n### 測り方ごとの R\n\n" + rt)
    print("\n### 条件ごとの R\n\n" + run("by_case.py", *map(str, sorted(OUT.glob("eval_*.jsonl")))))
    print("\n### 係数掃引\n\n" + run("sweep_table.py"))
    print("\n### 仕上げ\n\n" + fin_table())


if __name__ == "__main__":
    main()

"""shape_eval の出力(jsonl)から、測り方ごとの比 R の分布を表にする。

    python r3/analyze.py r3/out/eval_*.jsonl [--band 9.6] [--ref sf667|sf500|min]
R = 探索の格子の安全率(測り方 M) / 最終検査の安全率。帯 = 記録した探索の安全率(今の測り方)が band 以下の形。
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

import numpy as np


def load(paths):
    rows = []
    for p in paths:
        for line in Path(p).read_text(encoding="utf-8").splitlines():
            if line.strip():
                rows.append(json.loads(line))
    return rows


def ref_value(row, ref):
    t = row.get("truth") or {}
    a, b = t.get("sf667"), t.get("sf500")
    if ref == "sf667":
        return a
    if ref == "sf500":
        return b
    return None if a is None or b is None else min(a, b)


def stats(values):
    v = np.asarray(values, dtype=float)
    if v.size == 0:
        return None
    ln = np.log(v)
    return dict(n=int(v.size), min=float(v.min()), p5=float(np.percentile(v, 5)), med=float(np.median(v)),
                p95=float(np.percentile(v, 95)), max=float(v.max()), sd_ln=float(ln.std(ddof=1)) if v.size > 1 else float("nan"),
                maxmin=float(v.max() / v.min()))


def table(rows, band, ref, group, names):
    sel = [r for r in rows if r.get("truth") and ref_value(r, ref) and (band is None or r["search_sf_recorded"] <= band)]
    out = {}
    for name in names:
        vals = []
        for r in sel:
            sf = (r.get(group) or {}).get(name)
            if sf:
                vals.append(sf / ref_value(r, ref))
        s = stats(vals)
        if s:
            out[name] = s
    return sel, out


def fmt(out):
    lines = [f"{'measure':10s} {'n':>3s} {'min':>6s} {'p5':>6s} {'med':>6s} {'p95':>6s} {'max':>6s} {'sd_ln':>6s} {'max/min':>7s}"]
    for name, s in sorted(out.items(), key=lambda kv: kv[1]["sd_ln"]):
        lines.append(f"{name:10s} {s['n']:3d} {s['min']:6.2f} {s['p5']:6.2f} {s['med']:6.2f} {s['p95']:6.2f} {s['max']:6.2f} "
                     f"{s['sd_ln']:6.3f} {s['maxmin']:7.2f}")
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("paths", nargs="+")
    ap.add_argument("--band", type=float, default=9.6)
    ap.add_argument("--ref", default="sf667", choices=["sf667", "sf500", "min"])
    ap.add_argument("--case", default=None)
    args = ap.parse_args()
    rows = load(args.paths)
    if args.case:
        rows = [r for r in rows if r["case"] == args.case]
    from shape_eval import SEARCH_MEASURES, FINE_MEASURES  # noqa: E402
    for label, band in (("全体", None), (f"帯(探索SF<={args.band})", args.band)):
        for group, names in (("search", SEARCH_MEASURES), ("fine2", FINE_MEASURES)):
            sel, out = table(rows, band, args.ref, group, names)
            print(f"\n== {label} / {'2 mm' if group == 'search' else '1 mm'} / ref={args.ref} / 形 {len(sel)} ==")
            print(fmt(out))


if __name__ == "__main__":
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    main()

"""寸法の当てはめ: 設計者が決めたトポロジー（関数）の寸法を、安全率 >= 目標の範囲で体積が減る方へ動かす。

乱択の山登り（1変数か2変数をずらし、良くなれば採る。歩幅は失敗が続くと縮める）。格子の量子化で安全率が
階段状に動くので、勾配を使わない。
使い方: python designer/search.py <case> <module> <func> <spec.json> <iters> <tag>
spec.json: {"固定": {...}, "可変": {"名前": [初期値, 下限, 上限, 歩幅], ...}}  （"名前" は "pa1.0" のように添字も可）
"""
from __future__ import annotations

import importlib
import json
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import evaluate as ev  # noqa: E402
import geom as g  # noqa: E402

TARGET = 2.06


def assemble(fixed: dict, names, x):
    kw = json.loads(json.dumps(fixed))
    for n, v in zip(names, x):
        if "." in n:
            base, i = n.split(".")
            kw[base][int(i)] = float(v)
        else:
            kw[n] = float(v)
    return kw


def objective(r):
    if r is None:
        return 1e9
    if r["failed"] or r["outside"] or r["conditions"] != "pass":
        return 1e9
    short = max(0.0, TARGET - r["sf"])
    return r["volume"] * (1.0 + 4.0 * short)


def main():
    case_name, mod_name, fn_name, spec_path, iters, tag = sys.argv[1:7]
    spec = json.loads(Path(spec_path).read_text(encoding="utf-8"))
    fixed, var = spec["fixed"], spec["var"]
    names = list(var)
    x = np.array([var[n][0] for n in names], float)
    lo = np.array([var[n][1] for n in names], float)
    hi = np.array([var[n][2] for n in names], float)
    step = np.array([var[n][3] for n in names], float)
    fn = getattr(importlib.import_module(mod_name), fn_name)
    case = ev.Case(case_name)
    log = Path(f"work/search_{tag}.log").open("a", encoding="utf-8")
    rng = np.random.default_rng(0)

    def run(xv):
        kw = assemble(fixed, names, xv)
        try:
            v, f = g.to_arrays(fn(**kw))
            r = case.analyze(v, f)
        except Exception as e:  # 形が作れない・採点の前処理に落ちる寸法は捨てる
            r = None
            log.write(f"ERR {kw} {str(e)[:120]}\n")
        return kw, r

    kw, r = run(x)
    best = (objective(r), x.copy(), kw, r)
    log.write(f"start J={best[0]:.0f} {kw} {ev.fmt(r) if r else ''}\n"); log.flush()
    fails = 0
    for it in range(int(iters)):
        y = best[1].copy()
        k = rng.choice(len(names), size=min(len(names), rng.integers(1, 3)), replace=False)
        y[k] += rng.normal(0, 1, len(k)) * step[k]
        y = np.clip(y, lo, hi)
        kw, r = run(y)
        J = objective(r)
        if J < best[0]:
            best = (J, y, kw, r)
            fails = 0
            log.write(f"{it} BEST J={J:.0f} {json.dumps(kw)} {ev.fmt(r)}\n")
        else:
            fails += 1
            if fails >= 6:
                step *= 0.7
                fails = 0
            log.write(f"{it} J={J:.0f} sf={r['sf'] if r else None}\n")
        log.flush()
    Path(f"work/best_{tag}.json").write_text(json.dumps(best[2]), encoding="utf-8")
    log.write(f"DONE {json.dumps(best[2])}\n")
    case.close()


if __name__ == "__main__":
    main()

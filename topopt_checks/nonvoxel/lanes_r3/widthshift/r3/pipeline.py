"""探索と採点を順に回す(続きから再開できる)。1本の job.py の仕事として走らせ、各工程は別プロセスで走らせてメモリを返す。

使い方: python r3/pipeline.py <stream名>      stream は STREAMS の項目(下)。出力は r3/out/shift/ と r3/out/score/。
項目: ("search", case, tag, dx,dy,dz) 探索 / ("score", case, tag) 採点 / ("rescore", case, tag, stag, dx,dy,dz) 採点の格子だけずらす
"""
from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
PY = str(ROOT / ".venv" / "Scripts" / "python.exe")
SHIFTS = {"s0": (0, 0, 0), "x05": (0.5, 0, 0), "x10": (1.0, 0, 0), "x15": (1.5, 0, 0), "y05": (0, 0.5, 0), "y10": (0, 1.0, 0),
          "z05": (0, 0, 0.5), "z10": (0, 0, 1.0), "c05": (0.5, 0.5, 0.5), "c10": (1.0, 1.0, 1.0),
          # 0.5 mm の細かい格子は 0.5 mm 単位のずらしでは同じ格子点になる。採点の格子だけを変えるときは 1/4 mm を使う
          "x025": (0.25, 0, 0), "y025": (0, 0.25, 0), "c025": (0.25, 0.25, 0.25)}


def items(cases, tags, rescore=True, search=True, scoring=True, rtags=None):
    """search=True で探索(と s0 の trace)、scoring=True で採点と、s0 の形を採点の格子だけずらした測り直しを並べる。"""
    out = []
    for case in cases:
        for t in tags:
            if search:
                out += [("search", case, t, *SHIFTS[t])]
                if t == "s0":
                    out += [("trace", case, "s0")]
            if scoring:
                out += [("score", case, t)]
        if rescore and scoring:
            out += [("rescore", case, "s0", t, *SHIFTS[t]) for t in (rtags or tags) if t != "s0"]
    return out


ALL = list(SHIFTS)
TAGS8 = ["s0", "x05", "x10", "y05", "y10", "z05", "z10", "c05"]
RTAGS = ["x05", "y05", "z05", "c05"]
LAB = "<lab>"
HANGER_AN = [("analyze", "hanger90", "base_hanger90", f"{LAB}/ref/baseline/hanger90.npz", False),
             ("analyze", "hanger90", "ls2_hanger90", f"{LAB}/lanes/levelset/submissions2/hanger90.npz", True)]
LAB = "<lab>"
BASE = [("analyze", c, f"{pre}_{c}", f"{LAB}/{path}", False) for pre, c, path in
        [("A", "dilution120", "ref/baseline_keepout/A_dilution120.npz"), ("A", "dilution300", "ref/baseline_keepout/A_dilution300.npz"),
         ("A", "path600", "ref/baseline_keepout/A_path600.npz"),
         ("base", "dilution120", "ref/baseline/dilution120.npz"), ("base", "dilution300", "ref/baseline/dilution300.npz"),
         ("base", "path600", "ref/baseline/path600.npz"), ("base", "path3000", "ref/baseline/path3000.npz")]]
LEVELSET = [("analyze", c, f"ls2_{c}", f"{LAB}/lanes/levelset/submissions2/{c}.npz", True)
            for c in ("dilution120", "dilution300", "path600", "path3000")]
HANGER = [("score", "hanger90", "s0"),
          ("search", "hanger90", "x10", 1.0, 0, 0), ("score", "hanger90", "x10"),
          ("search", "hanger90", "c05", 0.5, 0.5, 0.5), ("score", "hanger90", "c05")]
STREAMS = {
    "a": ([("eval", "-", "eval_detectors")] + BASE + LEVELSET
          + items(["path600", "dilution120"], TAGS8, rtags=RTAGS)
          + [("trace", "dilution300", "s0")]
          + items(["dilution300"], ["s0"], search=False, rtags=RTAGS)),
    "r": [("rescore", c, "s0", t, *SHIFTS[t]) for c in ("path600", "dilution120", "dilution300") for t in ("x025", "y025", "c025")],
    "h": HANGER_AN + [("rescore", c, "s0", t, *SHIFTS[t]) for c in ("path600", "dilution120", "dilution300") for t in ("x025", "y025", "c025")] + HANGER,
    "b": items(["dilution300"], TAGS8, rescore=False),
}


def run(cmd, log):
    t0 = time.time()
    with open(log, "a", encoding="utf-8") as f:
        f.write(f"\n$ {' '.join(cmd)}\n")
        p = subprocess.run(cmd, cwd=ROOT, stdout=f, stderr=subprocess.STDOUT, env=None)
    return p.returncode, time.time() - t0


def main() -> None:
    name = sys.argv[1]
    plan = STREAMS[name] if name in STREAMS else json.loads(Path(name).read_text(encoding="utf-8"))
    log = HERE / "out" / f"pipeline_{Path(name).stem}.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    (HERE / "out" / "score").mkdir(exist_ok=True)
    for it in plan:
        kind, case, tag = it[0], it[1], it[2]
        if kind == "eval":
            out = HERE / "out" / "eval_detectors.json"
            if out.exists():
                continue
            code, sec = run([PY, "r3/eval_detectors.py", "--seeds", "4"], log)
        elif kind == "wdist":
            code, sec = run([PY, "r3/width_dist.py"], log)
        elif kind == "trace":
            out = HERE / "out" / "trace" / f"{case}_{tag}.json"
            npz = HERE / "out" / "shift" / f"{case}_{tag}.npz"
            if out.exists() or not npz.exists():
                continue
            code, sec = run([PY, "r3/trace_guarantee.py", case, str(npz), f"{case}_{tag}"], log)
        elif kind == "analyze":
            out = HERE / "out" / "width" / f"{tag}.json"
            if out.exists():
                continue
            cmd = [PY, "r3/analyze_width.py", case, it[3], tag, "--png-dir", f"r3/out/sections/{tag}"]
            code, sec = run(cmd + (["--finalize"] if it[4] else []), log)
        elif kind == "search":
            out = HERE / "out" / "shift" / f"{case}_{tag}.json"
            if out.exists():
                continue
            code, sec = run([PY, "r3/run_shift.py", case, *map(str, it[3:6]), tag], log)
        elif kind == "score":
            out = HERE / "out" / "score" / f"{case}_{tag}.json"
            npz = HERE / "out" / "shift" / f"{case}_{tag}.npz"
            if out.exists() or not npz.exists():
                continue
            code, sec = run([PY, "r3/score_shifted.py", case, str(npz), str(out)], log)
        else:
            stag = it[3]
            out = HERE / "out" / "score" / f"{case}_{tag}_on_{stag}.json"
            npz = HERE / "out" / "shift" / f"{case}_{tag}.npz"
            if out.exists() or not npz.exists():
                continue
            code, sec = run([PY, "r3/score_shifted.py", case, str(npz), str(out), *map(str, it[4:7])], log)
        with open(log, "a", encoding="utf-8") as f:
            f.write(f"## {it} exit={code} {sec:.0f}s\n")


if __name__ == "__main__":
    main()

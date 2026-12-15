"""全提出物と基準形を四面体で解き直し、ボクセル採点の値と並べる。結果は results/ に1件1ファイル(既にあれば飛ばす)。

    .venv/Scripts/python.exe -m bodyfit.run_all [--jobs 2] [--only <tag-substring>] [--vox]

--vox を付けると、ref/rescored に無いボクセル採点(0.667 / 0.5 mm)を score2.py で測って results/vox_*.json に置く。
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import json
import subprocess
import sys
from pathlib import Path

LAB = Path(__import__("pathlib").Path(__file__).resolve().parents[3].as_posix())
HERE = Path(__file__).resolve().parent.parent
PY = str(HERE / ".venv" / "Scripts" / "python.exe")
CASES = ("dilution120", "dilution300", "path600", "path3000")


def jobs():
    out = [("baseline", c, LAB / "ref" / "baseline" / f"{c}.npz") for c in CASES]
    for ab in "AB":
        out += [(f"baseline-keepout{ab}", c, LAB / "ref" / "baseline_keepout" / f"{ab}_{c}.npz") for c in CASES]
    for lane in sorted((LAB / "lanes").iterdir()):
        for sub, tag in (("submissions", lane.name), ("submissions2", lane.name + "-r2"),
                         ("submissions_tilt", lane.name + "-tilt")):
            out += [(tag, c, lane / sub / f"{c}.npz") for c in CASES]
    return [j for j in out if j[2].exists()]


def tet_job(job, h0, levels):
    tag, case, npz = job
    dst = HERE / "results" / f"{tag}_{case}.json"
    if dst.exists():
        return tag, case, "cached"
    log = HERE / "logs" / f"{tag}_{case}.log"
    with open(log, "w", encoding="utf-8") as fh:
        p = subprocess.run([PY, "-u", "-m", "bodyfit.verify", case, str(npz), "--h0", str(h0), "--levels", levels,
                            "--json", str(dst)], cwd=HERE, stdout=fh, stderr=subprocess.STDOUT)
    return tag, case, f"exit {p.returncode}"


def vox_job(job):
    tag, case, npz = job
    dst = HERE / "results" / f"vox_{tag}_{case}.json"
    rescored = LAB / "ref" / "rescored" / f"{tag}_{case}_667.json"
    if dst.exists() or rescored.exists():
        return tag, case, "cached"
    p = subprocess.run([PY, str(LAB / "ref" / "score2.py"), case, str(npz), "--json", str(dst)],
                       cwd=LAB / "ref", stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return tag, case, f"vox exit {p.returncode}"


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--jobs", type=int, default=2)
    ap.add_argument("--only", default="")
    ap.add_argument("--vox", action="store_true")
    ap.add_argument("--h0", type=float, default=3.0)
    ap.add_argument("--levels", default="1.0,0.5")
    a = ap.parse_args()
    todo = [j for j in jobs() if a.only in f"{j[0]}_{j[1]}"]
    print(len(todo), "jobs", flush=True)
    with cf.ThreadPoolExecutor(a.jobs) as ex:
        futs = [ex.submit(vox_job, j) if a.vox else ex.submit(tet_job, j, a.h0, a.levels) for j in todo]
        for f in cf.as_completed(futs):
            print(*f.result(), flush=True)

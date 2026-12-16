"""形を作って score2 で採点し、要約を r3/out/summary.jsonl に1行足す。

使い方: <python> r3/rs.py <tag> <case> [--shift f] [--module m] [--cpu] [--no-score] [--opt k=v ...]
出力: r3/out/<tag>_<case>.npz / .run.json / .score.json
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LAB = ROOT.parents[1]
PY = str(ROOT / ".venv" / "Scripts" / "python.exe")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("tag")
    ap.add_argument("case")
    ap.add_argument("--shift", type=float, default=0.0)
    ap.add_argument("--module", default="proto")
    ap.add_argument("--opt", nargs="*")
    ap.add_argument("--score-only", action="store_true")
    ap.add_argument("--cpu", action="store_true", help="形を作る側だけ FEM を CPU で解く(所要時間を今の方式と並べる計測用)")
    ap.add_argument("--peelfix-grow", type=float, default=0.0)
    ap.add_argument("--peelfix", action="store_true", help="形は作らず、今の方式の完成形(ref/baseline_keepout/A_<case>.npz)に peelfix.py を掛ける")
    ap.add_argument("--keepwidth", nargs="+", help="形は作らず keepwidth.py <case> <形.npz ...> を走らせ、出力を r3/out/<tag>_<case>.keepwidth.txt に書く")
    ap.add_argument("--no-score", action="store_true", help="採点しない(所要時間の計測用。形と run.json だけ残す)")
    args = ap.parse_args()
    stem = ROOT / "r3" / "out" / f"{args.tag}_{args.case}"
    if args.keepwidth:
        r = subprocess.run([PY, str(ROOT / "r3" / "keepwidth.py"), args.case, *[str(ROOT / x) for x in args.keepwidth]],
                           cwd=ROOT, capture_output=True, text=True, encoding="utf-8")
        Path(f"{stem}.keepwidth.txt").write_text(r.stdout + r.stderr[-2000:], encoding="utf-8")
        sys.exit(r.returncode)
    if args.peelfix:
        r = subprocess.run([PY, str(ROOT / "r3" / "peelfix.py"), args.case,
                            str(LAB / "ref" / "baseline_keepout" / f"A_{args.case}.npz"), f"{stem}.npz", "--grow", str(args.peelfix_grow)], cwd=ROOT)
        if r.returncode:
            sys.exit(r.returncode)
    elif not args.score_only:
        cmd = [PY, str(ROOT / "r3" / "run_sdf.py"), args.case, "--out", f"{stem}.npz", "--module", args.module]
        if args.shift:
            cmd += ["--shift", str(args.shift)]
        if args.opt:
            cmd += ["--opt", *args.opt]
        env = dict(os.environ, LAB_FEM_DEVICE="cpu") if args.cpu else None
        r = subprocess.run(cmd, cwd=ROOT, env=env)
        if r.returncode:
            sys.exit(r.returncode)
    if args.no_score:
        return
    r = subprocess.run([PY, str(LAB / "ref" / "score2.py"), args.case, f"{stem}.npz", "--json", f"{stem}.score.json"],
                       cwd=ROOT, stdout=subprocess.DEVNULL)
    if r.returncode:
        sys.exit(r.returncode)
    rj = Path(f"{stem}.run.json")
    run = json.loads(rj.read_text(encoding="utf-8")) if rj.exists() else {}
    sc = json.loads(Path(f"{stem}.score.json").read_text(encoding="utf-8"))
    row = dict(tag=args.tag, case=args.case, valid=sc.get("valid"), reasons=sc.get("reasons"),
               vol=sc.get("volume_mm3"), sf=sc.get("safety_factor"), sf_fine=sc.get("safety_factor_fine"),
               spacing=sc.get("spacing_mm"), spacing_fine=sc.get("spacing_fine_mm"), tilt15=sc.get("sf_tilt15_worst"),
               min_width=sc.get("min_width_mm"), width_req=sc.get("min_width_requested_mm"), width_status=sc.get("width_status"),
               thin_points=sc.get("thin_points"), keepout_mm3=sc.get("keepout_mm3"),
               search_s=run.get("search_seconds"), est_nom=run.get("est_nom_sf"), est_rob=run.get("est_rob_sf"),
               fem_vol=run.get("fem_volume_mm3"), mode=run.get("selection_mode"), shift=args.shift, module=args.module)
    with open(ROOT / "r3" / "out" / "summary.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False, default=float) + "\n")
    print(json.dumps(row, ensure_ascii=False, default=float))


if __name__ == "__main__":
    main()

"""採点のボクセル解析を細かい格子で解き直し、安全率が格子の間隔でどう動くかを見る。

使い方: <python> fine_check.py <case> <名前=mesh.npz> ... [--spacing 0.667,0.5,0.4,0.3334]
"""
import argparse
import json
import pathlib
import time

import numpy as np

import score

REF = pathlib.Path(__file__).resolve().parent


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("case")
    ap.add_argument("meshes", nargs="+")
    ap.add_argument("--spacing", default="0.667,0.5,0.4,0.3334")
    args = ap.parse_args()
    out = REF / "rescored" / f"fine_{args.case}.json"
    rows = json.loads(out.read_text(encoding="utf-8")) if out.exists() else {}
    for spec in args.meshes:
        name, path = spec.split("=", 1)
        d = np.load(path)
        for text in args.spacing.split(","):
            score.final_check.MEASURE_SPACING_MM = float(text)
            t = time.time()
            r = score.score(args.case, d["vertices"], d["faces"])
            row = {k: r.get(k) for k in ("safety_factor", "spacing_mm", "peak_mpa", "top_area_mpa")}
            row["seconds"] = round(time.time() - t)
            rows.setdefault(name, {})[text] = row
            out.write_text(json.dumps(rows, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
            print(name, text, json.dumps(row, default=float), flush=True)


if __name__ == "__main__":
    main()

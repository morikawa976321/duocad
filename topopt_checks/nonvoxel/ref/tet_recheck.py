"""bodyfit の検証器を、直接法だけで解き直す(反復法が収束しなかった値の確かめ)。

使い方(lanes/bodyfit の .venv で): python tet_recheck.py <case> <名前=mesh.npz> ... [--levels 1.0]
"""
import argparse
import json
import pathlib
import sys

import numpy as np

REF = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(REF.parent / "lanes" / "bodyfit"), str(REF)]

from bodyfit import tet10, verify  # noqa: E402

tet10.Model.solve.__defaults__ = (3_000_000,)  # direct_max_dof: 常に pardiso
verify.MAX_DOF = 1_200_000
tet10.PARDISO_LIMIT_MB = 10_000  # 担当の上限(1プロセス 4GB 向け)は外す。空きを見て回す


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("case")
    ap.add_argument("meshes", nargs="+")
    ap.add_argument("--h0", type=float, default=3.0)
    ap.add_argument("--levels", default="1.0")
    args = ap.parse_args()
    levels = tuple(float(x) for x in args.levels.split(",") if x)
    for spec in args.meshes:
        name, path = spec.split("=", 1)
        d = np.load(path)
        out = verify.run(args.case, d["vertices"], d["faces"], args.h0, levels, log=lambda *a: None)
        (REF / "rescored" / f"tet_{name}_{args.case}.json").write_text(
            json.dumps(out, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
        for l in out["levels"]:
            print(name, f"h{l.get('spacing')}",
                  f"dof {l.get('dof')} res {l.get('residual', float('nan')):.0e} sf {l['sf']:.2f} "
                  f"sigma4 {l['sigma4_mpa']:.1f} comp {l.get('tip_compliance', 0):.1f} peak_mb {l.get('peak_mb', 0):.0f}"
                  if "sf" in l else l.get("skipped") or l.get("error"), flush=True)


if __name__ == "__main__":
    main()

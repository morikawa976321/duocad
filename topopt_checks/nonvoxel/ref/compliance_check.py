"""ボクセル採点が解いた場の全体の硬さ(荷重 x 変位の和)を出し、四面体の値と比べる。

使い方: <python> compliance_check.py <case> <名前=mesh.npz> ... [--spacing 0.667,0.3334]
単位要素の解 u は、実寸の変位の E*h 倍なので f·u / (E*h) [N·mm] が四面体側の F·u に対応する。
"""
import argparse

import numpy as np

import score
from duocad.topopt import final_check

_solve = final_check.acceptance.solve_material
SEEN = {}


def solve_material(material, grid, fixed, load, *, youngs_modulus_mpa, solver, solve_info=None):
    out = _solve(material, grid, fixed, load, youngs_modulus_mpa=youngs_modulus_mpa, solver=solver,
                 solve_info=solve_info)
    model, _, u = out[0], out[1], out[2]
    SEEN.update(compliance=float(model.f @ u) / (youngs_modulus_mpa * grid.spacing),
                load_abs_n=float(np.abs(model.f).sum()), residual=out[4])
    return out


final_check.acceptance.solve_material = solve_material


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("case")
    ap.add_argument("meshes", nargs="+")
    ap.add_argument("--spacing", default="0.667,0.3334")
    args = ap.parse_args()
    for spec in args.meshes:
        name, path = spec.split("=", 1)
        d = np.load(path)
        for text in args.spacing.split(","):
            final_check.MEASURE_SPACING_MM = float(text)
            r = score.score(args.case, d["vertices"], d["faces"])
            print(name, text, f"sf {r['safety_factor']:.2f} compliance {SEEN['compliance']:.1f} "
                  f"load {SEEN['load_abs_n']:.1f} residual {SEEN['residual']:.0e}", flush=True)


if __name__ == "__main__":
    main()

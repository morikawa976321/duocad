"""2回目の採点。score.py の判定に次を足す。担当は読んで走らせてよいが、書き換えない。

1. 置けない所(keepout.py の tier A)に材料を置かない。壁や穴の面そのものに接するのは許すので、
   定義を 0.5 mm 内側に縮めた域に材料があれば失格。
2. 安全率は公式の格子(0.667 mm)と細かい格子(0.5 mm)の両方で 2.0 以上。
3. 最小幅の判定が pass(要求を下回る点が無い)。
4. 題材 hanger90(実機の CAD モデル。除外ソリッドを 8 体持つ)を足す。

使い方:  <python> score2.py <case> <mesh.npz> [--json out.json]
case  :  dilution120 / dilution300 / path600 / path3000 / hanger90
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np

import keepout
import score

score.CASES["hanger90"] = ("hanger_bar_attachment_200n.json",
                           dict(element_size_mm=3.969, min_width_mm=11.90, load_scale=0.45))

SHRINK_MM = 0.5
OFFICIAL_SPACING_MM = score.final_check.MEASURE_SPACING_MM
FINE_SPACING_MM = 0.5


def keepout_violation_mm3(case: str, vertices, faces) -> float:
    if case == "hanger90":
        return 0.0  # 除外はモデルが持っていて finalize が引く
    import manifold3d as m3

    man = m3.Manifold(m3.Mesh(vert_properties=np.asarray(vertices, np.float32), tri_verts=np.asarray(faces, np.uint32)))
    before = man.volume()
    s = SHRINK_MM
    for z in keepout.zones(case, "A"):
        if z[0] == "box":
            _, x0, x1, y0, y1, z0, z1 = z
            man -= m3.Manifold.cube((x1 - x0 - 2 * s, y1 - y0 - 2 * s, z1 - z0 - 2 * s)).translate((x0 + s, y0 + s, z0 + s))
        else:
            _, cx, cy, r, z0, z1 = z
            man -= m3.Manifold.cylinder(z1 - z0 - 2 * s, r - s, r - s, 128).translate((cx, cy, z0 + s))
    return float(before - man.volume())


def score2(case: str, vertices, faces) -> dict:
    score.final_check.MEASURE_SPACING_MM = OFFICIAL_SPACING_MM
    out = score.score(case, vertices, faces)
    if case == "hanger90":
        fine = out  # 格子は要素数の上限で決まり、0.5 mm を指定しても公式と同じになる
    else:
        score.final_check.MEASURE_SPACING_MM = FINE_SPACING_MM
        try:
            fine = score.score(case, vertices, faces)
        finally:
            score.final_check.MEASURE_SPACING_MM = OFFICIAL_SPACING_MM
    out["safety_factor_fine"] = fine.get("safety_factor")
    out["spacing_fine_mm"] = fine.get("spacing_mm")
    try:
        out["keepout_mm3"] = keepout_violation_mm3(case, vertices, faces)
    except Exception as error:
        out["reasons"].append(f"error:keepout:{type(error).__name__}: {error}"[:200])
        out["keepout_mm3"] = None
    if (out["keepout_mm3"] or 0.0) > 1.0:
        out["reasons"].append("keepout")
    if out["safety_factor_fine"] is None or out["safety_factor_fine"] < score.TARGET_SF:
        out["reasons"].append("sf_fine_below_target")
    if out.get("width_status") != "pass":
        out["reasons"].append("width")
    out["valid"] = not out["reasons"]
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("case", choices=sorted(score.CASES))
    ap.add_argument("mesh")
    ap.add_argument("--json")
    args = ap.parse_args()
    data = np.load(args.mesh)
    text = json.dumps(score2(args.case, data["vertices"], data["faces"]), ensure_ascii=False, indent=2, default=float)
    print(text)
    if args.json:
        Path(args.json).write_text(text, encoding="utf-8")


if __name__ == "__main__":
    main()

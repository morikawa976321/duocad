"""規則の域と正解域の当たり外れ(criteria.py の 1 と 2)。

使い方: .venv/Scripts/python.exe r3/eval_zones.py <model.json> <spacing_mm> <ruleset> [--json out.json]
ruleset: S0(穴の円柱だけ) S1(座面 1.67倍) S2(座面 2.0倍 = 既定) の後ろに +L4(荷重の柱 4 mm) +LI(荷重の柱 無限) +NL(荷重の穴なし) を足せる。
"""
from __future__ import annotations

import argparse
import dataclasses
import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "r3"))
sys.path.insert(0, "<lab>/ref")

from inspect_models import open_doc  # noqa: E402
from duocad import optimize_run  # noqa: E402
from duocad.topopt import auto_keepout as ak  # noqa: E402
from duocad.topopt import design_space as ds  # noqa: E402
from duocad.topopt import voxelize as vx  # noqa: E402
import keepout as ref_keepout  # noqa: E402


def occ_box(x0, x1, y0, y1, z0, z1):
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
    from OCP.gp import gp_Pnt
    return BRepPrimAPI_MakeBox(gp_Pnt(x0, y0, z0), x1 - x0, y1 - y0, z1 - z0).Shape()


def ref_components(case_family: str, group: str):
    out = []
    for i, z in enumerate(ref_keepout.ZONES[case_family][group]):
        if z[0] == "box":
            out.append((f"{group}{i}-box", occ_box(*z[1:])))
        else:
            _, cx, cy, r, z0, z1 = z
            out.append((f"{group}{i}-cyl{r:g}", ak._cylinder((cx, cy, 0.0), (0, 0, 1), r, z0, z1)))
    return out


HANGER_FIX = {"body-609087697084": "access", "body-548c07a0c883": "access", "body-eeefe465100f": "access",
              "body-b67b4aaac9de": "hole", "body-ff5bf479a325": "hole", "body-660e19ef5cff": "hole",
              "body-9fa0973f9081": "wall"}
HANGER_LOAD = {"body-47227972a070": "bar"}


def truth_components(model: str, doc):
    fam = "dilution" if "dilution" in model else "path" if "path" in model else None
    if fam:
        return {"fix": ref_components(fam, "A"), "load": ref_components(fam, "L")}
    fix, load = [], []
    for bid in doc.optimize.exclude_bodies:
        shape = doc.get_body(bid).shape
        if bid in HANGER_FIX:
            fix.append((HANGER_FIX[bid] + ":" + bid[-4:], shape))
        elif bid in HANGER_LOAD:
            load.append((HANGER_LOAD[bid] + ":" + bid[-4:], shape))
    return {"fix": fix, "load": load}


def parse_rules(name: str) -> ak.Rules:
    base, *extra = name.split("+")
    kw = dict(S0=dict(fixed_hole="hole"), S1=dict(seat_ratio=1.67), S2=dict(seat_ratio=2.0))[base]
    for e in extra:
        if e == "L4":
            kw.update(load_plane="prism", load_depth_mm=4.0)
        elif e == "LI":
            kw.update(load_plane="prism", load_depth_mm=None)
        elif e == "NL":
            kw.update(load_hole="off")
        elif e == "W":
            kw.update(infer_wall=True)
        elif e == "KH":
            kw.update(keep_holes=True)
        else:
            raise SystemExit("unknown " + e)
    return ak.Rules(**kw)


def occupancy_of(shape, grid, dev, ang):
    soup = vx.triangles_from_shape(shape, deviation=dev, angular_deflection=ang)
    lo, hi = soup.bbox
    glo, ghi = grid.world_box()
    if np.any(hi < glo) or np.any(lo > ghi):
        return np.zeros(tuple(grid.shape), bool)
    return vx.occupancy(soup, grid, allow_empty=True)[0]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("model")
    ap.add_argument("spacing", type=float)
    ap.add_argument("rules")
    ap.add_argument("--json")
    ap.add_argument("--no-hand", action="store_true", help="手置きの除外を無いものとして、規則の域だけを数える(hanger 用)")
    args = ap.parse_args()
    doc, tmp = open_doc(args.model)
    bundle = optimize_run.build_conditions(doc)
    conds = dataclasses.replace(bundle.conditions, obstacle=None)
    space = ds.derive(conds, spacing=args.spacing)
    grid = space.grid
    h = float(grid.spacing)
    dev = max(h * vx.DEFAULT_DEVIATION_RATIO, 1e-6)
    ang = vx.DEFAULT_ANGULAR_DEFLECTION
    domain = np.asarray(space.mask) & ~np.asarray(space.keep)
    cell = h ** 3
    rules = parse_rules(args.rules)
    zones, notes = ak.auto_zones(doc, rules)
    zmask = {"fix": np.zeros_like(domain), "load": np.zeros_like(domain)}
    for z in zones:
        cls = "fix" if z.source.startswith("fixed") else "load"
        for sh in z.shapes:
            zmask[cls] |= occupancy_of(sh, grid, dev, ang)
    truth = truth_components(args.model, doc)
    out = {"model": args.model, "rules": args.rules, "spacing_mm": h, "domain_mm3": float(domain.sum() * cell),
           "zones": [z.name for z in zones], "notes": notes, "classes": {}}
    for cls in ("fix", "load"):
        comps = {}
        union = np.zeros_like(domain)
        for name, shape in truth[cls]:
            m = occupancy_of(shape, grid, dev, ang) & domain
            union |= m
            comps[name] = m
        rule_in = zmask[cls] & domain
        entry = {"truth_mm3": float(union.sum() * cell), "rule_mm3": float(rule_in.sum() * cell),
                 "R_mm3": float((union & ~rule_in).sum() * cell), "O_mm3": float((rule_in & ~union).sum() * cell),
                 "R_by_component": {k: float((m & ~rule_in).sum() * cell) for k, m in comps.items()},
                 "truth_by_component": {k: float(m.sum() * cell) for k, m in comps.items()}}
        out["classes"][cls] = entry
    # 手置きの除外(あれば)に自動の域を足したときの D の要素数の変化
    if doc.optimize.exclude_bodies:
        hand = occupancy_of(bundle.conditions.obstacle, grid, dev, ang) & domain
        both = hand | ((zmask["fix"] | zmask["load"]) & domain)
        out["hand_cells"] = int(hand.sum())
        out["hand_plus_auto_cells"] = int(both.sum())
        out["domain_after_hand"] = int(domain.sum() - hand.sum())
        out["domain_after_both"] = int(domain.sum() - both.sum())
        out["same_change_ratio"] = float((both.sum() - hand.sum()) / max(domain.sum() - hand.sum(), 1))
    print(json.dumps(out, ensure_ascii=False, indent=1))
    if args.json:
        Path(args.json).write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()

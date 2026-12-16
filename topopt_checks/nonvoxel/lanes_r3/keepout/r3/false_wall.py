"""壁の推定(+W)が外れる例: 板に穴を通し、荷重の台を板の上へ持ち上げた dilution。手置き(親の tier A)は壁を持たない。
D のうち壁の半空間が消すセルの体積と、D に対する割合を出す。"""
import dataclasses, json, shutil, sys, tempfile
from pathlib import Path
import numpy as np
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / "r3"))
from inspect_models import open_doc
from r3_rules import parse_rules
from duocad import optimize_run
from duocad.topopt import auto_keepout as ak, design_space as ds, voxelize as vx
from eval_zones import occupancy_of

src = json.loads((ROOT / "models/topopt_idle_dilution_small.json").read_text(encoding="utf-8"))
ops = src["operations"]
ops.append({"seq": ops[-1]["seq"] + 1, "verb": "move_body", "args": {"bodies": ["body-5eb5260fc868"], "mode": "translate", "dx": -40.0, "dy": 0.0, "dz": 20.0, "copy": False, "created": []}, "provenance": None})
tmpdir = Path(tempfile.mkdtemp())
(tmpdir / "m").mkdir()
(ROOT / "models/_false_wall.json").write_text(json.dumps(src), encoding="utf-8")
try:
    doc, tmp = open_doc("_false_wall.json")
    for rules in ("S2", "S2+W"):
        bundle = optimize_run.build_conditions(doc)
        conds = dataclasses.replace(bundle.conditions, obstacle=None)
        space = ds.derive(conds, spacing=2.0)
        grid = space.grid
        h = float(grid.spacing); dev = max(h * vx.DEFAULT_DEVIATION_RATIO, 1e-6); ang = vx.DEFAULT_ANGULAR_DEFLECTION
        domain = np.asarray(space.mask) & ~np.asarray(space.keep)
        zones, notes = ak.auto_zones(doc, parse_rules(rules))
        z = np.zeros_like(domain)
        for zone in zones:
            for sh in zone.shapes:
                z |= occupancy_of(sh, grid, dev, ang)
        print(rules, "zones", [(zz.name, zz.params.get("wall_side")) for zz in zones], "domain", domain.sum() * h**3, "zone_in_domain", (z & domain).sum() * h**3,
              "ratio", round(float((z & domain).sum() / domain.sum()), 3), flush=True)
finally:
    (ROOT / "models/_false_wall.json").unlink(missing_ok=True)

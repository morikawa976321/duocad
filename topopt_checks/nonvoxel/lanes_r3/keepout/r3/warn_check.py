"""警告案の確かめ: 完成形のメッシュが自動の域の中に持つ体積(auto_keepout.overlap_volumes)。

使い方: .venv/Scripts/python.exe r3/warn_check.py <model.json> <case> <rules> <形.npz> [<形.npz> ...]
"""
import json, sys
from pathlib import Path
import numpy as np
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / "r3"))
from inspect_models import open_doc
from r3_rules import parse_rules
from duocad.topopt import auto_keepout as ak

model, case, rules, *npzs = sys.argv[1:]
doc, tmp = open_doc(model)
zones, notes = ak.auto_zones(doc, parse_rules(rules))
for npz in npzs:
    d = np.load(npz)
    vols = ak.overlap_volumes(d["vertices"], d["faces"], zones)
    print(Path(npz).parent.name + "/" + Path(npz).name, rules, {k: round(v, 1) for k, v in vols.items()})
    print("   ", ak.warning_text(vols))

"""最適化の条件つき5題材の構造を出す(ボディ・役割・条件面の種別と軸・半径)。使い捨ての調査。

使い方: .venv/Scripts/python.exe r3/inspect_models.py <model.json>
"""
from __future__ import annotations

import json
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from duocad import brep_geometry as bg
from duocad import brep_topology as bt
from duocad import kernel
from duocad.session import Session


def open_doc(model: str):
    temp = Path(tempfile.mkdtemp(prefix="duocad-ko-"))
    (temp / "models").mkdir()
    (temp / "export").mkdir()
    shutil.copy2(ROOT / "models" / model, temp / "models" / model)
    session = Session(kernel.DEFAULT_DEVIATION, models_dir=temp / "models", exports_dir=temp / "export")
    session.open_document(model)
    return session.document, temp


def describe(doc):
    setup = doc.optimize
    roles = {}
    for b in setup.preserve_bodies:
        roles.setdefault(b, []).append("keep")
    for b in setup.exclude_bodies:
        roles.setdefault(b, []).append("exclude")
    for f in setup.fixtures:
        roles.setdefault(f["body"], []).append("fixed")
    for f in setup.loads:
        roles.setdefault(f["body"], []).append("load")
    out = []
    for body in doc.bodies:
        lo, hi = kernel.bounding_box(body.shape)[:2] if False else (None, None)
        box = doc.bounding_box(body.id) if hasattr(doc, "bounding_box") else None
        out.append((body, roles.get(body.id, [])))
    return out


if __name__ == "__main__":
    model = sys.argv[1]
    doc, temp = open_doc(model)
    setup = doc.optimize
    print("model", model, "bodies", len(doc.bodies))
    for body in doc.bodies:
        r = []
        if body.id in setup.preserve_bodies:
            r.append("keep")
        if body.id in setup.exclude_bodies:
            r.append("EXCL")
        if any(f["body"] == body.id for f in setup.fixtures):
            r.append("fixed")
        if any(f["body"] == body.id for f in setup.loads):
            r.append("load")
        box = None
        try:
            from duocad.optimize_run import _condition_boxes
        except Exception:
            pass
        lo, hi = None, None
        try:
            bb = kernel.bounding_box(body.shape)
            lo, hi = bb["min"], bb["max"]
        except Exception as e:
            pass
        print(body.id, body.name, r, "bbox", None if lo is None else [round(v, 2) for v in lo], None if hi is None else [round(v, 2) for v in hi],
              "faces", bt.face_count(body.shape), "vol", round(bg.volume(body.shape), 1))
    for kind in ("fixtures", "loads"):
        for item in getattr(setup, kind):
            face = bt.face_of(doc.get_body(item["body"]).shape, item["index"])
            print(kind, item["body"], item["index"], bg.classify_face(face), "area", round(item["area"], 2), "n", [round(v, 3) for v in item["normal"]],
                  "c", [round(v, 2) for v in item["center"]], "mag", item.get("magnitude"), "vec", item.get("vector"))
    shutil.rmtree(temp, ignore_errors=True)

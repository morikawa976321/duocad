import sys
sys.path.insert(0, "."); sys.path.insert(0, "r3")
from inspect_models import open_doc
from duocad.topopt import auto_keepout as ak
from duocad import kernel
import numpy as np
for model in sys.argv[1:]:
    doc, tmp = open_doc(model)
    zones, notes = ak.auto_zones(doc, ak.Rules(load_plane="prism"))
    print(model)
    for z in zones:
        bb = kernel.bounding_box(kernel.make_compound(z.shapes))
        print(" ", z.name, z.rule, {k: (np.round(v,3).tolist() if hasattr(v,'__len__') else round(v,3) if isinstance(v,float) else v) for k,v in z.params.items()}, "bbox", np.round(bb["min"],1).tolist(), np.round(bb["max"],1).tolist())
    for n in notes: print("  note:", n)

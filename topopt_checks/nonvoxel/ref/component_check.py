"""完成メッシュが何個の塊に分かれているかと、各塊の体積を出す。使い方: <python> component_check.py <case> <名前=mesh.npz> ..."""
import sys

import manifold3d as m3
import numpy as np

import score
from duocad.topopt import finalize

prob = score.load_case(sys.argv[1])
for spec in sys.argv[2:]:
    name, path = spec.split("=", 1)
    d = np.load(path)
    v, f = finalize.finalize(np.asarray(d["vertices"], float), np.asarray(d["faces"], np.int64),
                             prob.keep_shapes, prob.exclude_shapes)
    man = m3.Manifold(m3.Mesh(vert_properties=np.asarray(v, np.float32), tri_verts=np.asarray(f, np.uint32)))
    parts = sorted((p.volume() for p in man.decompose()), reverse=True)
    print(f"{name}: status {man.status().name}, parts {len(parts)}, volumes {[round(x, 4) for x in parts[:6]]}, genus {man.genus()}")
prob.cleanup()

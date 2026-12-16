"""形.npz が各域(ref/keepout.py の ZONES: A=壁・穴・座面、L=荷重面の前)に持つ体積 [mm3]。"""
import sys
from pathlib import Path
import numpy as np
import manifold3d as m3
REF = Path("<lab>/ref")
sys.path.insert(0, str(REF))
import keepout

def vol(man):
    return man.volume()

def inside(case, verts, faces, group):
    man = m3.Manifold(m3.Mesh(vert_properties=np.asarray(verts, np.float32), tri_verts=np.asarray(faces, np.uint32)))
    z = keepout.ZONES["dilution" if case.startswith("dilution") else "path"][group]
    tot = 0.0
    parts = []
    for item in z:
        if item[0] == "box":
            _, x0, x1, y0, y1, z0, z1 = item
            t = m3.Manifold.cube((x1-x0, y1-y0, z1-z0)).translate((x0, y0, z0))
        else:
            _, cx, cy, r, z0, z1 = item
            t = m3.Manifold.cylinder(z1-z0, r, r, 128).translate((cx, cy, z0))
        parts.append(t)
    u = m3.Manifold.batch_boolean(parts, m3.OpType.Add)
    return (man ^ u).volume()

if __name__ == "__main__":
    for npz in sys.argv[1:]:
        p = Path(npz)
        case = p.stem.split("_")[-1]
        d = np.load(p)
        print(p.parent.name + "/" + p.name, "A-zone", round(inside(case, d["vertices"], d["faces"], "A"), 1), "L-zone", round(inside(case, d["vertices"], d["faces"], "L"), 1))

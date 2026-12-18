"""形の x 断面(y-z)の面積と外接箱を並べる。 <python> sections.py <npz> [x0 x1 dx]"""
import sys, numpy as np, manifold3d as m3
d = np.load(sys.argv[1]); v, f = d["vertices"], d["faces"]
x0, x1, dx = (float(a) for a in sys.argv[2:5]) if len(sys.argv) > 4 else (-2, 72, 4)
# x を z に回して z 断面で切る: (x,y,z) -> (y,z,x)
vv = np.stack([v[:, 1], v[:, 2], v[:, 0]], 1)
man = m3.Manifold(m3.Mesh(vert_properties=vv.astype(np.float32), tri_verts=f.astype(np.uint32)))
x = x0
while x <= x1:
    cs = man.slice(x)
    if cs.is_empty():
        print(f"x={x:5.1f}: -"); x += dx; continue
    b = cs.bounds()
    print(f"x={x:5.1f}: area={cs.area():7.1f}  y[{b[0]:.1f},{b[2]:.1f}] z[{b[1]:.1f},{b[3]:.1f}] parts={len(cs.decompose())}")
    x += dx

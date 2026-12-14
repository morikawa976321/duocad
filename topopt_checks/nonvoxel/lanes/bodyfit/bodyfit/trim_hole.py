"""提出形から固定穴(固定面の円筒)の内側を引く。問い2(高応力が穴への食い込みから来るか)の確かめ用。
.venv/Scripts/python.exe -m bodyfit.trim_hole <case> <in.npz> <out.npz>"""
import argparse
import numpy as np
import manifold3d as m3d
from bodyfit import verify


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("case")
    ap.add_argument("src")
    ap.add_argument("out")
    a = ap.parse_args()
    d = np.load(a.src)
    v, f = np.asarray(d["vertices"], float), np.asarray(d["faces"], np.int64)
    c = verify.Case(a.case, v, f)
    body = m3d.Manifold(m3d.Mesh(vert_properties=v.astype(np.float32), tri_verts=f.astype(np.uint32)))
    cut = body
    for k in c.cond.fixed_faces:
        t = c.face_tris[k].reshape(-1, 3)
        lo, hi = t.min(0), t.max(0)
        ctr = (lo + hi) / 2
        rad = np.hypot(t[:, 0] - ctr[0], t[:, 1] - ctr[1])
        r = float(rad.max())
        if rad.min() < 0.98 * r:
            print("face", k, "is not a z-axis cylinder; skipped")
            continue
        cyl = m3d.Manifold.cylinder(hi[2] - lo[2] + 2.0, r, r, 256).translate((ctr[0], ctr[1], lo[2] - 1.0))
        cut = cut - cyl
        print("face", k, "centre", ctr[:2].round(3), "r", round(r, 3), "z", lo[2], hi[2])
    mesh = cut.to_mesh()
    vo, fo = np.asarray(mesh.vert_properties[:, :3], float), np.asarray(mesh.tri_verts, np.int64)
    print("volume", round(body.volume(), 1), "->", round(cut.volume(), 1))
    np.savez(a.out, vertices=vo, faces=fo)


if __name__ == "__main__":
    main()

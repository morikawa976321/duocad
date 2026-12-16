"""完成形(npz)の連結成分数と穴の数(オイラー標数 χ = V−E+F から (2·成分数 − χ)/2)を、体積と並べる。  python r3/topology.py [接頭辞]"""
import glob, json, os, sys
import numpy as np
import scipy.sparse as sp
import scipy.sparse.csgraph as cg
OUT = os.path.join(os.path.dirname(__file__), "out")
pre = sys.argv[1] if len(sys.argv) > 1 else "quant"
for f in sorted(glob.glob(os.path.join(OUT, f"{pre}_*_S?.npz"))):
    d = np.load(f)
    key = np.round(d["vertices"] / 1e-4).astype(np.int64)
    _, inv = np.unique(key, axis=0, return_inverse=True)
    f2 = inv[d["faces"]]
    e = np.sort(np.concatenate([f2[:, [0, 1]], f2[:, [1, 2]], f2[:, [2, 0]]]), axis=1)
    E, V, F = len(np.unique(e, axis=0)), len(np.unique(inv)), len(f2)
    nc, _ = cg.connected_components(sp.coo_matrix((np.ones(len(e)), (e[:, 0], e[:, 1])), shape=(V, V)), directed=False)
    tag = os.path.basename(f)[:-4]
    s2 = json.load(open(os.path.join(OUT, f"{tag}_s2.json"), encoding="utf-8"))
    chi = V - E + F
    print(f"{tag:26s} 成分={nc} χ={chi} 穴={(2 * nc - chi) // 2} 体積={s2['volume_mm3']:.0f}")

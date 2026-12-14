"""同じ配置で smooth-min の幅だけ変えて、安全率と体積を比べる。"""
import sys, numpy as np
sys.path.insert(0, "mmc")
import common
from cases import make_domain
from geom import Layout, attribute_faces
name, path = sys.argv[1], sys.argv[2]
dom = make_domain(name)
lay = Layout.load(path)
for spec in sys.argv[3:]:
    k, kk = (float(x) for x in spec.split(",")) if "," in spec else (float(spec), None)
    lay.blend = k; dom.blend_keep = kk
    phi, mat = dom.material(lay)
    res = common.strength(dom.case, mat)
    per, hot = attribute_faces(dom, lay, res)
    print("blend", spec, "sf", round(res["sf"], 3), "vol", round(common.volume_mm3(mat, dom.case)), "hot", hot[:2], flush=True)
dom.case.prob.cleanup()

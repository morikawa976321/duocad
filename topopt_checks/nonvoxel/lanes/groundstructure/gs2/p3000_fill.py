"""path3000: 置けない所を守って全部埋めた形と、壁際を空けた形の安全率(0.667 mm)。可能性の上限を見る。"""
import sys, time
import numpy as np
sys.path.insert(0, "gs2")
import core
for lf in (False, True):
    c = core.load_case("path3000", 3, load_front=lf)
    X, Y, Z = c.centers()
    for gap in (0.0, 2.0, 4.0):
        t = time.time()
        mat = c.domain & ~(((X > 60 - gap) | (X < gap)) & ~c.keep)
        r = core.strength(c, mat)
        print(f"load_front_forbidden={lf} gap={gap} vol={mat.sum()*c.fine.spacing**3:.0f} sf={r.get('sf')} top={r.get('top')} peak={r.get('peak')} t={time.time()-t:.0f}s", flush=True)
    c.cleanup()

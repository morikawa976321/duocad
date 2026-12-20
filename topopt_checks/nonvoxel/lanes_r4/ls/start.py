"""出発形の凸包が、最小幅の開きの後に保持をつながない題材がある(k4: ドライバーの通り道と掛ける物の空間が凸包を断つ。1/1 格子)。
つながるまで 5 mm ずつ太らせる。凸包でつながる題材では元と同じ形を返す。attach(run2c か run2e) で lsopt.hull_mask を差し替える。"""
import numpy as np
from scipy import ndimage

import lsopt

_hull = lsopt.hull_mask


def attach(mod, step_mm=5.0, rounds=8):
    def hull_mask(case):
        h = _hull(case)
        dist = ndimage.distance_transform_edt(~h) * case.fine.spacing
        for k in range(rounds + 1):
            m = (dist <= k * step_mm) & case.domain if k else h
            sdf = (ndimage.distance_transform_edt(~m) - 0.5) - (ndimage.distance_transform_edt(m) - 0.5)
            if mod.project(case, np.clip(sdf / 2.0, -1.0, 1.0), 0.25)[1]:
                if k:
                    print(f"出発形: 凸包では保持がつながらない → {k * step_mm:.0f} mm 太らせた", flush=True)
                return m
        return case.domain | case.keep
    lsopt.hull_mask = hull_mask

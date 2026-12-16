"""形(メッシュ npz)の 0.667 mm 格子の応力場で、高応力の所がどこにあるかを出す(安全率が上がらない原因の診断)。

    python diag.py <case> <メッシュ.npz> <ラベル>
"""
import sys
from pathlib import Path
import numpy as np
from scipy import ndimage

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import core  # noqa: E402
import judge  # noqa: E402

case, npz, label = sys.argv[1:4]
z = np.load(npz)
v, f = judge.finalized(case, np.asarray(z["vertices"], float), np.asarray(z["faces"], np.int64))
c = judge.case_at(case, 3, light=True)
mat = judge.occupy(case, 3, v, f)
r = core.strength(c, mat, want_field=True)
d = r["drive"]
fine = c.grid.spacing / 3
print(f"{label}: sf={r['sf']:.3f} top={r['top']:.1f} peak={r['peak']:.1f} allowable={c.allowable:.1f} 材料 {int(mat.sum()) * fine ** 3:.0f} mm3", flush=True)
vals = d[np.isfinite(d)]
for q in (50, 90, 99, 99.9):
    print(f"  駆動応力の {q}% 点 = {np.percentile(vals, q):.1f} MPa")
idx = np.argwhere(np.isfinite(d) & (d >= 0.85 * np.nanmax(d)))
org = np.asarray(c.grid.origin, float)
pos = org + (idx + 0.5) * fine
print(f"  最大の 85% 以上のセル {len(idx)} 個、中心 {np.round(pos.mean(0), 1)} mm、範囲 x {pos[:,0].min():.1f}..{pos[:,0].max():.1f} y {pos[:,1].min():.1f}..{pos[:,1].max():.1f} z {pos[:,2].min():.1f}..{pos[:,2].max():.1f}")
lab, n = ndimage.label(np.isfinite(d) & (d >= 0.85 * np.nanmax(d)), structure=np.ones((3, 3, 3)))
print(f"  高応力の塊 {n} 個")
for k in range(1, min(n, 6) + 1):
    ii = np.argwhere(lab == k); pp = org + (ii + 0.5) * fine
    print(f"   塊{k}: {len(ii)} セル、中心 {np.round(pp.mean(0), 1)}、最大 {np.nanmax(d[lab == k]):.1f} MPa、穴の軸(12,12)からの距離 {np.hypot(pp[:,0].mean() - 12, pp[:,1].mean() - 12):.1f} mm")
# 部材の厚み: 距離変換の最大(内接球の半径)の分布
th = ndimage.distance_transform_edt(mat) * fine
print(f"  内接球の半径: 材料全体の 10% 点 {np.percentile(th[mat], 10):.2f} 中央 {np.median(th[mat]):.2f} mm。高応力セルの周りの平均 {np.mean([th[tuple(i)] for i in idx]):.2f} mm")

"""形を3方向(上=x-y、前=x-z、横=y-z)から描いて1枚の PNG にする。 <python> render.py <npz> <out.png> [scale px/mm]"""
import sys, numpy as np
from PIL import Image, ImageDraw
d = np.load(sys.argv[1]); v, f = d["vertices"], d["faces"]
S = float(sys.argv[3]) if len(sys.argv) > 3 else 6.0
light = np.array([0.4, -0.5, 0.75]); light /= np.linalg.norm(light)
tri = v[f]; n = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0]); n /= np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-12)
shade = np.clip(n @ light, 0, 1) * 0.7 + 0.3
lo, hi = v.min(0) - 3, v.max(0) + 3
def view(ax_u, ax_v, ax_d, sign):
    W, H = int((hi[ax_u] - lo[ax_u]) * S) + 1, int((hi[ax_v] - lo[ax_v]) * S) + 1
    im = Image.new("RGB", (W, H), (255, 255, 255)); dr = ImageDraw.Draw(im)
    depth = tri[:, :, ax_d].mean(1) * sign
    for k in np.argsort(depth):  # 遠い面から描く
        if n[k, ax_d] * sign < -0.0 and False:
            continue
        p = [((tri[k, i, ax_u] - lo[ax_u]) * S, H - (tri[k, i, ax_v] - lo[ax_v]) * S) for i in range(3)]
        c = int(255 * shade[k]); dr.polygon(p, fill=(c, int(c * 0.9), int(c * 0.8)))
    return im
top = view(0, 1, 2, 1); front = view(0, 2, 1, -1); side = view(1, 2, 0, 1)
Wt = top.width + side.width + 20; Ht = max(top.height, front.height) + front.height + 20
out = Image.new("RGB", (max(top.width, front.width) + side.width + 20, top.height + front.height + 20), (255, 255, 255))
out.paste(top, (0, 0)); out.paste(front, (0, top.height + 10)); out.paste(side, (max(top.width, front.width) + 10, 0))
out.save(sys.argv[2])
print(out.size, "lo", lo.round(1), "hi", hi.round(1))

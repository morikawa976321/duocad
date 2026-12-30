"""採点した完成形(保持を足し、除外を引いた後)を並べて描く。赤い点は定義どおりの測りで最小幅より細い所。
    python figure.py <出力.png> <行の題材,...> <列の見出し=ひな形,...>   ひな形は {k} が題材に替わる npz のパス"""
import json, math, sys
from pathlib import Path
import numpy as np
from PIL import Image, ImageDraw, ImageFont
LAB = Path(__import__("os").environ["DUOCAD_LAB"]); FIN = LAB / "lanes/final"; sys.path.insert(0, str(FIN)); import cases4  # noqa
sys.path.insert(0, str(LAB / "ref")); import score  # noqa
from duocad.topopt import finalize  # noqa
for k, v in cases4.NEW.items(): score.CASES[k] = (v["model"], v["kw"])
P, SS = 380, 2; font = ImageFont.truetype("C:/Windows/Fonts/meiryo.ttc", 17); small = ImageFont.truetype("C:/Windows/Fonts/meiryo.ttc", 14)
az, el = math.radians(-50), math.radians(-18); ca, sa, cb, sb = math.cos(az), math.sin(az), math.cos(el), math.sin(el)
R = np.array([[-sa, ca, 0], [-ca * sb, -sa * sb, cb], [ca * cb, sa * cb, sb]]); L = np.array([0.35, 0.45, 0.82]); L /= np.linalg.norm(L)
def panel(v, f, cen, span, dots):
    n = P * SS; sc = n * 0.86 / span; q = (v - cen) @ R.T; z = np.full((n, n), -1e9); img = np.full((n, n, 3), 255.0)
    t = q[f]; nr = np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0]); nr /= np.maximum(np.linalg.norm(nr, axis=1), 1e-12)[:, None]; x = t[:, :, 0] * sc + n / 2; y = n / 2 - t[:, :, 1] * sc
    for i in np.flatnonzero(nr[:, 2] > 0):
        x0, x1 = max(int(x[i].min()), 0), min(int(x[i].max()) + 1, n - 1); y0, y1 = max(int(y[i].min()), 0), min(int(y[i].max()) + 1, n - 1)
        if x1 < x0 or y1 < y0: continue
        X, Y = np.meshgrid(np.arange(x0, x1 + 1) + 0.5, np.arange(y0, y1 + 1) + 0.5); d = (y[i, 1] - y[i, 2]) * (x[i, 0] - x[i, 2]) + (x[i, 2] - x[i, 1]) * (y[i, 0] - y[i, 2])
        if abs(d) < 1e-9: continue
        a = ((y[i, 1] - y[i, 2]) * (X - x[i, 2]) + (x[i, 2] - x[i, 1]) * (Y - y[i, 2])) / d; b = ((y[i, 2] - y[i, 0]) * (X - x[i, 2]) + (x[i, 0] - x[i, 2]) * (Y - y[i, 2])) / d; c = 1 - a - b
        zz = a * t[i, 0, 2] + b * t[i, 1, 2] + c * t[i, 2, 2]; m = (a >= -1e-6) & (b >= -1e-6) & (c >= -1e-6) & (zz > z[y0:y1 + 1, x0:x1 + 1])
        z[y0:y1 + 1, x0:x1 + 1][m] = zz[m]; img[y0:y1 + 1, x0:x1 + 1][m] = np.array([150, 176, 205]) * (0.45 + 0.6 * max(0.0, float(nr[i] @ L)))
    im = Image.fromarray(np.clip(img, 0, 255).astype(np.uint8)); dr = ImageDraw.Draw(im)
    for c in dots: u = R @ (np.asarray(c) - cen); a, b = u[0] * sc + n / 2, n / 2 - u[1] * sc; dr.ellipse([a - 5, b - 5, a + 5, b + 5], fill=(215, 35, 35))
    return im.resize((P, P), Image.LANCZOS)
out, rows, cols = Path(sys.argv[1]), sys.argv[2].split(","), [c.split("=", 1) for c in sys.argv[3].split(",")]
W = Image.new("RGB", (P * len(cols) + 20, (P + 48) * len(rows) + 40), "white"); D = ImageDraw.Draw(W)
for j, (h, _) in enumerate(cols): D.text((j * P + 14, 8), h, font=font, fill=(20, 20, 20))
for i, k in enumerate(rows):
    prob = score.load_case(k); got = {}
    for j, (_, tpl) in enumerate(cols):
        n = Path(tpl.format(k=k))
        if n.exists(): q = np.load(n); v, f = finalize.finalize(np.asarray(q["vertices"], float), np.asarray(q["faces"], np.int64), prob.keep_shapes, prob.exclude_shapes); got[j] = (np.asarray(v, float), np.asarray(f, np.int64), n)
    al = np.concatenate([g[0] for g in got.values()]); cen = (al.min(0) + al.max(0)) / 2; span = float(np.ptp((al - cen) @ R.T, axis=0)[:2].max())
    for j, (v, f, n) in got.items():
        b = str(n.with_suffix("")); xb = json.loads(Path(b + ".xb_s0.json").read_text(encoding="utf-8")) if Path(b + ".xb_s0.json").exists() else {}; g = json.loads(Path(b + ".judge.json").read_text(encoding="utf-8")) if Path(b + ".judge.json").exists() else {}
        W.paste(panel(v, f, cen, span, [y["c"] for y in xb.get("balls", [])]), (j * P + 10, 36 + i * (P + 48)))
        D.text((j * P + 14, 36 + i * (P + 48) + P), f"{k}  {g.get('volume') or 0:,.0f} mm³", font=small, fill=(30, 30, 30))
    prob.cleanup()
W.save(out); print(out, W.size)

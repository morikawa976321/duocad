"""Pure NumPy + Pillow 4-view shaded mesh renderer for visual inspection of 3D optimized meshes."""
from __future__ import annotations

import math
from pathlib import Path
import numpy as np
from PIL import Image, ImageDraw


def render_4views(
    verts: np.ndarray,
    faces: np.ndarray,
    out_path: Path,
    title: str = "",
    panel_size: int = 420,
) -> Path:
    """Render 2x2 grid (Isometric, Front X-Z, Side Y-Z, Top X-Y) with directional lighting via painter's sort."""
    v = np.asarray(verts, dtype=np.float64)
    f = np.asarray(faces, dtype=np.int64)
    center = 0.5 * (v.min(axis=0) + v.max(axis=0))
    vc = v - center
    span = float(np.max(v.max(axis=0) - v.min(axis=0)))
    scale = (panel_size * 0.78) / max(span, 1e-6)

    # View rotation matrices (rows: right, up, depth_toward_camera)
    ca, sa = math.cos(math.radians(35.0)), math.sin(math.radians(35.0))
    cb, sb = math.cos(math.radians(25.0)), math.sin(math.radians(25.0))
    # Isometric: azimuth 35 deg around Z, elevation 25 deg
    rx_iso = np.array([-sa, ca, 0.0])
    ry_iso = np.array([-ca * sb, -sa * sb, cb])
    rz_iso = np.array([ca * cb, sa * cb, sb])
    r_iso = np.stack([rx_iso, ry_iso, rz_iso], axis=0)

    r_xz = np.array([[1.0, 0.0, 0.0], [0.0, 0.0, 1.0], [0.0, -1.0, 0.0]])  # Front (X right, Z up)
    r_yz = np.array([[0.0, 1.0, 0.0], [0.0, 0.0, 1.0], [1.0, 0.0, 0.0]])   # Side (Y right, Z up)
    r_xy = np.array([[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]])   # Top (X right, Y up)

    views = [
        ("Isometric", r_iso),
        ("Front (X-Z)", r_xz),
        ("Side (Y-Z)", r_yz),
        ("Top (X-Y)", r_xy),
    ]

    canvas = Image.new("RGB", (panel_size * 2, panel_size * 2 + 34), (247, 249, 252))
    draw_main = ImageDraw.Draw(canvas)
    if title:
        draw_main.text((14, 8), title, fill=(25, 32, 45))

    light_dir = np.array([0.42, 0.35, 0.84], dtype=np.float64)
    light_dir /= np.linalg.norm(light_dir)

    # Subsample faces only if huge (>180k) to keep rendering fast (<1s)
    for idx, (label, rot) in enumerate(views):
        panel = Image.new("RGB", (panel_size, panel_size), (255, 255, 255))
        pdraw = ImageDraw.Draw(panel)

        vp = (vc @ rot.T) * scale
        tri = vp[f]  # (M, 3, 3)
        nrm = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
        n_len = np.linalg.norm(nrm, axis=1)
        valid = (n_len > 1e-9) & (nrm[:, 2] >= -0.05 * n_len)  # Back-face culling for closed solid!
        tri_v = tri[valid]
        nrm_v = nrm[valid] / n_len[valid, None]

        depths = tri_v[:, :, 2].mean(axis=1)
        order = np.argsort(depths)  # Back to front
        tri_v = tri_v[order]
        nrm_v = nrm_v[order]

        diffuse = np.clip(nrm_v @ light_dir, 0.0, 1.0)
        ambient = 0.28
        spec = np.clip(nrm_v[:, 2], 0.0, 1.0) ** 12 * 0.18
        shade = np.clip(ambient + 0.62 * diffuse + spec, 0.0, 1.0)

        cx0 = panel_size * 0.5
        cy0 = panel_size * 0.5
        sx = tri_v[:, :, 0] + cx0
        sy = -tri_v[:, :, 1] + cy0

        base_rgb = np.array([72.0, 126.0, 196.0])
        colors = np.clip(base_rgb[None, :] * shade[:, None] + 28.0 * spec[:, None] * 255.0 * 0.15, 0, 255).astype(np.uint8)

        for t_idx in range(len(tri_v)):
            pts = [
                (float(sx[t_idx, 0]), float(sy[t_idx, 0])),
                (float(sx[t_idx, 1]), float(sy[t_idx, 1])),
                (float(sx[t_idx, 2]), float(sy[t_idx, 2])),
            ]
            c = (int(colors[t_idx, 0]), int(colors[t_idx, 1]), int(colors[t_idx, 2]))
            pdraw.polygon(pts, fill=c)

        pdraw.rectangle([0, 0, panel_size - 1, panel_size - 1], outline=(215, 220, 228), width=1)
        pdraw.text((10, 8), label, fill=(60, 70, 85))

        gx = (idx % 2) * panel_size
        gy = (idx // 2) * panel_size + 34
        canvas.paste(panel, (gx, gy))

    out_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out_path)
    return out_path

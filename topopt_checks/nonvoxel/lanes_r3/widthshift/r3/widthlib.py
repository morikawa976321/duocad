"""完成メッシュの「要求より細い」中軸点を取り出し、塊にまとめ、独立な測り方で測り直す道具。

final_width.measure_samples と同じ中軸点の規則で、位置・太さ・最寄り表面点を全部返す(measure は最小値と件数しか返さない)。
独立な測り方は、塊のまわりの窓を細かい格子(要求/20)で占有化して行う:
  ball   最大内接球が点を覆う局所の厚さ(2 × max{D(q) | |q-c| <= D(q)})
  chord  点を通る弦の長さの最小(方向 200 組)
  sect   点を通る平面の断面(窓の半径 R、塊の主軸ごと)の連結成分の最小の幅(回転する帯の幅)
"""
from __future__ import annotations

import math
from pathlib import Path

import numpy as np
from scipy import ndimage, sparse
from scipy.sparse import csgraph
from scipy.spatial import cKDTree

from duocad.topopt import final_width, voxelize


# ---------------------------------------------------------------- 中軸点(final_width と同じ規則)
def sample_inside(vertices, faces, spacing, max_samples=final_width.MAX_SAMPLES):
    vertices = np.asarray(vertices, float)
    faces = np.asarray(faces)
    grid = final_width._sampling_grid(vertices, float(spacing), max_samples)
    soup = voxelize.TriangleSoup(positions=vertices, triangles=faces, face_index=np.zeros(len(faces), dtype=np.int64))
    inside = voxelize.occupancy(soup, grid, allow_empty=True)[0]
    return inside, grid


def medial_points(inside, grid, exempt=None):
    """final_width.measure_samples の中軸点を、太さに関わらず全部返す。

    戻り値: dict(width, center, cos, nu, nv, h)。width は measure と同じ (nu+nv-1)*h。
    """
    h = float(grid.spacing)
    feature = ndimage.distance_transform_edt(inside, return_distances=False, return_indices=True)
    cos_limit = math.cos(math.radians(final_width.MEDIAL_MIN_ANGLE_DEG))
    W, C, K, NU, NV = [], [], [], [], []
    for axis in range(3):
        lead = [slice(None)] * 3
        tail = [slice(None)] * 3
        lead[axis], tail[axis] = slice(None, -1), slice(1, None)
        lead, tail = tuple(lead), tuple(tail)
        both = inside[lead] & inside[tail]
        if not both.any():
            continue
        p = np.argwhere(both)
        q = p.copy()
        q[:, axis] += 1
        fp = feature[:, p[:, 0], p[:, 1], p[:, 2]].T.astype(float)
        fq = feature[:, q[:, 0], q[:, 1], q[:, 2]].T.astype(float)
        mid = (p + q) / 2.0
        u, v = fp - mid, fq - mid
        nu, nv = np.linalg.norm(u, axis=1), np.linalg.norm(v, axis=1)
        cos = np.einsum('ij,ij->i', u, v) / np.maximum(nu * nv, 1e-12)
        medial = (cos < cos_limit) & (nu + nv - 1.0 > final_width.NOISE_FLOOR_SAMPLES)
        W.append((nu[medial] + nv[medial] - 1.0) * h)
        C.append(np.asarray(grid.origin) + (mid[medial] + 0.5) * h)
        K.append(cos[medial])
        NU.append(nu[medial] * h)
        NV.append(nv[medial] * h)
    cat = lambda a, d: np.concatenate(a) if a else np.zeros(d)  # noqa: E731
    return dict(width=cat(W, 0), center=cat(C, (0, 3)), cos=cat(K, 0), nu=cat(NU, 0), nv=cat(NV, 0), h=h)


def cluster(points, link):
    """点を、距離 link 以内でつながるものどうしにまとめる。ラベル (N,) を返す。"""
    n = len(points)
    if n == 0:
        return np.zeros(0, int)
    tree = cKDTree(points)
    pairs = tree.query_pairs(link, output_type="ndarray")
    g = sparse.coo_matrix((np.ones(len(pairs)), (pairs[:, 0], pairs[:, 1])), shape=(n, n))
    return csgraph.connected_components(g, directed=False)[1]


def pca_axes(points):
    """点群の主軸(列が単位ベクトル、広がりの大きい順)と各軸の広がり(最大-最小)。"""
    if len(points) < 2:
        return np.eye(3), np.zeros(3)
    c = points - points.mean(axis=0)
    w, V = np.linalg.eigh(c.T @ c / max(len(points) - 1, 1))
    order = np.argsort(w)[::-1]
    V = V[:, order]
    ext = (c @ V).max(axis=0) - (c @ V).min(axis=0)
    return V, ext


# ---------------------------------------------------------------- 細かい窓
def fib_dirs(n):
    i = np.arange(n) + 0.5
    phi = np.arccos(1 - 2 * i / n)
    th = np.pi * (1 + 5 ** 0.5) * i
    return np.stack([np.cos(th) * np.sin(phi), np.sin(th) * np.sin(phi), np.cos(phi)], axis=1)


class Window:
    """点 c のまわりの細かい占有マスクと距離変換。h は格子間隔(mm)。

    メッシュ(vertices, faces)か、探索のセルマスク `cells=(mask, origin, spacing)` のどちらかから作る。
    """

    def __init__(self, vertices, faces, lo, hi, h, need_D=True, cells=None):
        lo = np.asarray(lo, float)
        hi = np.asarray(hi, float)
        shape = tuple(int(math.ceil((b - a) / h)) + 4 for a, b in zip(lo, hi))
        self.grid = voxelize.Grid(tuple(lo - 2 * h), h, shape)
        self.h = h
        if cells is not None:
            mask, o, sp = cells
            ax = [o[a] + (np.arange(shape[a]) + 0.5) * h + self.grid.origin[a] - o[a] for a in range(3)]
            idx = [np.floor((ax[a] - o[a]) / sp).astype(int) for a in range(3)]
            ok = [(idx[a] >= 0) & (idx[a] < mask.shape[a]) for a in range(3)]
            ii = [np.clip(idx[a], 0, mask.shape[a] - 1) for a in range(3)]
            sub = mask[np.ix_(ii[0], ii[1], ii[2])]
            self.inside = sub & ok[0][:, None, None] & ok[1][None, :, None] & ok[2][None, None, :]
        else:
            vertices = np.asarray(vertices, float)
            faces = np.asarray(faces)
            self.inside = self._occ(vertices, faces)
        self.D = ndimage.distance_transform_edt(self.inside) * h if need_D else None  # 内側の点の最寄り背景までの距離。背景は 0
        self.origin = np.asarray(self.grid.origin)
        # 射線の当たりと法線用に、占有を1標本のガウスでぼかした場(0.5 が表面)
        self.F = ndimage.gaussian_filter(self.inside.astype(np.float32), 1.0)
        self.G = np.stack(np.gradient(self.F, h), axis=0)

    def _occ(self, vertices, faces):
        soup = voxelize.TriangleSoup(positions=vertices, triangles=faces, face_index=np.zeros(len(faces), dtype=np.int64))
        return voxelize.occupancy(soup, self.grid, allow_empty=True)[0]

    def to_idx(self, pts):
        return (np.asarray(pts) - self.origin) / self.h - 0.5

    def sample(self, pts, order=0):
        idx = self.to_idx(pts).reshape(-1, 3).T
        return ndimage.map_coordinates(self.inside.astype(np.uint8), idx, order=0, mode="constant", cval=0).astype(bool)

    def dist_at(self, pts):
        idx = self.to_idx(pts).reshape(-1, 3).T
        return ndimage.map_coordinates(self.D, idx, order=1, mode="constant", cval=0.0)


def ball_thickness(win: Window, c, radius):
    """c を覆う内接球のうち最大のものの直径。窓の中の格子点 q を候補に、|q-c| <= D(q) となる q の最大 D の 2 倍。"""
    h = win.h
    lo = np.floor(win.to_idx(c - radius)).astype(int)
    hi = np.ceil(win.to_idx(c + radius)).astype(int) + 1
    lo = np.maximum(lo, 0)
    hi = np.minimum(hi, win.inside.shape)
    sub = win.D[lo[0]:hi[0], lo[1]:hi[1], lo[2]:hi[2]]
    ii = np.argwhere(sub > 0) + lo
    if len(ii) == 0:
        return 0.0
    q = win.origin + (ii + 0.5) * h
    d = np.linalg.norm(q - c, axis=1)
    r = win.D[ii[:, 0], ii[:, 1], ii[:, 2]]
    ok = d <= r + 0.5 * h
    return float(2 * r[ok].max()) if ok.any() else 0.0


def chord_min(win: Window, c, dirs, tmax):
    """c を通る直線が材料の中にある長さ(両側の和)の方向についての最小と、その方向。"""
    h = win.h
    steps = np.arange(0.5 * h, tmax, 0.5 * h)
    pts = c[None, None, :] + dirs[:, None, :] * steps[None, :, None]            # (nd, ns, 3)
    ins = win.sample(pts.reshape(-1, 3)).reshape(len(dirs), len(steps))
    out = ~ins
    first = np.where(out.any(axis=1), out.argmax(axis=1), len(steps))            # 最初に外へ出る段
    length = np.where(first < len(steps), steps[np.minimum(first, len(steps) - 1)], tmax)
    # dirs は ±が対になるよう並べる(前半と後半が反対向き)
    nd = len(dirs) // 2
    tot = length[:nd] + length[nd:]
    k = int(np.argmin(tot))
    return float(tot[k]), dirs[k]


def section(win: Window, c, n, R):
    """c を通り法線 n の平面で、半径 R の円盤に区切った断面。c を含む連結成分の面積・最小幅(帯の幅)・画素を返す。"""
    h = win.h
    n = np.asarray(n, float)
    n = n / np.linalg.norm(n)
    a0 = np.array([1.0, 0, 0]) if abs(n[0]) < 0.8 else np.array([0, 1.0, 0])
    u = np.cross(n, a0)
    u /= np.linalg.norm(u)
    v = np.cross(n, u)
    g = np.arange(-R, R + 0.5 * h, h)
    A, B = np.meshgrid(g, g, indexing="ij")
    disc = A ** 2 + B ** 2 <= R ** 2
    pts = c[None, None, :] + A[..., None] * u + B[..., None] * v
    ins = win.sample(pts.reshape(-1, 3)).reshape(A.shape) & disc
    lab, nl = ndimage.label(ins, structure=np.ones((3, 3)))
    if nl == 0:
        return None
    mid = len(g) // 2
    L = lab[mid, mid]
    if L == 0:                      # c が外にあるときは最寄りの内側画素
        d = ndimage.distance_transform_edt(lab == 0, return_distances=True, return_indices=True)
        idx = d[1][:, mid, mid]
        L = lab[idx[0], idx[1]]
    comp = lab == L
    ia, ib = np.nonzero(comp)
    a, b = A[ia, ib], B[ia, ib]
    th = np.deg2rad(np.arange(0, 180, 3.0))
    proj = a[:, None] * np.cos(th) + b[:, None] * np.sin(th)
    wid = proj.max(axis=0) - proj.min(axis=0) + h
    k = int(np.argmin(wid))
    return dict(area=float(comp.sum() * h * h), feret=float(wid[k]), feret_angle=float(np.rad2deg(th[k])),
                feret_max=float(wid.max()), comp=comp, u=u, v=v, g=g)


# ---------------------------------------------------------------- 画像
def render_cluster(png, win: Window, c, S, V, secs, title, R, req):
    """塊の代表点 c を通る軸平行の3断面と、主軸ごとの断面を1枚にする。"""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, axes = plt.subplots(2, 3, figsize=(10.5, 7))
    h = win.h
    g = np.arange(-R, R + 0.5 * h, h)
    A, B = np.meshgrid(g, g, indexing="ij")
    names = "xyz"
    for k in range(3):
        ax = axes[0, k]
        others = [i for i in range(3) if i != k]
        pts = np.zeros(A.shape + (3,)) + c
        pts[..., others[0]] += A
        pts[..., others[1]] += B
        ins = win.sample(pts.reshape(-1, 3)).reshape(A.shape)
        ax.imshow(ins.T, origin="lower", extent=(-R, R, -R, R), cmap="Greys", vmin=-0.3, vmax=1.3)
        near = np.abs(S[:, k] - c[k]) < 0.5
        if near.any():
            ax.plot(S[near, others[0]] - c[others[0]], S[near, others[1]] - c[others[1]], "r.", ms=3)
        ax.plot(0, 0, "b+", ms=10)
        ax.set_title(f"plane {names[k]} = {c[k]:.1f}   axes {names[others[0]]},{names[others[1]]}", fontsize=8)
        ax.set_aspect("equal")
    for a in range(3):
        ax = axes[1, a]
        s = secs[a]
        if s is None:
            ax.axis("off")
            continue
        ax.imshow(s["comp"].T, origin="lower", extent=(-R, R, -R, R), cmap="Blues", vmin=0, vmax=1.6)
        ax.plot(0, 0, "r+", ms=10)
        ax.set_title(f"section normal=PCA axis{a + 1}  area={s['area']:.0f}  minFeret={s['feret']:.2f} (req {req})", fontsize=8)
        ax.set_aspect("equal")
    fig.suptitle(title, fontsize=9)
    fig.tight_layout()
    fig.savefig(png, dpi=60)
    plt.close(fig)


def ray_hits(win: Window, c, dirs, tmax):
    """c から各方向へ撃ち、材料を出る距離 t と、出た点の外向き単位法線(ぼかした場の勾配)を返す。出なければ t=inf。"""
    h = win.h
    steps = np.arange(0.0, tmax + 0.25 * h, 0.5 * h)
    pts = c[None, None, :] + dirs[:, None, :] * steps[None, :, None]
    idx = win.to_idx(pts.reshape(-1, 3)).T
    Fv = ndimage.map_coordinates(win.F, idx, order=1, mode="constant", cval=0.0).reshape(len(dirs), len(steps))
    out = Fv < 0.5
    out[:, 0] = False
    has = out.any(axis=1)
    j = np.where(has, out.argmax(axis=1), 1)
    rows = np.arange(len(dirs))
    f0, f1 = Fv[rows, j - 1], Fv[rows, j]
    frac = np.clip((f0 - 0.5) / np.maximum(f0 - f1, 1e-9), 0, 1)
    t = steps[j - 1] + frac * (steps[j] - steps[j - 1])
    t = np.where(has, t, np.inf)
    hit = c[None, :] + dirs * np.where(has, t, 0.0)[:, None]
    gi = win.to_idx(hit).T
    g = np.stack([ndimage.map_coordinates(win.G[a], gi, order=1, mode="nearest") for a in range(3)], axis=1)
    n = -g / np.maximum(np.linalg.norm(g, axis=1, keepdims=True), 1e-9)
    return t, n


def aligned_chord(win: Window, c, dirs, tmax, phi_deg=30.0):
    """向かい合う面の間の厚さ: 点 c を通る直線で、両端の面の法線が直線の向きと phi 度以内で揃うものの長さの最小。

    dirs は前半と後半が反対向き(長さ 2*nd)。戻り値 (最小の長さ, その向き, 揃いを問わない最小の長さ)。揃うものが無ければ inf。
    """
    nd = len(dirs) // 2
    f0 = ndimage.map_coordinates(win.F, win.to_idx(np.asarray(c)[None]).T, order=1, mode="constant", cval=0.0)[0]
    if f0 < 0.5:                                   # 点が材料の外にあるときは測れない
        return math.inf, None, math.inf
    t, n = ray_hits(win, c, dirs, tmax)
    cosphi = math.cos(math.radians(phi_deg))
    a = np.einsum("ij,ij->i", dirs, n)                  # 出る向きと法線(外向き)の揃い
    ok = (a[:nd] >= cosphi) & (a[nd:] >= cosphi)
    L = t[:nd] + t[nd:]
    free = float(L.min()) if np.isfinite(L).any() else math.inf
    if not ok.any():
        return math.inf, None, free
    La = np.where(ok, L, np.inf)
    k = int(np.argmin(La))
    return float(La[k]), dirs[k], free


# ---------------------------------------------------------------- 文脈(保持・除外・荷重・拘束面との距離)
def point_tri_dist(P, tris, chunk=2_000_000):
    """点 P (N,3) から三角形群 tris (T,3,3) までの最短距離 (N,)。Ericson の最近点。"""
    P = np.asarray(P, float).reshape(-1, 3)
    tris = np.asarray(tris, float).reshape(-1, 3, 3)
    out = np.full(len(P), np.inf)
    if len(tris) == 0:
        return out
    A, B, C = tris[:, 0], tris[:, 1], tris[:, 2]
    AB, AC = B - A, C - A
    step = max(1, chunk // len(tris))
    for s in range(0, len(P), step):
        p = P[s:s + step][:, None, :]
        ap = p - A
        d1, d2 = (AB * ap).sum(-1), (AC * ap).sum(-1)
        bp = p - B
        d3, d4 = (AB * bp).sum(-1), (AC * bp).sum(-1)
        cp = p - C
        d5, d6 = (AB * cp).sum(-1), (AC * cp).sum(-1)
        vc = d1 * d4 - d3 * d2
        vb = d5 * d2 - d1 * d6
        va = d3 * d6 - d5 * d4
        denom = va + vb + vc
        v = np.where(denom != 0, vb / np.where(denom == 0, 1, denom), 0)
        w = np.where(denom != 0, vc / np.where(denom == 0, 1, denom), 0)
        q = A + AB * v[..., None] + AC * w[..., None]            # 面の内部の最近点
        def edge(t, a, b):
            return a + (b - a) * np.clip(t, 0, 1)[..., None]
        ab_t = d1 / np.where(d1 - d3 == 0, 1, d1 - d3)
        ac_t = d2 / np.where(d2 - d6 == 0, 1, d2 - d6)
        bc_t = (d4 - d3) / np.where((d4 - d3) + (d5 - d6) == 0, 1, (d4 - d3) + (d5 - d6))
        q = np.where(((vc < 0) & (d1 >= 0) & (d3 <= 0))[..., None], edge(ab_t, A, B), q)
        q = np.where(((vb < 0) & (d2 >= 0) & (d6 <= 0))[..., None], edge(ac_t, A, C), q)
        q = np.where(((va < 0) & ((d4 - d3) >= 0) & ((d5 - d6) >= 0))[..., None], edge(bc_t, B, C), q)
        q = np.where(((d1 <= 0) & (d2 <= 0))[..., None], A, q)
        q = np.where(((d3 >= 0) & (d4 <= d3))[..., None], B, q)
        q = np.where(((d6 >= 0) & (d5 <= d6))[..., None], C, q)
        out[s:s + step] = np.linalg.norm(p - q, axis=-1).min(axis=1)
    return out


def box_sdf(P, lo, hi):
    P = np.asarray(P, float).reshape(-1, 3)
    q = np.maximum(np.maximum(np.asarray(lo) - P, P - np.asarray(hi)), 0)
    inner = np.minimum(np.max(np.maximum(np.asarray(lo) - P, P - np.asarray(hi)), axis=1), 0)
    return np.linalg.norm(q, axis=1) + inner


def cyl_sdf(P, cx, cy, r, z0, z1):
    P = np.asarray(P, float).reshape(-1, 3)
    dr = np.hypot(P[:, 0] - cx, P[:, 1] - cy) - r
    dz = np.maximum(z0 - P[:, 2], P[:, 2] - z1)
    q = np.stack([np.maximum(dr, 0), np.maximum(dz, 0)], axis=1)
    return np.linalg.norm(q, axis=1) + np.minimum(np.maximum(dr, dz), 0)


def mesh_dihedral_near(vertices, faces, c, radius):
    """c から radius 以内にある辺の、隣り合う面の法線のなす角[度]の最大と、45° 以上の辺の数。"""
    tri = vertices[faces]
    n = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    n = n / np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-12)
    cen = tri.mean(axis=1)
    near = np.nonzero(np.linalg.norm(cen - c, axis=1) < radius + 2.0)[0]
    if len(near) == 0:
        return 0.0, 0
    sub = faces[near]
    edges = np.sort(np.stack([sub[:, [0, 1]], sub[:, [1, 2]], sub[:, [2, 0]]], axis=1).reshape(-1, 2), axis=1)
    owner = np.repeat(near, 3)
    order = np.lexsort((edges[:, 1], edges[:, 0]))
    e, o = edges[order], owner[order]
    same = np.all(e[1:] == e[:-1], axis=1)
    i = np.nonzero(same)[0]
    a, b = o[i], o[i + 1]
    mid = 0.5 * (vertices[e[i, 0]] + vertices[e[i, 1]])
    ok = np.linalg.norm(mid - c, axis=1) < radius
    if not ok.any():
        return 0.0, 0
    ang = np.degrees(np.arccos(np.clip(np.einsum("ij,ij->i", n[a[ok]], n[b[ok]]), -1, 1)))
    return float(ang.max()), int((ang >= 45).sum())


def surface_samples(vertices, faces, spacing, seed=0, max_points=400_000):
    """三角形を面積に比例して標本化する(1標本あたり約 spacing² の面積。最低1つ=重心)。(点, 法線, 面積の重み) を返す。"""
    tri = vertices[faces]
    n = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    area = 0.5 * np.linalg.norm(n, axis=1)
    n = n / np.maximum(2 * area[:, None], 1e-12)
    cnt = np.maximum(1, np.ceil(area / (spacing * spacing)).astype(int))
    if cnt.sum() > max_points:
        cnt = np.maximum(1, (cnt * (max_points / cnt.sum())).astype(int))
    rng = np.random.default_rng(seed)
    owner = np.repeat(np.arange(len(faces)), cnt)
    first = np.cumsum(cnt) - cnt
    r = rng.random((len(owner), 2))
    flip = r.sum(axis=1) > 1
    r[flip] = 1 - r[flip]
    a, b = r[:, :1], r[:, 1:]
    # 各三角形の最初の標本は重心にする
    is_first = np.zeros(len(owner), bool)
    is_first[first] = True
    a[is_first], b[is_first] = 1 / 3, 1 / 3
    pts = tri[owner, 0] * (1 - a - b) + tri[owner, 1] * a + tri[owner, 2] * b
    return pts, n[owner], area[owner] / cnt[owner], owner


def wall_thickness(win: Window, vertices, faces, tmax, phi_deg=30.0, inset=None, spacing=0.5, max_points=400_000, seed=0):
    """表面の標本点から内側(-法線)へ撃った射線の、材料を出るまでの長さ(壁の厚さ)。

    戻り値: dict(L, aligned, point, area, tri)。aligned は出た点の法線が射線と phi 度以内で向かい合うか。出なければ L=inf。
    """
    h = win.h
    inset = 0.75 * h if inset is None else inset
    pts0, nrm, area, owner = surface_samples(vertices, faces, spacing, seed, max_points)
    L = np.full(len(pts0), np.inf)
    al = np.zeros(len(pts0), bool)
    steps = np.arange(0.0, tmax + 0.25 * h, 0.5 * h)
    cosphi = math.cos(math.radians(phi_deg))
    for s in range(0, len(pts0), 20000):
        sl = slice(s, s + 20000)
        d = -nrm[sl]
        start = pts0[sl] + d * inset
        pts = start[:, None, :] + d[:, None, :] * steps[None, :, None]
        ij = win.to_idx(pts.reshape(-1, 3)).T
        Fv = ndimage.map_coordinates(win.F, ij, order=1, mode="constant", cval=0.0).reshape(len(d), len(steps))
        out = Fv < 0.5
        out[:, 0] = False
        has = out.any(axis=1)
        j = np.where(has, out.argmax(axis=1), 1)
        rows = np.arange(len(d))
        f0, f1 = Fv[rows, j - 1], Fv[rows, j]
        frac = np.clip((f0 - 0.5) / np.maximum(f0 - f1, 1e-9), 0, 1)
        t = steps[j - 1] + frac * (steps[j] - steps[j - 1])
        t = np.where(has, t + inset, np.inf)
        hit = start + d * np.where(has, t - inset, 0.0)[:, None]
        gi = win.to_idx(hit).T
        g = np.stack([ndimage.map_coordinates(win.G[a], gi, order=1, mode="nearest") for a in range(3)], axis=1)
        ne = -g / np.maximum(np.linalg.norm(g, axis=1, keepdims=True), 1e-9)
        L[sl] = t
        al[sl] = has & (np.einsum("ij,ij->i", d, ne) >= cosphi)
    return dict(L=L, aligned=al, point=pts0, area=area, tri=owner)

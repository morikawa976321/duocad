"""仕上げの 1 回を速くする。答えは変えない(試し: python fastlib.py <タグ>... で元の関数と突き合わせる)。lanes/coresdf の .venv
  topology              fasttopo.py(配列計算)
  _occupancy_once       三角形ごとの繰り返しを配列計算に
  fine_setup            固定・荷重の面と、その近くの面だけで節点の表を作る(離れた面は、節点の取り合いに関わらない)。材料によらない標本の重みは控える
自己交差の検査も速くしようとしたが、2 割しか縮まず、壊れた形で答えが変わったので入れていない。
  redist                表面から FAR より確かに遠いセルは探さない。探索は複数スレッド"""
import dataclasses, os
import numpy as np, scipy.ndimage as ndi
from scipy.spatial import cKDTree
from duocad.topopt import voxelize as VX, anchor, stress, acceptance, final_check
import sys; from pathlib import Path; sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tilt/r3")); import tiltlib as TL, fasttopo
NT = int(os.environ.get("OMP_NUM_THREADS", "4"))
_occ, _fs = VX._occupancy_once, TL.fine_setup
def _occupancy_once(soup, grid, jitter):
    nx, ny, nz = grid.shape; h = float(grid.spacing); rx, ry, cz = grid.centers_1d(0) + jitter[0] * h, grid.centers_1d(1) + jitter[1] * h, grid.centers_1d(2); a, b, c = soup.triangle_vertices()
    A = (b[:, 0] - a[:, 0]) * (c[:, 1] - a[:, 1]) - (b[:, 1] - a[:, 1]) * (c[:, 0] - a[:, 0]); flat = np.abs(A) <= 1e-12 * h * h
    mn = lambda k: np.minimum(np.minimum(a[:, k], b[:, k]), c[:, k]); mx = lambda k: np.maximum(np.maximum(a[:, k], b[:, k]), c[:, k])
    i0, i1 = np.searchsorted(rx, mn(0), side="left"), np.searchsorted(rx, mx(0), side="right"); j0, j1 = np.searchsorted(ry, mn(1), side="left"), np.searchsorted(ry, mx(1), side="right"); ok = ~flat & (i1 > i0) & (j1 > j0); t = np.flatnonzero(ok); ni, nj = (i1 - i0)[t], (j1 - j0)[t]; n = ni * nj
    if not len(t) or n.sum() > 4e7: return _occ(soup, grid, jitter)
    T = np.repeat(t, n); q = np.arange(n.sum()) - np.repeat(np.cumsum(n) - n, n); w = np.repeat(nj, n); I, J = i0[T] + q // w, j0[T] + q % w; px, py = rx[I], ry[J]; x0, y0, z0 = a[T].T; x1, y1, z1 = b[T].T; x2, y2, z2 = c[T].T; inv = (1.0 / A[t])[np.repeat(np.arange(len(t)), n)]
    l0 = ((x2 - x1) * (py - y1) - (y2 - y1) * (px - x1)) * inv; l1 = ((x0 - x2) * (py - y2) - (y0 - y2) * (px - x2)) * inv; l2 = ((x1 - x0) * (py - y0) - (y1 - y0) * (px - x0)) * inv; near = np.minimum(np.minimum(l0, l1), l2)
    if (np.abs(near) < VX.RAY_EDGE_TOLERANCE).any(): return _occ(soup, grid, jitter)      # 元の関数に、元の文面で断らせる
    k = near >= 0.0
    if not k.any(): return _occ(soup, grid, jitter)
    col = (I * ny + J)[k]; z = (l0 * z0 + l1 * z1 + l2 * z2)[k]; s = np.where(A[T[k]] > 0, -1, 1).astype(np.int64); o = np.lexsort((z, col)); col, z, s = col[o], z[o], s[o]; cum = np.cumsum(s); first = np.r_[True, col[1:] != col[:-1]]; last = np.r_[col[1:] != col[:-1], True]; st = np.flatnonzero(first); base = np.r_[0, cum[st[1:] - 1]]; wind = cum - base[np.cumsum(first) - 1]
    if (wind[last] != 0).any(): return _occ(soup, grid, jitter)
    m = ~last & (wind != 0); lo = np.searchsorted(cz, z[m], side="right"); hi = np.searchsorted(cz, np.roll(z, -1)[m], side="right"); D = np.zeros((nx * ny, nz + 1), np.int32); g = hi > lo; np.add.at(D, (col[m][g], lo[g]), 1); np.add.at(D, (col[m][g], hi[g]), -1)
    return (np.cumsum(D[:, :nz], axis=1) > 0).reshape(nx, ny, nz), dict(triangles=soup.triangle_count, jitter=jitter, jitter_attempts=1, flat_projection=int(flat.sum()), covers_no_column=int((~((i1 > i0) & (j1 > j0))).sum()), crossings=int(col.size), unbalanced_columns=0)
_near = {}
def _soup(prob, cond, r):
    """固定・荷重の面と、その三角形の箱から r 以内に三角形の箱がある面だけの三角形群。"""
    s = prob.prepared.space.soup; key = (id(s), tuple(cond.fixed_faces), tuple(cond.load_faces), r)
    if key not in _near:
        P = s.positions[s.triangles]; lo, hi = P.min(1), P.max(1); w = np.isin(s.face_index, [int(x) for x in (*cond.fixed_faces, *cond.load_faces)]); keep = np.zeros(len(P), bool)
        for l, h in zip(lo[w], hi[w]): keep |= ((lo <= h + r) & (hi >= l - r)).all(axis=1)
        k = np.isin(s.face_index, np.unique(s.face_index[keep])); _near[key] = (s, dataclasses.replace(s, triangles=s.triangles[k], face_index=s.face_index[k], solid_index=None if s.solid_index is None else s.solid_index[k]))
    return _near[key][1]
_smp = []
class Table:
    """anchor.AnchorTable のうち、固定・荷重の面だけを持つもの(fixed_dofs と load_vector は同じ値)。"""
    def __init__(self, grid, faces): self.grid, self.node_grid, self.faces = grid, anchor.NodeGrid(grid), faces      # faces = {面: (節点, 面積)}
    def node_ids(self, faces): return np.unique(np.concatenate([self.faces[int(x)][0] for x in np.atleast_1d(faces)]))
    def fixed_dofs(self, faces): return self.node_grid.dofs_of(self.node_ids(faces))
    def load_vector(self, faces, force):
        ids, ar = (np.concatenate([self.faces[int(x)][k] for x in np.atleast_1d(faces)]) for k in (0, 1)); w = ar / ar.sum(); f = np.zeros(self.node_grid.ndof)
        for k in range(3):
            if force[k] != 0.0: np.add.at(f, 3 * ids + k, w * float(force[k]))
        return f
def _samples(soup, want, grid):
    """面ごとの標本点の(節点, 重み, 面積)。材料によらない分なので、同じ格子なら控えを使う。固定・荷重でない面は、固定・荷重の面の標本から 2 半径より遠い標本を捨てる(節点を取り合えない)。"""
    key = (id(soup), tuple(want), tuple(grid.origin), grid.spacing, tuple(grid.shape))
    for k, r in _smp:
        if k == key: return r
    h = float(grid.spacing); R = anchor.DEFAULT_RADIUS_RATIO * h; off = anchor._candidate_offsets(anchor.DEFAULT_RADIUS_RATIO); o = np.asarray(grid.origin, float); ns = np.asarray(anchor.NodeGrid(grid).shape, np.int64); a, b, c = soup.triangle_vertices(); fs = sorted({int(x) for x in np.unique(soup.face_index)}); raw = {}
    for f in fs:
        t = soup.triangles_of_face(f); q = list(anchor._iter_samples(a[t], b[t], c[t], target=anchor.DEFAULT_SAMPLE_RATIO * h)); raw[f] = (np.concatenate([x[0] for x in q]), np.concatenate([x[1] for x in q])) if q else (np.zeros((0, 3)), np.zeros(0))
    tr = cKDTree(np.concatenate([raw[f][0] for f in want])); out = {}
    for f in fs:
        P, ar = raw[f]
        if f not in want: k = np.isfinite(tr.query(P, distance_upper_bound=2.0 * R + 0.01 * h, workers=NT)[0]); P, ar = P[k], ar[k]
        if not len(P): continue
        cd = np.floor((P - o) / h).astype(np.int64)[:, None, :] + off[None]; ok = np.all((cd >= 0) & (cd < ns), axis=2); cc = np.clip(cd, 0, ns - 1); ids = cc[:, :, 0] * (ns[1] * ns[2]) + cc[:, :, 1] * ns[2] + cc[:, :, 2]; out[f] = (ids, np.where(ok, np.maximum(0.0, 1.0 - np.linalg.norm(o + h * cc - P[:, None, :], axis=2) / R), 0.0), ar)
    _smp.append((key, out)); del _smp[:-3]; return out
def table_of(prob, cond, fine, allowed):
    soup = _soup(prob, cond, 2.0 * anchor.DEFAULT_RADIUS_RATIO * fine.spacing + 2.0 * fine.spacing); want = sorted({int(x) for x in (*cond.fixed_faces, *cond.load_faces)}); al = np.asarray(allowed, bool).ravel(); S = _samples(soup, want, fine); own = np.full(al.size, -1, np.int64); oa = np.zeros(al.size); R = {}
    for f in sorted(S):
        ids, w0, ar = S[f]; w = np.where(al[ids], w0, 0.0); ws = w.sum(axis=1); k = ws > 0.0; ct = (w[k] / ws[k][:, None] * ar[k][:, None]).ravel(); fi = ids[k].ravel(); g = ct > 0.0; acc = np.bincount(fi[g], weights=ct[g], minlength=al.size); hit = np.unique(fi[g]); R[f] = (hit, acc[hit]); b = R[f][1] > oa[hit]; own[hit[b]] = f; oa[hit[b]] = R[f][1][b]
    T = {f: (R[f][0][own[R[f][0]] == f], R[f][1][own[R[f][0]] == f]) if f in R else (np.zeros(0, np.int64), np.zeros(0)) for f in want}
    return Table(fine, T) if all(len(x[0]) for x in T.values()) else anchor.build_anchors(soup, fine, allowed_nodes=allowed)      # 節点の無い面があれば、元の作り方で元の文面の例外にする
_layer = {}
def fine_setup(prob, vertices, faces, factor):
    grid, cond = prob.prepared.space.grid, prob.prepared.conditions; v, f = np.asarray(vertices, float), np.asarray(faces); lo, hi = final_check._crop(grid, v); h = float(grid.spacing)
    fine = VX.Grid(origin=tuple(float(o) + h * int(i) for o, i in zip(grid.origin, lo)), spacing=h / factor, shape=tuple(int(n) * factor for n in hi - lo)); material = VX.occupancy(VX.TriangleSoup(positions=v, triangles=f, face_index=np.zeros(len(f), np.int64)), fine, allow_empty=True)[0]
    table = table_of(prob, cond, fine, acceptance.active_nodes(material)); key = id(cond)
    if key not in _layer: nodes = [anchor.face_node_ids(cond.table, x) for x in tuple(cond.fixed_faces) + tuple(cond.load_faces)]; _layer[key] = (cond, stress.boundary_layer_cells(grid.shape, np.concatenate(nodes) if nodes else np.zeros(0, np.int64)))
    layer = final_check._refine_cells(_layer[key][1], lo, hi, factor); keep = np.zeros(material.shape, bool) if cond.keep_cells is None else final_check._refine_cells(cond.keep_cells, lo, hi, factor)
    return dict(fine=fine, material=material, table=table, region=material & ~layer & ~keep, cond=cond)
def make_redist(H):
    def redist(ev, phi, ctx):
        """shaveH.redist と同じ。"""
        v, f = ev.mesh(phi); T = np.asarray(v, float)[np.asarray(f)]; c = np.cross(T[:, 1] - T[:, 0], T[:, 2] - T[:, 0]); ar = 0.5 * np.linalg.norm(c, axis=1); nm = c / np.maximum(2.0 * ar, 1e-12)[:, None]; g = np.random.default_rng(0); i = np.repeat(np.arange(len(T)), np.ceil(ar / 0.06).astype(int)); r = g.random((len(i), 2)); r[r.sum(1) > 1] = 1 - r[r.sum(1) > 1]
        P = T[i, 0] + r[:, :1] * (T[i, 1] - T[i, 0]) + r[:, 1:] * (T[i, 2] - T[i, 0]); o, h, sh = np.asarray(ctx.grid.origin), ctx.h, phi.shape; S = np.ones(sh, bool); S[tuple(np.clip(np.floor((P - o) / h).astype(int), 0, np.array(sh) - 1).T)] = False
        X = np.argwhere(ndi.distance_transform_edt(S) * h <= H.FAR + 2.0 * h); s = np.where(phi > 0, 1.0, -1.0); out = s * H.FAR; Y = o + (X + 0.5) * h; d, j = cKDTree(P).query(Y, distance_upper_bound=H.FAR, workers=NT); d = np.minimum(d, H.FAR); j = np.minimum(j, len(P) - 1); pl = np.abs(np.einsum("ij,ij->i", Y - P[j], nm[i[j]])); k = tuple(X.T); out[k] = s[k] * np.where(d < 0.6, np.minimum(pl, d), d); return out
    return redist
def install(H=None):
    fasttopo.install(); VX._occupancy_once = _occupancy_once; TL.fine_setup = fine_setup
    if H is not None and not getattr(H, "_fast", False): H._fast = True; H.redist = make_redist(H)
if __name__ == "__main__":
    os.environ["SHAVE_FAST"] = "0"; import time, adj_bench as B, trans_probe as Q
    from adj_bench import H, judge
    def clock(fn, *a): t = time.perf_counter(); r = fn(*a); return r, round(time.perf_counter() - t, 3)
    for tag in sys.argv[1:]:
        d = next(x for x in Q.DIRS if (x / f"{tag}.npz").exists()); case = tag.split("_")[1]; prob, ctx, ev, req = B.setup(case); z = np.load(d / f"{tag}.npz"); v, f = judge.finalized(case, np.asarray(z["vertices"], float), np.asarray(z["faces"])); phi = H.tidy(H.field_of(v, f, ctx), ctx)[0]; cp = ev.judge.case_at(case, 1, light=True).prob
        (a, ta), (b, tb) = clock(H.redist, ev, phi, ctx), clock(make_redist(H), ev, phi, ctx); print(tag, "redist 差", float(np.abs(a - b).max()), ta, tb)
        for k in (3, 4):
            (a, ta) = clock(_fs, cp, v, f, k); VX._occupancy_once = _occupancy_once; fine_setup(cp, v, f, k); (b, tb) = clock(fine_setup, cp, v, f, k); VX._occupancy_once = _occ; c = a["cond"]; fl = [np.array_equal(a["material"], b["material"]), np.array_equal(a["region"], b["region"]), np.array_equal(a["table"].fixed_dofs(c.fixed_faces), b["table"].fixed_dofs(c.fixed_faces))] + [np.array_equal(p, q) for p, q in zip([a["table"].load_vector([x], c.forces[i]) for i, x in enumerate(c.load_faces)] + list(TL.tilted_loads(a["table"], c.load_faces, c.forces)), [b["table"].load_vector([x], c.forces[i]) for i, x in enumerate(c.load_faces)] + list(TL.tilted_loads(b["table"], c.load_faces, c.forces)))]; print("  fine_setup", k, fl, ta, tb)

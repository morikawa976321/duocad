"""10節点2次四面体(直辺)の線形弾性。四面体化(TetGen)・組み立て・求解・境界三角形の応力。"""
from __future__ import annotations

import numpy as np
import scipy.sparse as sp

# 中間節点の辺。局所節点 4..9
EDGES = np.array([(0, 1), (1, 2), (0, 2), (0, 3), (1, 3), (2, 3)])
# 面 m(局所頂点 m の対面)を作る頂点
FACE_VERTS = np.array([(1, 2, 3), (0, 2, 3), (0, 1, 3), (0, 1, 2)])
_A, _B = 0.5854101966249685, 0.1381966011250105
GAUSS4 = np.array([[_A, _B, _B, _B], [_B, _A, _B, _B], [_B, _B, _A, _B], [_B, _B, _B, _A]])


TETGEN_USED: list = []  # 実際に通った TetGen の指定(記録用)


def tetrahedralize(v, f, max_edge, extra_points=None, minratio=1.5, strict=False):
    """閉じた三角形メッシュを四面体化して (nodes, tets4) を返す。`extra_points` は内部に節点として足す点。"""
    import tetgen

    pts = np.asarray(v, float)
    if extra_points is not None and len(extra_points):
        pts = np.vstack([pts, np.asarray(extra_points, float)])
    vol = max_edge ** 3 / (6.0 * np.sqrt(2.0))
    # TetGen は入力によって内部エラー(split_subface など)で落ちる。品質の条件を緩めて順に試す
    ladder = (f"pq{minratio}a{vol:.6g}Q", f"pq3.0a{vol:.6g}Q", f"pa{vol:.6g}Q", f"pYa{vol:.6g}Q")
    if strict:  # 品質の条件を外した網目は細長い四面体が残り、求解の残差が 1e-2 台になった
        ladder = ladder[:2]
    last = None
    for sw in ladder:
        try:
            tg = tetgen.TetGen(pts, np.asarray(f, np.int32))
            nodes, tets, *_ = tg.tetrahedralize(switches=sw)
            TETGEN_USED.append(sw)
            return np.asarray(nodes, float), np.asarray(tets, np.int64)
        except RuntimeError as error:
            last = error
    raise last


def to_quadratic(nodes, tets4):
    """中間節点を足す。戻り (nodes10, tets10)。"""
    tets4 = np.asarray(tets4, np.int64)
    e = tets4[:, EDGES]                       # (ne,6,2)
    e = np.sort(e, axis=2).reshape(-1, 2)
    uniq, inv = np.unique(e, axis=0, return_inverse=True)
    mid = 0.5 * (nodes[uniq[:, 0]] + nodes[uniq[:, 1]])
    ids = len(nodes) + inv.reshape(-1, 6)
    return np.vstack([nodes, mid]), np.hstack([tets4, ids])


def _geometry(nodes, tets):
    x = nodes[tets[:, :4]]                    # (ne,4,3)
    J = np.stack([x[:, 1] - x[:, 0], x[:, 2] - x[:, 0], x[:, 3] - x[:, 0]], axis=2)  # 列が辺
    det = np.linalg.det(J)
    Jinv = np.linalg.inv(J)                   # dL_{1..3}/dx = Jinv の行
    dL = np.empty((len(tets), 4, 3))
    dL[:, 1:] = Jinv
    dL[:, 0] = -Jinv.sum(axis=1)
    return dL, det / 6.0


def _dN_dL(L):
    """L (...,4) → dN/dL (...,10,4)"""
    out = np.zeros(L.shape[:-1] + (10, 4))
    for i in range(4):
        out[..., i, i] = 4 * L[..., i] - 1
    for k, (a, b) in enumerate(EDGES):
        out[..., 4 + k, a] = 4 * L[..., b]
        out[..., 4 + k, b] = 4 * L[..., a]
    return out


def _B(dNdx):
    """dN/dx (ne,10,3) → B (ne,6,30)。歪みの並びは [xx,yy,zz,xy,yz,zx](工学せん断歪み)。"""
    ne = dNdx.shape[0]
    B = np.zeros((ne, 6, 30))
    gx, gy, gz = dNdx[..., 0], dNdx[..., 1], dNdx[..., 2]
    B[:, 0, 0::3] = gx
    B[:, 1, 1::3] = gy
    B[:, 2, 2::3] = gz
    B[:, 3, 0::3] = gy
    B[:, 3, 1::3] = gx
    B[:, 4, 1::3] = gz
    B[:, 4, 2::3] = gy
    B[:, 5, 0::3] = gz
    B[:, 5, 2::3] = gx
    return B


def elasticity(E, nu):
    c = E / ((1 + nu) * (1 - 2 * nu))
    D = np.zeros((6, 6))
    D[:3, :3] = c * nu
    D[[0, 1, 2], [0, 1, 2]] = c * (1 - nu)
    D[[3, 4, 5], [3, 4, 5]] = c * (1 - 2 * nu) / 2
    return D


class Model:
    def __init__(self, nodes, tets, E, nu):
        self.nodes, self.tets = np.asarray(nodes, float), np.asarray(tets, np.int64)
        dL, vol = _geometry(self.nodes, self.tets)
        neg = vol < 0
        if neg.any():  # 向きをそろえる(頂点1と2、対応する中間節点を入れ替え)
            t = self.tets[neg]
            t[:, [1, 2]] = t[:, [2, 1]]
            t[:, [4, 6]] = t[:, [6, 4]]          # (0,1)<->(0,2)
            t[:, [8, 9]] = t[:, [9, 8]]          # (1,3)<->(2,3)
            self.tets[neg] = t
            dL, vol = _geometry(self.nodes, self.tets)
        self.dL, self.vol = dL, vol
        self.D = elasticity(E, nu)
        self.ndof = 3 * len(self.nodes)

    def edof(self, idx):
        t = self.tets[idx]
        return (3 * t[:, :, None] + np.arange(3)).reshape(len(idx), 30)

    def B_at(self, idx, L):
        """要素 idx の重心座標 L (len(idx),4) での B。"""
        dNdx = _dN_dL(L) @ self.dL[idx]     # (n,10,3)
        return _B(dNdx)

    def stiffness_free_upper(self, free_index, chunk=10000):
        """自由度だけの剛性の上三角 (CSR)。free_index[dof] = 自由度の通し番号、固定は -1。"""
        ne, nf = len(self.tets), int(free_index.max()) + 1
        parts = []
        iu, ju = np.triu_indices(30)
        for s in range(0, ne, chunk):
            idx = np.arange(s, min(ne, s + chunk))
            ke = np.zeros((len(idx), 30, 30))
            for q in range(4):
                B = self.B_at(idx, np.broadcast_to(GAUSS4[q], (len(idx), 4)))
                ke += 0.25 * self.vol[idx, None, None] * np.einsum("eki,kl,elj->eij", B, self.D, B, optimize=True)
            fe = free_index[self.edof(idx)]                    # (n,30)
            r, c = fe[:, iu], fe[:, ju]
            val = ke[:, iu, ju]
            lo, hi = np.minimum(r, c), np.maximum(r, c)
            m = lo >= 0
            parts.append(sp.coo_matrix((val[m], (lo[m], hi[m])), shape=(nf, nf)).tocsr())
            del ke, r, c, val, lo, hi, m
        while len(parts) > 1:  # 2つずつ足して途中の大きさを抑える
            parts = [parts[i] + parts[i + 1] if i + 1 < len(parts) else parts[i] for i in range(0, len(parts), 2)]
        return parts[0]

    def solve(self, fixed_dofs, F, direct_max_dof=350_000):
        fixed = np.zeros(self.ndof, bool)
        fixed[fixed_dofs] = True
        free_index = np.full(self.ndof, -1, np.int64)
        free_index[~fixed] = np.arange(int((~fixed).sum()))
        U = self.stiffness_free_upper(free_index)
        b = F[~fixed]
        u = np.zeros(self.ndof)
        if U.shape[0] <= direct_max_dof:
            self.solver = "pardiso"
            x = _spd_solve(U, b)
        else:
            self.solver = "amg_cg"
            x = _amg_cg(U, b, None, self, ~fixed)
        u[~fixed] = x
        r = _sym_apply(U, x) - b
        self.relative_residual = float(np.linalg.norm(r) / max(np.linalg.norm(b), 1e-300))
        return u

    def stress_at(self, idx, L, u):
        """応力テンソル(Voigt [xx,yy,zz,xy,yz,zx])(n,6)。"""
        B = self.B_at(idx, L)
        ue = u[self.edof(idx)]
        eps = np.einsum("eij,ej->ei", B, ue)
        return eps @ self.D.T


def _sym_apply(U, x):
    return U @ x + U.T @ x - U.diagonal() * x


def _amg_cg(U, b, _unused, model, free_mask, tol=1e-9):
    """上三角 U の対称行列を、剛体モードを近零空間にした平滑化集約 AMG 前処理の CG で解く。"""
    import pyamg

    A = (U + U.T - sp.diags(U.diagonal())).tocsr()
    xyz = np.repeat(model.nodes, 3, axis=0)[free_mask]
    comp = np.tile(np.arange(3), len(model.nodes))[free_mask]
    Bm = np.zeros((A.shape[0], 6))
    for c in range(3):
        Bm[comp == c, c] = 1.0
    x, y, z = xyz[:, 0], xyz[:, 1], xyz[:, 2]
    Bm[comp == 0, 3], Bm[comp == 1, 3] = -y[comp == 0], x[comp == 1]
    Bm[comp == 1, 4], Bm[comp == 2, 4] = -z[comp == 1], y[comp == 2]
    Bm[comp == 0, 5], Bm[comp == 2, 5] = z[comp == 0], -x[comp == 2]
    ml = pyamg.smoothed_aggregation_solver(A, B=Bm, symmetry="symmetric", strength=("symmetric", {"theta": 0.0}),
                                           max_coarse=2000)
    res = []
    sol = ml.solve(b, tol=tol, accel="cg", maxiter=600, residuals=res)
    model.cg_iterations = len(res)
    return sol


PARDISO_LIMIT_MB = 8000  # 因子のメモリの上限(1本 10GB から組み立て・応力の分を引いた値。置いた値)
REFINE_STEPS = 8


def _spd_solve(U, b):
    import pypardiso

    solver = pypardiso.PyPardisoSolver(mtype=2)
    solver.set_iparm(1, 1)
    U = U.tocsr()
    U.sort_indices()
    # 解析(phase 11)で MKL が見積もるピークメモリ [KB] を見て、上限を超えるなら因子分解に進まない
    solver.set_phase(11)
    solver._call_pardiso(U, np.asarray(b, float))
    need_mb = max(int(solver.iparm[14]), int(solver.iparm[15]) + int(solver.iparm[16])) / 1024
    if need_mb > PARDISO_LIMIT_MB:
        solver.free_memory(everything=True)
        raise MemoryError(f"pardiso の見積もり {need_mb:.0f} MB > {PARDISO_LIMIT_MB} MB")
    solver.set_phase(22)
    solver._call_pardiso(U, np.asarray(b, float))
    solver.set_phase(33)
    b = np.asarray(b, float)
    x = solver._call_pardiso(U, b)
    # 細長い四面体が残ると行列の条件が悪く、1回の解では残差が 1e-2 台に残った。同じ因子で反復改良する
    for _ in range(REFINE_STEPS):
        r = b - _sym_apply(U, x)
        if np.linalg.norm(r) <= 1e-10 * np.linalg.norm(b):
            break
        x = x + solver._call_pardiso(U, r)
    solver.free_memory(everything=True)
    return x


def von_mises(s):
    xx, yy, zz, xy, yz, zx = s.T
    return np.sqrt(0.5 * ((xx - yy) ** 2 + (yy - zz) ** 2 + (zz - xx) ** 2) + 3 * (xy ** 2 + yz ** 2 + zx ** 2))


def boundary_faces(tets):
    """境界三角形。戻り (elem, local_face_m, tri(3 corner node ids))。"""
    t = tets[:, :4]
    faces = np.concatenate([t[:, FACE_VERTS[m]] for m in range(4)])
    elem = np.tile(np.arange(len(t)), 4)
    local = np.repeat(np.arange(4), len(t))
    key = np.sort(faces, axis=1)
    _, inv, cnt = np.unique(key, axis=0, return_inverse=True, return_counts=True)
    once = cnt[inv.ravel()] == 1
    return elem[once], local[once], faces[once]


def surface_stress(model, u):
    """境界三角形ごとの (重心座標, 面積, 重心の von Mises)。"""
    elem, m, tri = boundary_faces(model.tets)
    L = np.full((len(elem), 4), 1.0 / 3.0)
    L[np.arange(len(elem)), m] = 0.0
    vm = np.empty(len(elem))
    for s in range(0, len(elem), 50000):
        sl = slice(s, s + 50000)
        vm[sl] = von_mises(model.stress_at(elem[sl], L[sl], u))
    p = model.nodes[tri]
    c = p.mean(axis=1)
    area = 0.5 * np.linalg.norm(np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0]), axis=1)
    return c, area, vm, elem


def top_area(values, areas, area_mm2):
    o = np.argsort(values)[::-1]
    cum = np.cumsum(areas[o])
    k = int(np.searchsorted(cum, area_mm2 - 1e-12))
    return float(values[o][min(k, len(o) - 1)])


def point_triangle_distance(P, a, b, c):
    """点群 P (n,3) と三角形 abc の最短距離 (n,)(Ericson の最近点)。"""
    ab, ac, ap = b - a, c - a, P - a
    d1, d2 = ap @ ab, ap @ ac
    bp = P - b
    d3, d4 = bp @ ab, bp @ ac
    cp = P - c
    d5, d6 = cp @ ab, cp @ ac
    va = d3 * d6 - d5 * d4
    vb = d5 * d2 - d1 * d6
    vc = d1 * d4 - d3 * d2
    denom = va + vb + vc
    with np.errstate(divide="ignore", invalid="ignore"):
        v = vb / denom
        w = vc / denom
    q = a + v[:, None] * ab + w[:, None] * ac           # 内部
    # 辺・頂点の場合を上書き
    def seg(p0, p1):
        d = p1 - p0
        t = np.clip(((P - p0) @ d) / max(d @ d, 1e-300), 0, 1)
        return p0 + t[:, None] * d
    inside = (va >= 0) & (vb >= 0) & (vc >= 0) & (denom > 0)
    best = np.where(inside[:, None], q, np.nan)
    dist = np.linalg.norm(P - best, axis=1)
    for p0, p1 in ((a, b), (b, c), (c, a)):
        dd = np.linalg.norm(P - seg(p0, p1), axis=1)
        dist = np.where(inside, dist, np.fmin(np.nan_to_num(dist, nan=np.inf), dd))
    return dist


def distance_to_triangles(P, tris):
    """P (n,3) と三角形群 tris (m,3,3) の最短距離。"""
    d = np.full(len(P), np.inf)
    for a, b, c in tris:
        d = np.minimum(d, point_triangle_distance(P, a, b, c))
    return d


def winding_number(P, V, F, chunk=200000):
    """一般化巻き数(閉じたメッシュの内部で 1)。"""
    P = np.asarray(P, float)
    w = np.zeros(len(P))
    tri = V[F]
    step = max(1, chunk // max(len(P), 1))
    for s in range(0, len(F), step):
        t = tri[s:s + step]                                   # (m,3,3)
        a = t[None, :, 0] - P[:, None]
        b = t[None, :, 1] - P[:, None]
        c = t[None, :, 2] - P[:, None]
        la, lb, lc = (np.linalg.norm(x, axis=2) for x in (a, b, c))
        num = np.einsum("pmi,pmi->pm", a, np.cross(b, c))
        den = la * lb * lc + np.einsum("pmi,pmi->pm", a, b) * lc + np.einsum("pmi,pmi->pm", b, c) * la \
            + np.einsum("pmi,pmi->pm", c, a) * lb
        w += np.arctan2(num, den).sum(axis=1)
    return w / (2 * np.pi)


def refine_surface(v, f, centers, radius, target_edge, max_passes=24):
    """centers から radius 以内に中点がある辺のうち target_edge より長いものを中点で割る(平らな面の上なので形は変わらない)。
    割った辺の数(0〜3)に応じて三角形を 2〜4 個に分ける。辺の分割は両側の三角形で共有されるので網目はつながったまま。"""
    from scipy.spatial import cKDTree

    v = np.asarray(v, float).copy()
    f = np.asarray(f, np.int64).copy()
    tree = cKDTree(np.asarray(centers, float))
    for _ in range(max_passes):
        e = np.stack([f[:, [0, 1]], f[:, [1, 2]], f[:, [2, 0]]], axis=1).reshape(-1, 2)
        key = np.sort(e, axis=1)
        uniq, inv = np.unique(key, axis=0, return_inverse=True)
        inv = inv.reshape(-1, 3)
        mid = 0.5 * (v[uniq[:, 0]] + v[uniq[:, 1]])
        length = np.linalg.norm(v[uniq[:, 0]] - v[uniq[:, 1]], axis=1)
        d, _ = tree.query(mid, distance_upper_bound=radius + 0.5 * float(length.max()))
        near = (length > target_edge) & (d <= radius + 0.5 * length)
        # 各三角形の最長辺だけを割る(細長い三角形を中点で割り続けると細長いまま増える)
        longest = inv[np.arange(len(f)), np.argmax(length[inv], axis=1)]
        split = np.zeros(len(uniq), bool)
        split[longest] = True
        split &= near
        if not split.any():
            break
        new_id = np.full(len(uniq), -1, np.int64)
        new_id[split] = len(v) + np.arange(int(split.sum()))
        v = np.vstack([v, mid[split]])
        m = new_id[inv]                                     # (nf,3): 辺 01,12,20 の中点
        out = [f[(m < 0).all(axis=1)]]
        for t, mm in zip(f[(m >= 0).any(axis=1)], m[(m >= 0).any(axis=1)]):
            a, b, c = t
            mab, mbc, mca = mm
            k = int((mm >= 0).sum())
            if k == 3:
                out.append(np.array([[a, mab, mca], [mab, b, mbc], [mca, mbc, c], [mab, mbc, mca]]))
                continue
            # 割った辺が先頭に来るよう回す
            for _r in range(3):
                if mab >= 0 and (k == 1 or mbc >= 0):
                    break
                a, b, c = b, c, a
                mab, mbc, mca = mbc, mca, mab
            if k == 1:
                out.append(np.array([[a, mab, c], [mab, b, c]]))
            else:  # 辺 ab と bc
                out.append(np.array([[mab, b, mbc], [a, mab, mbc], [a, mbc, c]]))
        f = np.vstack(out)
    return v, f

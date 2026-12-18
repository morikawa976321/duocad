"""体に沿った2次四面体の解析(T)。最適化の反復の中で使う形にしたもの。

四面体化は fTetWild(pytetwild、MPL)の出力の四面体をそのまま使う(TetGen は AGPL で製品に入れられない)。
比べるために TetGen(品質 q2.0)の経路も残す。2次化・組み立て・応力は bodyfit の tet10(検証済み)を使う。

T の安全率(REPORT_r3.md 1章で結果を見る前に決めた定義):
  完成メッシュ(finalize 後)を四面体にし、部材域(採点と同じ: 探索格子の保持セル・境界層セルを除く。表面点を
  0.333 mm 内側へずらして引く)の境界三角形の重心の von Mises を、実面積の上位 4 mm² で読んだ値 σ4。SF = 40/σ4。
"""
from __future__ import annotations

import ctypes
import sys
import time
from pathlib import Path

import numpy as np
import scipy.sparse as sp
from scipy.spatial import cKDTree

HERE = Path(__file__).resolve().parent
for p in (HERE, HERE / "ls"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from bf import tet10  # noqa: E402
from duocad.topopt import anchor, stress  # noqa: E402

NU = 0.3
TOP_AREA_MM2 = 4.0
OWNER_DEPTH_MM = 0.667 / 2  # bodyfit 9-1 の訂正と同じ(格子の面に乗る保持体の面を材料の側のセルで引く)
PM_DEPTH = 0.4
PNORM = 8.0
MAX_PARDISO_MB = 2600


def peak_mb():
    class PMC(ctypes.Structure):
        _fields_ = [("cb", ctypes.c_ulong), ("PageFaultCount", ctypes.c_ulong), ("PeakWorkingSetSize", ctypes.c_size_t),
                    ("WorkingSetSize", ctypes.c_size_t), ("a", ctypes.c_size_t), ("b", ctypes.c_size_t),
                    ("c", ctypes.c_size_t), ("d", ctypes.c_size_t), ("PagefileUsage", ctypes.c_size_t),
                    ("PeakPagefileUsage", ctypes.c_size_t)]
    pmc = PMC()
    pmc.cb = ctypes.sizeof(PMC)
    k32, psapi = ctypes.windll.kernel32, ctypes.windll.psapi
    k32.GetCurrentProcess.restype = ctypes.c_void_p
    psapi.GetProcessMemoryInfo.argtypes = [ctypes.c_void_p, ctypes.POINTER(PMC), ctypes.c_ulong]
    psapi.GetProcessMemoryInfo(k32.GetCurrentProcess(), ctypes.byref(pmc), pmc.cb)
    return int(pmc.PeakWorkingSetSize / 2 ** 20), int(pmc.WorkingSetSize / 2 ** 20)


def sample_triangles(tris, spacing):
    pts, areas = [], []
    for a, b, c in tris:
        n = max(1, int(np.ceil(max(np.linalg.norm(b - a), np.linalg.norm(c - b), np.linalg.norm(a - c)) / spacing)))
        i, j = np.meshgrid(np.arange(n), np.arange(n), indexing="ij")
        m = i + j < n
        i, j = i[m], j[m]
        up = np.c_[i + 1 / 3, j + 1 / 3]
        dn_m = i + j < n - 1
        dn = np.c_[i[dn_m] + 2 / 3, j[dn_m] + 2 / 3]
        uv = np.vstack([up, dn]) / n
        pts.append(a + uv[:, :1] * (b - a) + uv[:, 1:] * (c - a))
        area = 0.5 * np.linalg.norm(np.cross(b - a, c - a))
        areas.append(np.full(len(uv), area / n ** 2))
    return np.vstack(pts), np.concatenate(areas)


def mesh_ftetwild(v, f, edge, eps_mm, threads=2, bg=None, **kw):
    """fTetWild で四面体化。bg = (bg_nodes, bg_tets, bg_edge_per_node) で局所の辺の長さを与える。"""
    import pytetwild
    v = np.asarray(v, float)
    diag = float(np.linalg.norm(np.ptp(v, axis=0)))
    if bg is not None:
        kw.update(bg_vertices=np.asarray(bg[0], float), bg_tets=np.asarray(bg[1], np.int32),
                  bg_values=np.asarray(bg[2], float))
    nodes, tets = pytetwild.tetrahedralize(v, np.asarray(f, np.int32), edge_length_abs=edge, epsilon=eps_mm / diag,
                                           optimize=True, num_threads=threads, quiet=True, **kw)
    return np.asarray(nodes, float), np.asarray(tets, np.int64)


def boundary_surface(nodes, tets):
    """四面体網の外表面(外向きの三角形)。"""
    elem, m, tri = tet10.boundary_faces(tets)
    p = nodes[tri]
    n = np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0])
    opp = nodes[tets[elem, m]]
    flip = np.einsum("ni,ni->n", n, p.mean(axis=1) - opp) < 0
    tri[flip] = tri[flip][:, ::-1]
    used, inv = np.unique(tri.ravel(), return_inverse=True)
    return nodes[used], inv.reshape(-1, 3).astype(np.int64)


def mesh_tetgen(v, f, edge, eps_mm, threads=2):
    """比較用: fTetWild で面を作り直し(辺 edge)、TetGen(品質 q2.0、体積の上限は辺 edge 相当)で四面体化。"""
    n0, t0 = mesh_ftetwild(v, f, edge, eps_mm, threads)
    sv, sf = boundary_surface(n0, t0)
    return tet10.tetrahedralize(sv, sf, edge, minratio=2.0, strict=True)


def mesh_decimated(v, f, n_tri, edge, quality=2.0):
    """表面を二次誤差の間引き(fast_simplification)で n_tri 三角形まで減らし、TetGen(品質 quality、体積の上限は辺 edge 相当)。
    TetGen は AGPL(製品には入れられない)。"""
    import fast_simplification
    v = np.asarray(v, float)
    f = np.asarray(f, np.int64)
    red = max(0.0, 1.0 - n_tri / len(f))
    v2, f2 = fast_simplification.simplify(v.astype(np.float32), f.astype(np.int32), target_reduction=red)
    return tet10.tetrahedralize(np.asarray(v2, float), np.asarray(f2, np.int64), edge, minratio=quality, strict=True)


def to_quadratic(nodes, tets4):
    """tet10.to_quadratic と同じ並び。中間節点の両端(辺)も返す。"""
    tets4 = np.asarray(tets4, np.int64)
    e = np.sort(tets4[:, tet10.EDGES], axis=2).reshape(-1, 2)
    uniq, inv = np.unique(e, axis=0, return_inverse=True)
    mid = 0.5 * (nodes[uniq[:, 0]] + nodes[uniq[:, 1]])
    ids = len(nodes) + inv.reshape(-1, 6)
    return np.vstack([nodes, mid]), np.hstack([tets4, ids]), uniq


def largest_component(tets4, n_nodes):
    """節点を共有する四面体の最大の連結成分。丸めた形(pymeshlab の一様格子)に離れた小片が残り、PARDISO が零ピボット(-4)で落ちた。"""
    from scipy.sparse.csgraph import connected_components
    ne = len(tets4)
    rows = np.repeat(np.arange(ne), 4)
    inc = sp.csr_matrix((np.ones(4 * ne), (rows, tets4.ravel())), shape=(ne, n_nodes))
    n, lab = connected_components(inc @ inc.T, directed=False)
    if n == 1:
        return tets4
    big = np.argmax(np.bincount(lab))
    return tets4[lab == big]


class TetCase:
    """題材ごとに1回作る(拘束面・荷重面・除外域)。"""

    def __init__(self, prob, face_tol=0.08):
        cond, space = prob.prepared.conditions, prob.prepared.space
        self.cond, self.grid = cond, space.grid
        soup = space.soup
        self.face_tris = {int(k): soup.positions[soup.triangles[soup.face_index == k]]
                          for k in list(cond.fixed_faces) + list(cond.load_faces)}
        ids = [anchor.face_node_ids(cond.table, k) for k in tuple(cond.fixed_faces) + tuple(cond.load_faces)]
        layer = stress.boundary_layer_cells(self.grid.shape, np.concatenate(ids))
        keep = np.zeros(self.grid.shape, bool) if cond.keep_cells is None else np.asarray(cond.keep_cells, bool)
        self.excl = layer | keep
        self.face_tol = face_tol
        self.load_samples = {k: sample_triangles(self.face_tris[int(k)], 0.2) for k in cond.load_faces}

    def excluded(self, p):
        o, h = np.asarray(self.grid.origin, float), float(self.grid.spacing)
        idx = np.floor((p - o) / h).astype(np.int64)
        shape = np.asarray(self.grid.shape)
        inside = np.all((idx >= 0) & (idx < shape), axis=1)
        out = np.zeros(len(p), bool)
        ii = idx[inside]
        out[inside] = self.excl[ii[:, 0], ii[:, 1], ii[:, 2]]
        return out

    def corners_on_face(self, nodes4, k):
        tris = self.face_tris[int(k)]
        t = self.face_tol
        lo, hi = tris.reshape(-1, 3).min(0) - t, tris.reshape(-1, 3).max(0) + t
        cand = np.flatnonzero(np.all((nodes4 >= lo) & (nodes4 <= hi), axis=1))
        if not len(cand):
            return cand
        d = tet10.distance_to_triangles(nodes4[cand], tris)
        return cand[d < t]

    def face_nodes(self, nodes4, edges, k):
        """面 k の上の頂点と、両端がその上にある辺の中間節点。"""
        c = self.corners_on_face(nodes4, k)
        on = np.zeros(len(nodes4), bool)
        on[c] = True
        mids = len(nodes4) + np.flatnonzero(on[edges[:, 0]] & on[edges[:, 1]])
        return np.concatenate([c, mids])

    def analyze(self, nodes4, tets4, adjoint=False, pm=False, keep_model=False, allow_amg=False):
        """戻り dict(sf, top, ...)。adjoint なら sens_tet(四面体ごとの −dJ/dρ / 体積)と tet_centroids。"""
        t0 = time.perf_counter()
        nodes4 = np.asarray(nodes4, float)
        tets4 = largest_component(np.asarray(tets4, np.int64), len(nodes4))
        nodes, tets, edges = to_quadratic(nodes4, tets4)
        model = tet10.Model(nodes, tets, self.cond.youngs_modulus_mpa, NU)
        fixed = np.unique(np.concatenate([self.face_nodes(nodes4, edges, k) for k in self.cond.fixed_faces]))
        F = np.zeros(model.ndof)
        for k, force in zip(self.cond.load_faces, self.cond.forces):
            cand = self.face_nodes(nodes4, edges, k)
            if not len(cand):
                return dict(sf=None, reason="no_load_nodes")
            sp_, sa = self.load_samples[k]
            _, nn = cKDTree(nodes[cand]).query(sp_)
            w = np.bincount(nn, weights=sa, minlength=len(cand)) / sa.sum()
            for c in range(3):
                F[3 * cand + c] += w * float(force[c])
        if not len(fixed):
            return dict(sf=None, reason="no_fixed_nodes")
        fixed_dofs = (3 * fixed[:, None] + np.arange(3)).ravel()
        free = np.ones(model.ndof, bool)
        free[fixed_dofs] = False
        free_index = np.full(model.ndof, -1, np.int64)
        free_index[free] = np.arange(int(free.sum()))
        U = model.stiffness_free_upper(free_index).tocsr()
        U.sort_indices()
        t_asm = time.perf_counter() - t0
        import pypardiso
        solver = pypardiso.PyPardisoSolver(mtype=2)
        solver.set_iparm(1, 1)
        b = F[free]
        solver.set_phase(11)
        solver._call_pardiso(U, b)
        pardiso_mb = max(int(solver.iparm[14]), int(solver.iparm[15]) + int(solver.iparm[16])) / 1024
        use_amg = pardiso_mb > MAX_PARDISO_MB  # 2次四面体 60 万自由度で 8〜11 GB になった(段取り1)。共用の PC なので分解しない
        if use_amg:
            solver.free_memory(everything=True)
            if not allow_amg:
                return dict(sf=None, reason=f"pardiso {pardiso_mb:.0f} MB", dof=int(model.ndof))
        else:
            solver.set_phase(22)
            solver._call_pardiso(U, b)
            solver.set_phase(33)

        amg = {}

        def solve_amg(rhs):
            """tet10._amg_cg と同じ前処理(剛体モードを近零空間)で、階層は順問題と随伴で使い回す
            (毎回作り直すと dilution300 の 2 mm 段で1反復 5〜10 分かかった)。"""
            import pyamg
            if not amg:
                A = (U + U.T - sp.diags(U.diagonal())).tocsr()
                xyz = np.repeat(model.nodes, 3, axis=0)[free]
                comp = np.tile(np.arange(3), len(model.nodes))[free]
                Bm = np.zeros((A.shape[0], 6))
                for c in range(3):
                    Bm[comp == c, c] = 1.0
                x_, y_, z_ = xyz[:, 0], xyz[:, 1], xyz[:, 2]
                Bm[comp == 0, 3], Bm[comp == 1, 3] = -y_[comp == 0], x_[comp == 1]
                Bm[comp == 1, 4], Bm[comp == 2, 4] = -z_[comp == 1], y_[comp == 2]
                Bm[comp == 0, 5], Bm[comp == 2, 5] = z_[comp == 0], -x_[comp == 2]
                amg["ml"] = pyamg.smoothed_aggregation_solver(A, B=Bm, symmetry="symmetric",
                                                              strength=("symmetric", {"theta": 0.0}), max_coarse=2000)
            return amg["ml"].solve(rhs, tol=1e-9, accel="cg", maxiter=600)

        def solve_direct(rhs):
            x = solver._call_pardiso(U, rhs)
            for _ in range(4):
                r = rhs - tet10._sym_apply(U, x)
                if np.linalg.norm(r) <= 1e-10 * np.linalg.norm(rhs):
                    break
                x = x + solver._call_pardiso(U, r)
            return x

        solve = solve_amg if use_amg else solve_direct
        x = solve(b)
        resid = float(np.linalg.norm(tet10._sym_apply(U, x) - b) / max(np.linalg.norm(b), 1e-300))
        u = np.zeros(model.ndof)
        u[free] = x
        t_solve = time.perf_counter() - t0 - t_asm
        c, area, vm, elem = tet10.surface_stress(model, u)
        _e, mloc, tri = tet10.boundary_faces(model.tets)
        p = model.nodes[tri]
        n = np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0])
        n /= np.linalg.norm(n, axis=1, keepdims=True)
        side = np.einsum("ij,ij->i", n, model.nodes[model.tets[elem, :4]].mean(axis=1) - c)
        inward = n * np.sign(side)[:, None]
        member = ~self.excluded(c + OWNER_DEPTH_MM * inward)
        am, vmm = area[member], vm[member]
        s4 = tet10.top_area(vmm, am, TOP_AREA_MM2)
        out = dict(sf=float(self.cond.allowable_mpa / s4), top=float(s4), peak=float(vmm.max()),
                   tets=int(len(tets)), dof=int(model.ndof), surface_triangles=int(len(tri)),
                   volume=float(model.vol.sum()), residual=resid, pardiso_mb=round(pardiso_mb),
                   t_assemble=round(t_asm, 2), t_solve=round(t_solve, 2))
        o = np.argsort(vmm)[::-1]
        k4 = int(np.searchsorted(np.cumsum(am[o]), TOP_AREA_MM2))
        out["top4_triangles"] = int(k4 + 1)
        out["top4_at"] = c[member][o[0]].round(2).tolist()
        if pm:
            from bf import verify
            cm = c[member]
            use = vmm >= 0.4 * s4
            val = np.nan_to_num(verify._depth_one(model, u, cm, elem[member], use, PM_DEPTH), nan=0.0)
            spm = tet10.top_area(val, am, TOP_AREA_MM2)
            out["sf_pm"] = float(self.cond.allowable_mpa / spm)
        if adjoint:
            t1 = time.perf_counter()
            out["sens_tet"] = self._adjoint(model, u, elem[member], np.full((member.sum(), 4), 1 / 3.0), mloc[member],
                                            am, vmm, solve, free)
            out["tet_centroids"] = nodes4[np.asarray(tets4, np.int64)].mean(axis=1)
            out["t_adjoint"] = round(time.perf_counter() - t1, 2)
        if not use_amg:
            solver.free_memory(everything=True)
        out["solver"] = "amg_cg" if use_amg else "pardiso"
        out["seconds"] = round(time.perf_counter() - t0, 2)
        if keep_model:
            out["model"], out["u"], out["member"], out["centroids"], out["area"], out["vm"] = model, u, member, c, area, vm
        return out

    def _adjoint(self, model, u, el, L, mloc, a, vm, solve, free):
        """J = (Σ a_i vm_i^p)^(1/p)(部材域の境界三角形)。四面体ごとの g_e/V_e(g_e = −dJ/dρ_e、SIMP ρ=1)。
        levelset の core.adjoint_sensitivity(露出面の面中心の p ノルム)を三角形の実面積で重み付けたもの。"""
        L = L.copy()
        L[np.arange(len(el)), mloc] = 0.0
        vmax = float(vm.max())
        r = vm / vmax
        S = float(np.sum(a * r ** PNORM))
        dJ = a * r ** (PNORM - 1.0) * S ** (1.0 / PNORM - 1.0)  # dJ/dvm(J/vmax の微分、定数倍は無関係)
        g = np.zeros(model.ndof)
        D = model.D
        for s in range(0, len(el), 20000):
            sl = slice(s, s + 20000)
            B = model.B_at(el[sl], L[sl])                          # (n,6,30)
            ue = u[model.edof(el[sl])]
            t = np.einsum("ij,njk,nk->ni", D, B, ue)
            sxx, syy, szz, sxy, syz, szx = t.T
            vmc = np.maximum(np.sqrt(0.5 * ((sxx - syy) ** 2 + (syy - szz) ** 2 + (szz - sxx) ** 2)
                                     + 3 * (sxy ** 2 + syz ** 2 + szx ** 2)), 1e-12)
            dvm = np.stack([(2 * sxx - syy - szz), (2 * syy - szz - sxx), (2 * szz - sxx - syy),
                            6 * sxy, 6 * syz, 6 * szx], 1) / (2 * vmc[:, None])
            ge = np.einsum("ni,ij,njk->nk", dJ[sl, None] * dvm, D, B)  # (n,30)
            np.add.at(g, model.edof(el[sl]), ge)
        lam = np.zeros(model.ndof)
        lam[free] = solve(g[free])
        ne = len(model.tets)
        sens = np.empty(ne)
        for s in range(0, ne, 10000):
            idx = np.arange(s, min(ne, s + 10000))
            ke = np.zeros((len(idx), 30, 30))
            for q in range(4):
                B = model.B_at(idx, np.broadcast_to(tet10.GAUSS4[q], (len(idx), 4)))
                ke += 0.25 * model.vol[idx, None, None] * np.einsum("eki,kl,elj->eij", B, D, B, optimize=True)
            ed = model.edof(idx)
            sens[idx] = stress.PENAL * np.einsum("ei,eij,ej->e", lam[ed], ke, u[ed])
        return sens / model.vol

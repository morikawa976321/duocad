"""提出形を2次四面体で解き直し、採点と同じ除外域・面積規則の安全率を出す(定義は REPORT2.md 1章)。

    .venv/Scripts/python.exe -m bodyfit.verify <case> <mesh.npz> [--h0 2.0] [--levels 1.0,0.5] [--json out.json]

段階 0 は全体を辺 h0 で解く。段階 k は、前の段階で部材域の表面の値が σ4 の 0.6 倍以上だった所の周りに、間隔 s_k の
内部点を足して四面体化し直す(局所細分)。各段階の σ4 を出し、最後の段階の値を体に合わせた網目の値とする。
"""
from __future__ import annotations

import argparse
import ctypes
import json
import sys
import time
from pathlib import Path

import numpy as np
from scipy.spatial import cKDTree

REF = Path((__import__("pathlib").Path(__file__).resolve().parents[3].as_posix() + "/ref"))
sys.path.insert(0, str(REF))
import score  # noqa: E402  (ref/repo を sys.path に足す)
from duocad.topopt import anchor, finalize, stress  # noqa: E402

from . import tet10  # noqa: E402

NU = 0.3
TOP_AREA_MM2 = 4.0
FACE_TOL_MM = 0.03  # 作り直した面は元の面から 0.02 mm 以内(fTetWild の包絡線)
#: 除外域(探索格子のセル)を引くときは表面点を内側へこれだけずらした点で引く。採点は露出面を材料の側のボクセル(中心は面から
#: 0.667/2 mm 内側)のものとして扱うので、格子の面ちょうどに乗る保持体の面(例: z=12 の上面)が外側のセルに振られないように揃える。
OWNER_DEPTH_MM = 0.667 / 2
MAX_DOF = 1_600_000  # これを超える網目は解かない(1本 10GB の制限。実測: 89 万自由度でピーク 3.95〜6.6GB)
ROI_FRACTION = 0.8
QUALITY = 2.0
#: 補助の指標(結果を見た後に足した。REPORT2.md 4章): 表面から内側へこの深さ [mm] の2点の値を表面へ直線外挿する
HOTSPOT_DEPTHS = (0.25, 0.5)
REFINE_ON_PM = True  # 局所細分の対象に点法の値の上位も入れる
PM_DEPTH = 0.4  # 再開分の主の基準 C1(臨界距離の点法、REPORT2.md 9-2)
SURFACE_EDGE_FACTOR = 1.2  # 段階 s で、細かくする所の表面の三角形の辺をこの倍 × s 以下に割る  # TetGen の半径-辺比の上限(-q)
JUNCTION_MM = 0.3  # 上位 4mm² のうち、題材の面(保持ボディ)からこの距離以内にある面積を「入隅」として数える  # 次の段階で細かくする所: 部材域の表面で σ4 のこの倍以上  # これを超える網目は解かない(1プロセス 4GB の制限。2次四面体 50 万自由度で約 2.5GB)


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
    return int(pmc.PeakWorkingSetSize / 2 ** 20)


def sample_triangles(tris, spacing):
    """三角形 (m,3,3) を細分した小三角形の重心と面積。"""
    pts, areas = [], []
    for a, b, c in tris:
        n = max(1, int(np.ceil(max(np.linalg.norm(b - a), np.linalg.norm(c - b), np.linalg.norm(a - c)) / spacing)))
        i, j = np.meshgrid(np.arange(n), np.arange(n), indexing="ij")
        m = i + j < n
        i, j = i[m], j[m]
        # 上向きの小三角形の重心 (i+1/3, j+1/3)、下向き (i+2/3, j+2/3)(i+j<n-1 のみ)
        up = np.c_[i + 1 / 3, j + 1 / 3]
        dn_m = i + j < n - 1
        dn = np.c_[i[dn_m] + 2 / 3, j[dn_m] + 2 / 3]
        uv = np.vstack([up, dn]) / n
        pts.append(a + uv[:, :1] * (b - a) + uv[:, 1:] * (c - a))
        area = 0.5 * np.linalg.norm(np.cross(b - a, c - a))
        areas.append(np.full(len(uv), area / n ** 2))
    return np.vstack(pts), np.concatenate(areas)


class Case:
    def __init__(self, case, vertices, faces, simplify_mm=0.0, remesh_mm=0.0, finalized=False):
        self.case = case
        self.prob = score.load_case(case)
        cond, space = self.prob.prepared.conditions, self.prob.prepared.space
        self.cond, self.grid = cond, space.grid
        if finalized:  # 丸めた形(bodyfit.rounding)は finalize の後の形から作るので、もう一度かけない
            v, f = vertices, faces
        else:
            v, f = finalize.finalize(np.asarray(vertices, float), np.asarray(faces, np.int64),
                                     self.prob.keep_shapes, self.prob.exclude_shapes)
        self.v, self.f = np.asarray(v, float), np.asarray(f, np.int64)
        if simplify_mm > 0:  # 問い2だけで使う: 形の誤差 simplify_mm 以内で表面の三角形を間引く(manifold3d)
            import manifold3d as m3
            m = m3.Manifold(m3.Mesh(vert_properties=self.v.astype(np.float32), tri_verts=self.f.astype(np.uint32)))
            mesh = m.simplify(simplify_mm).to_mesh()
            self.v, self.f = np.asarray(mesh.vert_properties[:, :3], float), np.asarray(mesh.tri_verts, np.int64)
        self.volume_before = self.volume_after = None
        if remesh_mm > 0:
            self.v, self.f, self.volume_before, self.volume_after = remesh(self.v, self.f, remesh_mm)
        soup = space.soup
        self.soup_tris = soup.positions[soup.triangles]
        self.face_tris = {int(k): soup.positions[soup.triangles[soup.face_index == k]]
                          for k in list(cond.fixed_faces) + list(cond.load_faces)}
        ids = [anchor.face_node_ids(cond.table, k) for k in tuple(cond.fixed_faces) + tuple(cond.load_faces)]
        self.layer = stress.boundary_layer_cells(self.grid.shape, np.concatenate(ids))
        self.keep = (np.zeros(self.grid.shape, bool) if cond.keep_cells is None else np.asarray(cond.keep_cells, bool))
        tris = self.v[self.f]
        self.surf_pts, _ = sample_triangles(tris, 0.3) if len(tris) < 400000 else (tris.mean(axis=1), None)
        self.surf_tree = cKDTree(self.surf_pts)

    def close(self):
        self.prob.cleanup()

    def excluded(self, p):
        """点 p が採点の除外域(保持セル・境界層セル、探索格子)に入るか。"""
        o, h = np.asarray(self.grid.origin, float), float(self.grid.spacing)
        idx = np.floor((p - o) / h).astype(np.int64)
        shape = np.asarray(self.grid.shape)
        inside = np.all((idx >= 0) & (idx < shape), axis=1)
        out = np.zeros(len(p), bool)
        ii = idx[inside]
        out[inside] = (self.layer | self.keep)[ii[:, 0], ii[:, 1], ii[:, 2]]
        return out

    def internal_face_points(self, spacing):
        """拘束面・荷重面のうち材料の内部にある部分の上の点(節点を置くため)。"""
        out = []
        for k, tris in self.face_tris.items():
            p, _ = sample_triangles(tris, spacing / 4)
            _, first = np.unique(np.floor(p / spacing).astype(np.int64), axis=0, return_index=True)
            p = p[np.sort(first)]  # 間隔 spacing の升目に1点
            d, _ = self.surf_tree.query(p)
            p = p[d > 0.4 * spacing]
            if len(p):
                p = p[tet10.winding_number(p, self.v, self.f) > 0.5]
            out.append(p)
        return np.vstack(out) if out else np.zeros((0, 3))

    def refine_points(self, centers, spacing, radius, mesh4):
        """centers の周り radius 以内・材料の内部・表面から 0.4*spacing 以上離れた格子点。"""
        offs = np.arange(-radius, radius + 1e-9, spacing)
        g = np.stack(np.meshgrid(offs, offs, offs, indexing="ij"), -1).reshape(-1, 3)
        g = g[np.linalg.norm(g, axis=1) <= radius]
        keys = np.unique(np.round(centers / spacing).astype(np.int64), axis=0)
        cand = (keys[:, None, :] * spacing + g[None]).reshape(-1, 3)
        cand = np.unique(np.round(cand / spacing).astype(np.int64), axis=0) * spacing
        d, _ = self.surf_tree.query(cand)
        cand = cand[d > 0.4 * spacing]
        return cand[locate(cand, *mesh4)]

    def solve(self, h0, extra, surf=None):
        t0 = time.perf_counter()
        sv, sf_ = (self.v, self.f) if surf is None else surf
        try:
            nodes4, tets4 = tet10.tetrahedralize(sv, sf_, h0, extra_points=extra, minratio=QUALITY,
                                                 strict=getattr(self, "strict", False))
        except RuntimeError as error:
            return dict(h0=h0, skipped=f"tetgen: {error}"[:120]), None
        t_mesh = time.perf_counter() - t0
        nodes, tets = tet10.to_quadratic(nodes4, tets4)
        ndof = 3 * len(nodes)
        info = dict(tetgen=tet10.TETGEN_USED[-1], h0=h0, surface_triangles=int(len(sf_)), mesh_seconds=round(t_mesh, 1), extra_points=0 if extra is None else int(len(extra)), tets=int(len(tets)), dof=int(ndof))
        if ndof > MAX_DOF:
            info["skipped"] = "too_many_dof"
            return info, None
        model = tet10.Model(nodes, tets, self.cond.youngs_modulus_mpa, NU)
        fixed = []
        for k in self.cond.fixed_faces:
            fixed.append(self.nodes_on_face(nodes, k))
        fixed = np.unique(np.concatenate(fixed))
        F = np.zeros(model.ndof)
        for k, force in zip(self.cond.load_faces, self.cond.forces):
            cand = self.nodes_on_face(nodes, k)
            sp_, sa = sample_triangles(self.face_tris[int(k)], 0.2)
            _, nn = cKDTree(nodes[cand]).query(sp_)
            w = np.bincount(nn, weights=sa, minlength=len(cand)) / sa.sum()
            for c in range(3):
                F[3 * cand + c] += w * float(force[c])
        try:
            u = model.solve((3 * fixed[:, None] + np.arange(3)).ravel(), F)
        except MemoryError as error:
            info["skipped"] = f"memory: {error}"
            return info, None
        c, area, vm, elem = tet10.surface_stress(model, u)
        member = ~self.excluded(c + OWNER_DEPTH_MM * inward_normals(model, elem, c))
        cm, am, vmm = c[member], area[member], vm[member]
        s4 = tet10.top_area(vmm, am, TOP_AREA_MM2)
        s1 = tet10.top_area(vmm, am, 1.0)
        imax = int(np.argmax(vmm))
        o = np.argsort(vmm)[::-1]
        k4 = int(np.searchsorted(np.cumsum(am[o]), TOP_AREA_MM2))
        top = cm[o[:k4 + 1]]
        tt = o[:k4 + 1]
        near = tet10.distance_to_triangles(cm[tt], self.soup_tris) < JUNCTION_MM
        info["top4_junction_share"] = float(am[tt][near].sum() / am[tt].sum())
        info.update(fixed_nodes=int(len(fixed)), load_nodes=int(np.count_nonzero(F)), residual=model.relative_residual,
                    sigma4_mpa=s4, sigma1_mpa=s1, max_mpa=float(vmm[imax]), max_at=cm[imax].round(2).tolist(),
                    sf=float(self.cond.allowable_mpa / s4), top4_centroid=top.mean(axis=0).round(2).tolist(),
                    top4_spread_mm=float(np.linalg.norm(top - top.mean(axis=0), axis=1).max()),
                    top4_triangles=int(k4 + 1), top4_mean_tri_area=float(am[o[:k4 + 1]].mean()),
                    member_area_mm2=float(am.sum()), tip_compliance=float(F @ u),
                    seconds=round(time.perf_counter() - t0, 1), peak_mb=peak_mb())
        hs = hotspot(model, u, cm, elem[member], vmm >= 0.4 * s4)
        pm = np.nan_to_num(_depth_one(model, u, cm, elem[member], vmm >= 0.4 * s4, PM_DEPTH), nan=0.0)
        spm = tet10.top_area(pm, am, TOP_AREA_MM2)
        info.update(sigma4_pm_mpa=spm, sf_pm=float(self.cond.allowable_mpa / spm),
                    pm_max_at=cm[int(np.argmax(pm))].round(2).tolist())
        info.update(sigma4_hotspot_mpa=tet10.top_area(np.nan_to_num(hs["extrapolated"], nan=0.0), am, TOP_AREA_MM2),
                    sigma4_depth025_mpa=tet10.top_area(np.nan_to_num(hs["d0"], nan=0.0), am, TOP_AREA_MM2),
                    hotspot_unlocated=int(hs["unlocated"]))
        info["sf_hotspot"] = float(self.cond.allowable_mpa / info["sigma4_hotspot_mpa"])
        roi = cm[(vmm >= ROI_FRACTION * s4) | (pm >= ROI_FRACTION * spm)] if REFINE_ON_PM else cm[vmm >= ROI_FRACTION * s4]
        return info, dict(roi=roi, mesh4=(nodes4, tets4))

    def nodes_on_face(self, nodes, k):
        tris = self.face_tris[int(k)]
        lo, hi = tris.reshape(-1, 3).min(0) - FACE_TOL_MM, tris.reshape(-1, 3).max(0) + FACE_TOL_MM
        cand = np.flatnonzero(np.all((nodes >= lo) & (nodes <= hi), axis=1))
        d = tet10.distance_to_triangles(nodes[cand], tris)
        return cand[d < FACE_TOL_MM]


def remesh(v, f, target_mm, envelope_mm=0.02):
    """fTetWild(pytetwild)で四面体化し、その境界を作り直した表面として返す。元の面から envelope_mm 以内、自己交差なし。
    (pymeshlab の等方リメッシュは自己交差を作り、TetGen が受け付けなかった。) 戻り (v, f, 前の体積, 後の体積)。"""
    import manifold3d as m3
    import pytetwild
    vol = lambda vv, ff: m3.Manifold(m3.Mesh(vert_properties=np.asarray(vv, np.float32),
                                             tri_verts=np.asarray(ff, np.uint32))).volume()
    diag = float(np.linalg.norm(np.ptp(np.asarray(v, float), axis=0)))
    nodes, tets = pytetwild.tetrahedralize(np.asarray(v, float), np.asarray(f, np.int32), edge_length_abs=target_mm,
                                           epsilon=envelope_mm / diag, optimize=True, num_threads=3, quiet=True)
    nodes, tets = np.asarray(nodes, float), np.asarray(tets, np.int64)
    elem, m, tri = tet10.boundary_faces(tets)
    p = nodes[tri]
    n = np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0])
    opp = nodes[tets[elem, m]]
    flip = np.einsum("ni,ni->n", n, p.mean(axis=1) - opp) < 0
    tri[flip] = tri[flip][:, ::-1]
    used, inv = np.unique(tri.ravel(), return_inverse=True)
    v2, f2 = nodes[used], inv.reshape(-1, 3).astype(np.int64)
    return v2, f2, float(vol(v, f)), float(vol(v2, f2))


def inward_normals(model, elem, centroids):
    """表面三角形ごとの内向きの単位法線(所属要素の重心の側)。"""
    _, _, tri = tet10.boundary_faces(model.tets)
    p = model.nodes[tri]
    n = np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0])
    n /= np.linalg.norm(n, axis=1, keepdims=True)
    side = np.einsum("ij,ij->i", n, model.nodes[model.tets[elem, :4]].mean(axis=1) - centroids)
    return n * np.sign(side)[:, None]


def depth_values(model, u, centroids, elem, use, depths):
    """表面三角形の内側 depths [mm] の点の von Mises(use の外は nan)。戻り {深さ: 値}。"""
    return {d: _depth_one(model, u, centroids, elem, use, d) for d in depths}


def _depth_one(model, u, centroids, elem, use, depth):
    global HOTSPOT_DEPTHS
    keep = HOTSPOT_DEPTHS
    try:
        HOTSPOT_DEPTHS = (depth, 2 * depth)
        return hotspot(model, u, centroids, elem, use)["d0"]
    finally:
        HOTSPOT_DEPTHS = keep


def hotspot(model, u, centroids, elem, use):
    """表面三角形(重心 centroids、所属要素 elem)の内側 HOTSPOT_DEPTHS の点の von Mises と、表面への直線外挿。use の外は nan。"""
    nodes4, tets4 = model.nodes, model.tets[:, :4]
    tc = nodes4[tets4].mean(axis=1)
    tree = cKDTree(tc)
    idx = np.flatnonzero(use)
    vals = []
    unlocated = 0
    # 内向きの法線: 所属要素の重心へ向かう成分を、面の法線に射影して決める
    x = nodes4[tets4[elem[idx]]]
    cen = centroids[idx]
    to_in = x.mean(axis=1) - cen
    # 面の法線は要素の4頂点のうち面に無い1点の反対向き。面の3点は重心から遠くない3頂点
    d_cen = np.linalg.norm(x - cen[:, None, :], axis=2)
    opp = np.argmax(np.abs(np.einsum("nki,ni->nk", x - cen[:, None, :], to_in)), axis=1)
    fv = np.array([[j for j in range(4) if j != k] for k in range(4)])[opp]
    p0, p1, p2 = (x[np.arange(len(idx)), fv[:, j]] for j in range(3))
    n = np.cross(p1 - p0, p2 - p0)
    n /= np.linalg.norm(n, axis=1, keepdims=True)
    n *= np.sign(np.einsum("ni,ni->n", n, to_in))[:, None]
    del d_cen
    for depth in HOTSPOT_DEPTHS:
        q = cen + depth * n
        _, nn = tree.query(q, k=16)
        found = np.full(len(q), -1)
        lam_f = np.zeros((len(q), 4))
        for j in range(nn.shape[1]):
            t = nodes4[tets4[nn[:, j]]]
            J = np.stack([t[:, 1] - t[:, 0], t[:, 2] - t[:, 0], t[:, 3] - t[:, 0]], axis=2)
            lam = np.linalg.solve(J, (q - t[:, 0])[..., None])[..., 0]
            ok = (found < 0) & np.all(lam >= -1e-7, axis=1) & (lam.sum(axis=1) <= 1 + 1e-7)
            found[ok] = nn[ok, j]
            lam_f[ok] = np.c_[1 - lam[ok].sum(axis=1), lam[ok]]
        v = np.full(len(q), np.nan)
        g = found >= 0
        unlocated += int((~g).sum())
        if g.any():
            v[g] = tet10.von_mises(model.stress_at(found[g], lam_f[g], u))
        vals.append(v)
    full = lambda a: np.where(use, 0.0, np.nan) if a is None else _scatter(a, idx, len(use))
    d0, d1 = vals
    ext = 2 * d0 - d1 if HOTSPOT_DEPTHS[1] == 2 * HOTSPOT_DEPTHS[0] else None
    return dict(d0=_scatter(d0, idx, len(use)), extrapolated=_scatter(ext, idx, len(use)), unlocated=unlocated)


def _scatter(a, idx, n):
    out = np.full(n, np.nan)
    out[idx] = a
    return out


def locate(points, nodes4, tets4):
    """points のうち四面体網の内部にあるもの(bool)。"""
    cen = nodes4[tets4].mean(axis=1)
    _, nn = cKDTree(cen).query(points, k=12)
    ok = np.zeros(len(points), bool)
    x = nodes4[tets4]
    for j in range(nn.shape[1]):
        t = x[nn[:, j]]
        J = np.stack([t[:, 1] - t[:, 0], t[:, 2] - t[:, 0], t[:, 3] - t[:, 0]], axis=2)
        lam = np.linalg.solve(J, (points - t[:, 0])[..., None])[..., 0]
        inside = np.all(lam >= -1e-9, axis=1) & (lam.sum(axis=1) <= 1 + 1e-9)
        ok |= inside
    return ok


def run(case, vertices, faces, h0=3.0, levels=(1.0, 0.5, 0.25), radius_factor=4.0, log=print, simplify_mm=0.0,
        remesh_mm=0.0, strict=False, finalized=False):
    c = Case(case, vertices, faces, simplify_mm, remesh_mm, finalized)
    c.strict = strict
    try:
        face_pts = c.internal_face_points(1.0)
        out = dict(case=case, volume_mm3=c.volume_after, volume_before_remesh_mm3=c.volume_before, internal_face_points=int(len(face_pts)), levels=[])
        info, state = c.solve(h0, face_pts)
        info["spacing"] = h0
        out["levels"].append(info)
        log(json.dumps({k: info.get(k) for k in ("spacing", "tets", "dof", "sigma4_mpa", "sf", "sf_pm", "residual", "tetgen", "seconds", "peak_mb", "skipped")}))
        extra_all = [face_pts]
        surf = (c.v, c.f)
        for s in levels:
            if state is None:
                break
            radius = max(1.0, radius_factor * s)
            pts = c.refine_points(state["roi"], s, radius, state["mesh4"])
            extra_all.append(pts)
            surf = tet10.refine_surface(*surf, state["roi"], radius, SURFACE_EDGE_FACTOR * s)
            info, state = c.solve(h0, np.vstack(extra_all), surf)
            info["spacing"] = s
            out["levels"].append(info)
            log(json.dumps({k: info.get(k) for k in ("spacing", "tets", "dof", "sigma4_mpa", "sf", "max_mpa", "top4_mean_tri_area", "top4_junction_share", "sigma4_hotspot_mpa", "sf_pm", "pm_max_at", "residual", "tetgen", "dof", "seconds", "peak_mb", "skipped")}))
        done = [x for x in out["levels"] if "sf" in x]
        out["sf"] = done[-1]["sf"] if done else None
        out["sigma4_mpa"] = done[-1]["sigma4_mpa"] if done else None
        if len(done) >= 2:
            out["sigma4_change_last"] = done[-1]["sigma4_mpa"] / done[-2]["sigma4_mpa"] - 1
        return out
    finally:
        c.close()


def main():
    global MAX_DOF
    ap = argparse.ArgumentParser()
    ap.add_argument("case", choices=sorted(score.CASES))
    ap.add_argument("mesh")
    ap.add_argument("--h0", type=float, default=3.0)
    ap.add_argument("--levels", default="1.0,0.5")
    ap.add_argument("--json")
    ap.add_argument("--remesh", type=float, default=0.0, help="等方リメッシュの目標の辺 [mm](0 で作り直さない)")
    ap.add_argument("--strict", action="store_true", help="品質の条件を外した四面体化に落とさない")
    ap.add_argument("--finalized", action="store_true", help="入力を finalize の後の形として扱う(丸めた形)")
    ap.add_argument("--max-dof", type=int, default=MAX_DOF)
    a = ap.parse_args()
    MAX_DOF = a.max_dof
    d = np.load(a.mesh)
    levels = tuple(float(x) for x in a.levels.split(",") if x)
    out = run(a.case, d["vertices"], d["faces"], a.h0, levels, remesh_mm=a.remesh, strict=a.strict,
              finalized=a.finalized)
    out["mesh"] = str(a.mesh)
    text = json.dumps(out, ensure_ascii=False, indent=1, default=float)
    if a.json:
        Path(a.json).parent.mkdir(parents=True, exist_ok=True)
        Path(a.json).write_text(text, encoding="utf-8")
    print(json.dumps({k: out[k] for k in ("case", "sf", "sigma4_mpa", "internal_face_points")}, default=float))


if __name__ == "__main__":
    main()

"""設計空間の四面体メッシュ: TetGen で切る・材料の周りだけ切り出す・1:8 に細分する。"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import tetgen
import scipy.sparse as sp
from scipy.sparse.csgraph import connected_components
from scipy.spatial import ConvexHull, cKDTree

from . import geom

#: 条件面(固定面・荷重面)の外側に材料を置かない深さ [mm]。採点は条件面を材料で覆っても通すが、ボルト穴を埋めたり
#: 荷重の取り付け面を塞いだりする形は使えないので、自分で空けておく(置いた値。REPORT.md 参照)。
CONDITION_CLEARANCE_MM = 4.0
def _face_kind(tr):
    """平面なら ('plane', 外向き法線, 面上の点)、円筒の穴なら ('hole', 軸, 中心, 半径, 軸方向の範囲)。"""
    n = np.cross(tr[:, 1] - tr[:, 0], tr[:, 2] - tr[:, 0])
    area = np.linalg.norm(n, axis=1)
    n = n / area[:, None]
    N = (n * area[:, None]).T @ n
    w, V = np.linalg.eigh(N)
    if w[1] < 1e-3 * w[2]:
        return ('plane', (n * area[:, None]).sum(0) / np.linalg.norm((n * area[:, None]).sum(0)), tr[0, 0])
    axis = V[:, 0]
    P = tr.reshape(-1, 3)
    t = P @ axis
    Q = P - t[:, None] * axis
    center = Q.mean(0)
    radius = float(np.linalg.norm(Q - center, axis=1).mean())
    return ('hole', axis, center, radius, (float(t.min()), float(t.max())))


def condition_void(case, P, *, walls=True):
    """条件面の前で材料を置かない点 (n,) bool。保持ボディの内側の判定は呼び出し側で除く。
    平面の固定面は壁への取り付け面とみなし、面の向こう側の半空間と壁から WALL_GAP_MM 以内を空ける(walls=True)。
    平面の荷重面は面の前 CONDITION_CLEARANCE_MM の角柱。穴の固定面は穴の中を軸方向に設計空間の端まで貫いて空ける
    (ピン・ボルトが通る)。座面の円柱も空けると、その縁と保持ブロックの面の入隅に採点の応力が集中し、体積を足しても
    安全率が上がらなかった(REPORT.md)。"""
    P = np.asarray(P, float)
    void = np.zeros(len(P), bool)
    for fid in case.fixed_faces + case.load_faces:
        tr = case.face_tris(fid)
        kind = _face_kind(tr)
        if kind[0] == 'plane':
            _, nrm, p0 = kind
            if walls and fid in case.fixed_faces:
                void |= (P - p0) @ nrm > -WALL_GAP_MM
                if WALL_SLAB:
                    # 壁付けの保持ボディには、壁と反対の面(内側の面)からしか材料を付けない
                    body = case.bodies()[case.body_of_face(fid)].reshape(-1, 3)
                    void |= P @ nrm > (body @ nrm).min() + 1e-6
            else:
                nn = np.repeat(nrm[None], len(tr), 0)
                void |= geom.in_prisms(P, tr, nn, CONDITION_CLEARANCE_MM)
        else:
            _, axis, center, radius, (t0, t1) = kind
            t = P @ axis
            r = np.linalg.norm(P - t[:, None] * axis - center, axis=1)
            void |= r < radius - 1e-6
            outside = (t < t0 - 1e-6) | (t > t1 + 1e-6)
            if SEAT_RATIO > 0:
                void |= outside & (r < SEAT_RATIO * radius)
            elif SEAT_RATIO < 0:
                # 穴を持つ保持ボディの軸方向の投影(外接する長方形)を上下とも空ける: 部材は側面にしか付かない
                body = case.bodies()[case.body_of_face(fid)].reshape(-1, 3)
                e1 = np.cross(axis, [1.0, 0, 0] if abs(axis[0]) < 0.8 else [0, 1.0, 0])
                e1 /= np.linalg.norm(e1)
                e2 = np.cross(axis, e1)
                inside = np.ones(len(P), bool)
                for e in (e1, e2):
                    lo, hi = (body @ e).min(), (body @ e).max()
                    inside &= (P @ e > lo + 1e-6) & (P @ e < hi - 1e-6)
                void |= outside & inside
    return void


#: 平面の固定面(壁)から、保持ボディ以外の材料を離す距離 [mm]。2mm にすると path3000 の安全率が 1.58→0.93 に下がったので 0。
#: (壁の面まで届いた材料は採点では固定されず固定面の縁の集中の隣に来るが、離すと段差の所へ集中が移る。REPORT.md)
WALL_GAP_MM = 0.0
#: True なら、壁付けの保持ボディの壁と反対の面より壁側に材料を置かない(search の --wall-slab)。壁の際・ブロックの上面に
#: 付いた材料が固定面の縁の集中を拾うのを避ける(dilution で穴を持つブロックの上下を空けると効いたのと同じ考え)。
WALL_SLAB = False
#: 穴の外の軸方向に空ける座面の円柱の半径 = 穴の半径 × この値(0 で空けない、負なら保持ボディの投影を全部空ける)。
#: search の --seat で変える。
SEAT_RATIO = 0.0


@dataclass
class TetMesh:
    nodes: np.ndarray     # (n,3)
    tets: np.ndarray      # (e,4)
    keep: np.ndarray      # (e,) 保持ボディの内側(材料1で固定)
    void: np.ndarray      # (e,) 条件面の前(材料0で固定)

    @property
    def centroids(self):
        return self.nodes[self.tets].mean(axis=1)

    @property
    def design(self):
        return ~self.keep & ~self.void


def domain_surface(case, directions=160):
    """凸包を余白ぶん膨らませた面(採点の設計空間の境界)の内接多面体。凸包の頂点 + 球面上の点の凸包で作る。"""
    k = np.arange(directions) + 0.5
    phi = np.arccos(1 - 2 * k / directions)
    theta = np.pi * (1 + 5 ** 0.5) * k
    S = np.stack([np.cos(theta) * np.sin(phi), np.sin(theta) * np.sin(phi), np.cos(phi)], 1)
    P = np.unique(np.round(case.hull_tris.reshape(-1, 3), 9), axis=0)
    pts = (P[:, None, :] + case.margin * S[None]).reshape(-1, 3)
    hull = ConvexHull(pts)
    used = np.unique(hull.simplices)
    remap = -np.ones(len(pts), int)
    remap[used] = np.arange(len(used))
    return pts[used], remap[hull.simplices]


def classify(case, nodes, tets):
    c = nodes[tets].mean(axis=1)
    keep = np.abs(geom.winding_number(c, case.keep_tris)) > 0.5
    return keep, condition_void(case, c) & ~keep


def build(case, edge_mm=3.0):
    dv, df = domain_surface(case)
    kv = case.keep_tris.reshape(-1, 3)
    kv_u, inv = np.unique(np.round(kv, 9), axis=0, return_inverse=True)
    kf = inv.reshape(-1, 3)
    V = np.vstack([dv, kv_u])
    F = np.vstack([df, kf + len(dv)])
    maxvol = edge_mm ** 3 / (6 * np.sqrt(2))
    nodes, tets, *_ = tetgen.TetGen(V, F).tetrahedralize(switches=f'pq1.5a{maxvol:.5f}Q')
    tets = np.asarray(tets, np.int64)
    keep, void = classify(case, nodes, tets)
    return TetMesh(np.asarray(nodes, float), tets, keep, void)


def crop(mesh: TetMesh, select: np.ndarray) -> TetMesh:
    """要素 select だけを残し、使われる節点に番号を振り直す。"""
    tets = mesh.tets[select]
    used = np.unique(tets)
    remap = -np.ones(len(mesh.nodes), np.int64)
    remap[used] = np.arange(len(used))
    return TetMesh(mesh.nodes[used], remap[tets], mesh.keep[select], mesh.void[select])


def grow(mesh: TetMesh, seed: np.ndarray, layers: int) -> np.ndarray:
    """節点を共有する要素へ layers 回広げる。"""
    sel = seed.copy()
    for _ in range(layers):
        on = np.zeros(len(mesh.nodes), bool)
        on[mesh.tets[sel].ravel()] = True
        sel = on[mesh.tets].any(axis=1)
    return sel


def refine(case, mesh: TetMesh) -> TetMesh:
    """全要素を 1:8 に細分(赤細分。内部の八面体は最短の対角線で 4 つに切る)。"""
    t = mesh.tets
    n = len(mesh.nodes)
    pairs = [(0, 1), (0, 2), (0, 3), (1, 2), (1, 3), (2, 3)]
    E = np.stack([np.sort(t[:, [a, b]], axis=1) for a, b in pairs], axis=1)  # (e,6,2)
    key = E[..., 0] * n + E[..., 1]
    uk, inv = np.unique(key.ravel(), return_inverse=True)
    mids = 0.5 * (mesh.nodes[uk // n] + mesh.nodes[uk % n])
    nodes = np.vstack([mesh.nodes, mids])
    m = (inv.reshape(-1, 6) + n)
    m01, m02, m03, m12, m13, m23 = (m[:, i] for i in range(6))
    v0, v1, v2, v3 = (t[:, i] for i in range(4))
    out = [np.stack(x, 1) for x in ((v0, m01, m02, m03), (m01, v1, m12, m13), (m02, m12, v2, m23), (m03, m13, m23, v3))]
    diag = np.stack([np.linalg.norm(nodes[a] - nodes[b], axis=1) for a, b in ((m01, m23), (m02, m13), (m03, m12))], 1)
    choice = diag.argmin(axis=1)
    options = [((m01, m23), (m02, m03, m13, m12)), ((m02, m13), (m01, m03, m23, m12)), ((m03, m12), (m01, m02, m23, m13))]
    inner = np.zeros((len(t), 4, 4), np.int64)
    for k, ((p, q), ring) in enumerate(options):
        sel = choice == k
        for j in range(4):
            a, b = ring[j], ring[(j + 1) % 4]
            inner[sel, j] = np.stack([p[sel], q[sel], a[sel], b[sel]], 1)
    tets = np.concatenate([np.stack(out, 1), inner], axis=1).reshape(-1, 4)
    keep = np.repeat(mesh.keep, 8)
    _, void = classify(case, nodes, tets)
    return TetMesh(nodes, tets, keep, void & ~keep)


def nodes_on_face(case, nodes, face_id, tol=1e-6):
    return geom.distance_to_triangles(nodes, case.face_tris(face_id)) < tol


def solid_components(mesh, solid):
    """節点を共有する要素どうしをつないだ連結成分の番号 (e,)。solid でない要素は -1。"""
    e = np.flatnonzero(solid)
    inc = sp.csr_matrix((np.ones(4 * len(e)), (np.repeat(np.arange(len(e)), 4), mesh.tets[e].ravel())),
                        shape=(len(e), len(mesh.nodes)))
    _, lab = connected_components(inc @ inc.T, directed=False)
    out = -np.ones(len(mesh.tets), np.int64)
    out[e] = lab
    return out


def bridge_segments(case, mesh, rho):
    """材料(rho>0.5)と保持ボディでつながらない保持ボディを、荷重ボディを含む塊へつなぐ線分 [(p, q)]。
    コンプライアンス最小は近い支持だけを使い、遠い支持ボディを孤立させる(採点の単一ソリッドに落ちる)。"""
    solid = (rho > 0.5) | mesh.keep
    lab = solid_components(mesh, solid)
    c = mesh.centroids
    kidx = np.flatnonzero(mesh.keep)
    body_elems = {b: kidx[np.abs(geom.winding_number(c[kidx], tr)) > 0.5] for b, tr in case.bodies().items()}
    load_body = case.body_of_face(case.load_faces[0])
    main = set(np.unique(lab[body_elems[load_body]]).tolist())
    segs = []
    for b, el in body_elems.items():
        if len(el) == 0 or set(np.unique(lab[el]).tolist()) & main:
            continue
        Q = np.flatnonzero(np.isin(lab, list(main)))
        tree = cKDTree(c[Q])
        d, j = tree.query(c[el])
        k = int(np.argmin(d))
        segs.append((c[el[k]], c[Q[j[k]]]))
        main |= set(np.unique(lab[el]).tolist())
    return segs


def near_segments(P, segs, radius):
    hit = np.zeros(len(P), bool)
    for p, q in segs:
        d = q - p
        t = np.clip((P - p) @ d / max(d @ d, 1e-12), 0, 1)
        hit |= np.linalg.norm(P - (p + t[:, None] * d), axis=1) < radius
    return hit

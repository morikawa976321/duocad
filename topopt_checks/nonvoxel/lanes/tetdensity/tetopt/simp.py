"""四面体上の SIMP(コンプライアンス最小・体積制約、PDE フィルタ + Heaviside 射影、OC 更新)。"""
from __future__ import annotations

import time

import numpy as np
from scipy.spatial import cKDTree

from . import fem, tetmesh

E_MIN = 1e-6
NU = 0.3


def face_load(case, mesh, face_ids, vectors):
    """面ごとの合力 vectors を、その面の上の等分布の表面力として節点へ配る (ndof,)。"""
    n = len(mesh.nodes)
    faces_all = np.sort(np.concatenate([mesh.tets[:, [0, 1, 2]], mesh.tets[:, [0, 1, 3]],
                                        mesh.tets[:, [0, 2, 3]], mesh.tets[:, [1, 2, 3]]]), axis=1)
    F = np.zeros(3 * n)
    for fid, vec in zip(face_ids, vectors):
        on = tetmesh.nodes_on_face(case, mesh.nodes, fid)
        f = np.unique(faces_all[on[faces_all].all(axis=1)], axis=0)
        X = mesh.nodes[f]
        area = 0.5 * np.linalg.norm(np.cross(X[:, 1] - X[:, 0], X[:, 2] - X[:, 0]), axis=1)
        w = np.zeros(n)
        np.add.at(w, f.ravel(), np.repeat(area / 3, 3))
        w /= area.sum()
        for k in range(3):
            F[k::3] += w * vec[k]
    return F


def load_vectors(case, mesh, extra_dirs=()):
    """主荷重と、extra_dirs((角度[deg], 倒す向き) の組)だけ倒した荷重。戻り値 (ndof, 1+len(extra_dirs))。"""
    cols = [face_load(case, mesh, case.load_faces, case.forces)]
    for ang, axis in extra_dirs:
        vecs = []
        for v in case.forces:
            mag = np.linalg.norm(v)
            u = v / mag
            a = np.asarray(axis, float) - (np.asarray(axis, float) @ u) * u
            a /= np.linalg.norm(a)
            t = np.radians(ang)
            vecs.append(mag * (np.cos(t) * u + np.sin(t) * a))
        cols.append(face_load(case, mesh, case.load_faces, vecs))
    return np.stack(cols, 1)


def fixed_nodes(case, mesh):
    on = np.zeros(len(mesh.nodes), bool)
    for fid in case.fixed_faces:
        on |= tetmesh.nodes_on_face(case, mesh.nodes, fid)
    return on


def project(rt, beta, eta=0.5):
    if beta <= 0:
        return rt, np.ones_like(rt)
    d = np.tanh(beta * eta) + np.tanh(beta * (1 - eta))
    rb = (np.tanh(beta * eta) + np.tanh(beta * (rt - eta))) / d
    return rb, beta * (1 - np.tanh(beta * (rt - eta)) ** 2) / d


def optimize(case, mesh, v_target, *, x0=None, radius=4.0, iters=60, betas=((0, 1), (20, 2), (32, 4), (44, 8), (54, 16)),
             p=3.0, move=0.15, weights=None, extra_dirs=(), eta_e=0.5, stress_k=0.0, stress_beta=8.0, log=print):
    """剛性は侵食した形(しきい値 eta_e)で、体積は中間の形(0.5)で数える。eta_e>0.5 で細い部材が残りにくい。
    stress_k>0 なら、β が stress_beta 以上の反復で、材料のある要素のひずみエネルギー感度に (σ/σ平均)^k(1〜10 で切る)を
    掛けて応力の高い所へ材料を寄せる(応力の p-ノルム最小化の近似。随伴を省いた発見的な重み)。"""
    t0 = time.perf_counter()
    fixed = fixed_nodes(case, mesh)
    F = load_vectors(case, mesh, extra_dirs)
    w = np.ones(F.shape[1]) if weights is None else np.asarray(weights, float)
    el = fem.Elastic(mesh.nodes, mesh.tets, case.youngs_mpa, NU, fixed)
    flt = fem.Helmholtz(mesh.nodes, mesh.tets, radius)
    d = mesh.design
    vol = el.vol
    x = np.zeros(len(mesh.tets))
    x[mesh.keep] = 1.0
    x[d] = v_target / vol[d].sum() if x0 is None else x0[d]
    log(f'  mesh nodes={len(mesh.nodes)} tets={len(mesh.tets)} design={d.sum()} fixed={fixed.sum()} '
        f'setup {time.perf_counter() - t0:.1f}s')
    bc_nodes = np.flatnonzero(fixed | (np.abs(F[0::3, 0]) + np.abs(F[1::3, 0]) + np.abs(F[2::3, 0]) > 0))
    near_bc = cKDTree(mesh.nodes[bc_nodes]).query(mesh.centroids)[0] < 2.0
    hist = []
    beta_sched = dict(betas)
    beta = betas[0][1]
    for it in range(iters):
        beta = beta_sched.get(it, beta)
        rt = flt.forward(x)
        rb, drb = project(rt, beta)
        re, dre = project(rt, beta, eta_e)
        rb[mesh.keep], rb[mesh.void] = 1.0, 0.0
        re[mesh.keep], re[mesh.void] = 1.0, 0.0
        Ee = E_MIN + re ** p * (1 - E_MIN)
        U = el.solve(Ee, F)
        ce = el.energy(U) @ w
        if stress_k > 0 and beta >= stress_beta:
            vm = el.von_mises(U[:, 0])
            solid = (re > 0.5) & d & ~near_bc
            ref = np.average(vm[solid], weights=vol[solid])
            wgt = np.ones_like(ce)
            wgt[solid] = np.clip(vm[solid] / ref, 1.0, 10.0) ** stress_k
            ce = ce * wgt
        c = float(Ee @ ce)
        dc = -p * re ** (p - 1) * (1 - E_MIN) * ce * dre
        dv = vol * drb
        dc[~d], dv[~d] = 0.0, 0.0
        gc, gv = flt.backward(dc), flt.backward(dv)
        V = float(vol[d] @ rb[d])
        gc, gv = np.minimum(gc[d], 0.0), np.maximum(gv[d], 1e-12)
        xd = x[d]
        lo, hi = np.maximum(0, xd - move), np.minimum(1, xd + move)
        l1, l2 = 1e-12, 1e12
        while l2 / l1 > 1 + 1e-6:
            lm = np.sqrt(l1 * l2)
            xn = np.clip(xd * np.sqrt(-gc / (gv * lm)), lo, hi)
            if V + gv @ (xn - xd) > v_target:
                l1 = lm
            else:
                l2 = lm
        change = float(np.abs(xn - xd).max())
        x[d] = xn
        gray = float(vol[d] @ (4 * rb[d] * (1 - rb[d])) / max(V, 1e-9))
        hist.append(dict(it=it, c=c, V=V, beta=beta, change=change, gray=gray))
        if it % 5 == 0 or it == iters - 1:
            log(f'  it {it:3d} beta {beta:4.1f} C {c:10.2f} V {V:9.1f} gray {gray:.3f} ch {change:.3f} '
                f't {time.perf_counter() - t0:.0f}s')
    rt = flt.forward(x)
    rb, _ = project(rt, beta)
    rb[mesh.keep], rb[mesh.void] = 1.0, 0.0
    return dict(x=x, rho=rb, hist=hist, el=el, F=F)

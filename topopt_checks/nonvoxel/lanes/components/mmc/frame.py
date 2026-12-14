"""部品配置の代理モデル: 丸棒を 3D 骨組み(Euler–Bernoulli 梁、剛節)として解き、
節点の位置と棒の半径を SLSQP で動かして体積を最小にする。

細格子の採点(common.strength)との食い違いは、棒ごとの係数 k(細格子の値 / 骨組みの値)で補正する。
保持ボディは剛体として扱う: 固定側の保持に埋めた端は全自由度を固定、荷重側の保持に埋めた端は
荷重点の主節点へ剛な梁でつなぐ。
"""
from __future__ import annotations

import numpy as np
from scipy.interpolate import RegularGridInterpolator
from scipy.optimize import minimize

from geom import Layout

E_MOD = 2000.0
NU = 0.35
RIGID_R = 14.0


def beam_k_local(L, r):
    A = np.pi * r * r
    I = np.pi * r ** 4 / 4
    J = 2 * I
    G = E_MOD / (2 * (1 + NU))
    n = len(L)
    k = np.zeros((n, 12, 12))
    ea = E_MOD * A / L
    gj = G * J / L
    a = 12 * E_MOD * I / L ** 3
    b = 6 * E_MOD * I / L ** 2
    c = 4 * E_MOD * I / L
    d = 2 * E_MOD * I / L
    k[:, 0, 0] = k[:, 6, 6] = ea; k[:, 0, 6] = k[:, 6, 0] = -ea
    k[:, 3, 3] = k[:, 9, 9] = gj; k[:, 3, 9] = k[:, 9, 3] = -gj
    # 曲げ v-θz (1,5,7,11)
    for (p, q, s) in ((1, 5, 1), (2, 4, -1)):
        P, Q, P2, Q2 = p, q, p + 6, q + 6
        k[:, P, P] = k[:, P2, P2] = a; k[:, P, P2] = k[:, P2, P] = -a
        k[:, P, Q] = k[:, Q, P] = s * b; k[:, P, Q2] = k[:, Q2, P] = s * b
        k[:, P2, Q] = k[:, Q, P2] = -s * b; k[:, P2, Q2] = k[:, Q2, P2] = -s * b
        k[:, Q, Q] = k[:, Q2, Q2] = c; k[:, Q, Q2] = k[:, Q2, Q] = d
    return k


def rotations(d):
    """各要素の局所座標(x=材軸)への回転 (n,3,3)。"""
    nrm = np.linalg.norm(d, axis=1, keepdims=True)
    ex = np.where(nrm > 1e-9, d / np.maximum(nrm, 1e-12), np.array([[1.0, 0, 0]]))
    ref = np.where(np.abs(ex[:, 2:3]) < 0.9, np.array([[0, 0, 1.0]]), np.array([[1.0, 0, 0]]))
    ey = np.cross(ref, ex); ey /= np.linalg.norm(ey, axis=1, keepdims=True)
    ez = np.cross(ex, ey)
    return np.stack([ex, ey, ez], 1)


class FrameProblem:
    """bodies: [(name, lo, hi, role)] role は 'fixed' か 'load'。load_point, forces: 荷重点と荷重ケース (m,3)。"""

    def __init__(self, bodies, load_point, forces, allowed_sdf=None, faces=()):
        self.bodies = bodies
        # 固定側の保持の「付け根の断面」: 固定ボディに入る反力を断面の重心まわりに集め、矩形断面の応力にする。
        # dict(body=, c=(x,y,z), axis=法線の軸, b=, h=, region=((lo),(hi)))。棒の後ろに仮想の棒として並べる
        self.faces = list(faces)
        self.load_point = np.asarray(load_point, float)
        self.forces = np.atleast_2d(np.asarray(forces, float))
        self.allowed_sdf = allowed_sdf   # RegularGridInterpolator: 負が置いてよい側、mm

    def body_of(self, p):
        for k, body in enumerate(self.bodies):
            lo, hi, role = body[1], body[2], body[3]
            if np.all(p >= np.asarray(lo) - 1e-6) and np.all(p <= np.asarray(hi) + 1e-6):
                return k, role
        return -1, None

    def solve(self, nodes, bars, radii):
        """各荷重ケースの、棒ごとの両端の von Mises (m, nbar, 2) を返す。不安定なら None。"""
        nodes = np.asarray(nodes, float)
        n = len(nodes)
        roles = [self.body_of(p)[1] for p in nodes]
        el_i = [b[0] for b in bars]; el_j = [b[1] for b in bars]; el_r = list(radii)
        master = n
        for v, role in enumerate(roles):
            if role == "load":
                el_i.append(v); el_j.append(master); el_r.append(RIGID_R)
        X = np.vstack([nodes, self.load_point])
        el_i, el_j, el_r = np.array(el_i), np.array(el_j), np.array(el_r, float)
        d = X[el_j] - X[el_i]
        L = np.maximum(np.linalg.norm(d, axis=1), np.where(np.arange(len(d)) < len(bars), 1e-3, 1.0))
        R = rotations(d)
        T = np.zeros((len(L), 12, 12))
        for blk in range(4):
            T[:, 3 * blk:3 * blk + 3, 3 * blk:3 * blk + 3] = R
        kl = beam_k_local(L, el_r)
        kg = np.einsum("eji,ejk,ekl->eil", T, kl, T)
        ndof = 6 * (n + 1)
        dofs = np.concatenate([6 * el_i[:, None] + np.arange(6), 6 * el_j[:, None] + np.arange(6)], 1)
        rows = np.broadcast_to(dofs[:, :, None], kg.shape).ravel()
        cols = np.broadcast_to(dofs[:, None, :], kg.shape).ravel()
        K = np.bincount(rows * ndof + cols, weights=kg.ravel(), minlength=ndof * ndof).reshape(ndof, ndof)
        fixed = np.zeros(ndof, bool)
        for v, role in enumerate(roles):
            if role == "fixed":
                fixed[6 * v:6 * v + 6] = True
        used = np.zeros(n + 1, bool); used[el_i] = True; used[el_j] = True
        for v in np.where(~used)[0]:
            fixed[6 * v:6 * v + 6] = True
        free = ~fixed
        F = np.zeros((len(self.forces), ndof))
        F[:, 6 * master:6 * master + 3] = self.forces
        Kff = K[np.ix_(free, free)]
        try:
            dg = np.sqrt(np.diag(Kff))
            Ks = Kff / dg[:, None] / dg[None, :]
            Lc = np.linalg.cholesky(Ks)
            if np.diag(Lc).min() < 1e-6:
                return None
            y = np.linalg.solve(Lc, (F[:, free] / dg).T)
            U = np.zeros((len(self.forces), ndof))
            U[:, free] = (np.linalg.solve(Lc.T, y) / dg[:, None]).T
        except np.linalg.LinAlgError:
            return None
        nb = len(bars)
        face_s = None
        if self.faces:
            R = U @ K.T - F                                   # 固定自由度の反力 (m, ndof)
            face_s = np.zeros((len(self.forces), len(self.faces)))
            for fi, fc in enumerate(self.faces):
                c = np.asarray(fc["c"], float)
                Ft = np.zeros((len(self.forces), 3)); Mt = np.zeros((len(self.forces), 3))
                for v, role in enumerate(roles):
                    if role == "fixed" and self.body_of(nodes[v])[0] == fc["body"]:
                        Fv = R[:, 6 * v:6 * v + 3]
                        Ft += Fv
                        Mt += R[:, 6 * v + 3:6 * v + 6] + np.cross(nodes[v] - c, Fv)
                a = fc["axis"]; pa, qa = [k for k in range(3) if k != a]
                b, h = fc["b"], fc["h"]
                sig = np.abs(Ft[:, a]) / (b * h) + np.abs(Mt[:, pa]) / (b * h * h / 6) + np.abs(Mt[:, qa]) / (h * b * b / 6)
                tau = 1.5 * np.hypot(Ft[:, pa], Ft[:, qa]) / (b * h) + np.abs(Mt[:, a]) / (0.25 * min(b, h) ** 2 * max(b, h))
                face_s[:, fi] = np.sqrt(sig * sig + 3 * tau * tau)
        ue = U[:, dofs[:nb]]                                  # (m, nb, 12)
        fl = np.einsum("eab,ebc,mec->mea", kl[:nb], T[:nb], ue)  # 局所端力
        r = el_r[:nb]
        A = np.pi * r * r; Z = np.pi * r ** 3 / 4; J = np.pi * r ** 4 / 2
        out = np.zeros((len(self.forces), nb, 2))
        for e, off in enumerate((0, 6)):
            N = np.abs(fl[:, :, off]); Tq = np.abs(fl[:, :, off + 3])
            M = np.hypot(fl[:, :, off + 4], fl[:, :, off + 5])
            s = N / A + M / Z
            tau = Tq * r / J
            out[:, :, e] = np.sqrt(s * s + 3 * tau * tau)
        if face_s is not None:
            out = np.concatenate([out, np.repeat(face_s[:, :, None], 2, axis=2)], axis=1)
        return out

    def exposed_length(self, a, b):
        """線分のうち保持ボディの外にある長さ(体積の勘定用)。"""
        L = np.linalg.norm(b - a)
        inside = 0.0
        for body in self.bodies:
            lo, hi = body[1], body[2]
            t0, t1 = 0.0, 1.0
            d = b - a
            ok = True
            for ax in range(3):
                if abs(d[ax]) < 1e-12:
                    if a[ax] < lo[ax] or a[ax] > hi[ax]:
                        ok = False
                        break
                else:
                    u0, u1 = (lo[ax] - a[ax]) / d[ax], (hi[ax] - a[ax]) / d[ax]
                    t0, t1 = max(t0, min(u0, u1)), min(t1, max(u0, u1))
            if ok and t1 > t0:
                inside += (t1 - t0) * L
        return max(L - inside, 0.0)


def optimize_layout(fp: FrameProblem, lay: Layout, kfac, sigma_t, r_min, r_max, *, tilt_sigma=None,
                    move=6.0, maxiter=120, samples=13, sep_gap=2.5):
    """節点(movable)と半径を動かし、Σ π r² L_exposed を最小化。制約は k_b·σ_b ≤ σ_t(公称)と、
    傾いた荷重ケース(forces の 2 行目以降)の σ ≤ tilt_sigma、棒の上の点が置いてよい域に半径ぶん入ること。"""
    nodes0 = np.asarray(lay.nodes, float)
    mov = np.ones(len(nodes0), bool) if lay.movable is None else np.asarray(lay.movable, bool)
    # 保持に埋めた端も、その保持の箱の中なら動かしてよい
    anchor_box = {}
    for v in range(len(nodes0)):
        k, role = fp.body_of(nodes0[v])
        if k >= 0:
            anchor_box[v] = fp.bodies[k]
    var_nodes = [v for v in range(len(nodes0)) if mov[v] or v in anchor_box]
    nb = len(lay.bars)
    nf = len(fp.faces)
    pairs = [(b[0], b[1]) for b in lay.bars]
    r0 = np.array([b[2] for b in lay.bars], float)
    x0 = np.concatenate([nodes0[var_nodes].ravel(), r0])
    lb, ub = [], []
    for v in var_nodes:
        p = nodes0[v]
        if v in anchor_box:
            body = anchor_box[v]
            if len(body) > 4:
                # 埋めてよい箱が複数あれば、初期位置に最も近い箱の中だけで動かす
                boxes = body[4]
                gap = [np.linalg.norm(p - np.clip(p, np.asarray(b[0]), np.asarray(b[1]))) for b in boxes]
                lo, hi = boxes[int(np.argmin(gap))]
                m = 0.0
            else:
                lo, hi, m = body[1], body[2], 1.0
            lb += list(np.maximum(np.asarray(lo) + m, p - move)); ub += list(np.minimum(np.asarray(hi) - m, p + move))
        else:
            lb += list(p - move); ub += list(p + move)
    lb += [r_min] * nb; ub += [r_max] * nb
    bounds = list(zip(lb, ub))
    kfac = np.asarray(kfac, float)
    ts = np.linspace(0, 1, samples)

    def unpack(x):
        nodes = nodes0.copy()
        nodes[var_nodes] = x[:3 * len(var_nodes)].reshape(-1, 3)
        return nodes, x[3 * len(var_nodes):]

    def vol(x):
        nodes, r = unpack(x)
        return sum(np.pi * r[b] ** 2 * fp.exposed_length(nodes[i], nodes[j]) for b, (i, j) in enumerate(pairs))

    cache = {}

    def stresses(x):
        key = x.tobytes()
        if key not in cache:
            nodes, r = unpack(x)
            cache.clear()
            cache[key] = fp.solve(nodes, pairs, r)
        return cache[key]

    def con_stress(x):
        s = stresses(x)
        if s is None:
            return -np.ones((nb + nf) * 2 * (2 if tilt_sigma else 1))
        g = [1.0 - (kfac[:, None] * s[0]) .ravel() / sigma_t]
        if tilt_sigma and len(s) > 1:
            g.append(1.0 - (kfac[:, None] * s[1:].max(0)).ravel() / tilt_sigma)
        return np.concatenate(g)

    def con_space(x):
        if fp.allowed_sdf is None:
            return np.zeros(1)
        nodes, r = unpack(x)
        P = np.concatenate([nodes[i][None] + ts[:, None] * (nodes[j] - nodes[i])[None] for i, j in pairs])
        rr = np.repeat(r, samples)
        return -(fp.allowed_sdf(P) + rr + 0.3)

    # 節点を共有しない棒どうしは離す(重なると投影では 1 本ぶんの材料なのに、骨組みでは 2 本ぶんの剛性に数えてしまう)
    sep_pairs = np.array([(a, b) for a in range(nb) for b in range(a + 1, nb)
                          if not ({pairs[a][0], pairs[a][1]} & {pairs[b][0], pairs[b][1]})], int).reshape(-1, 2)

    def con_sep(x):
        if len(sep_pairs) == 0:
            return np.zeros(1)
        nodes, r = unpack(x)
        Pa = np.stack([nodes[[pairs[a][0] for a in sep_pairs[:, 0]]], nodes[[pairs[a][1] for a in sep_pairs[:, 0]]]], 1)
        Pb = np.stack([nodes[[pairs[b][0] for b in sep_pairs[:, 1]]], nodes[[pairs[b][1] for b in sep_pairs[:, 1]]]], 1)
        Sa = Pa[:, :1] + ts[None, :, None] * (Pa[:, 1:] - Pa[:, :1])
        Sb = Pb[:, :1] + ts[None, :, None] * (Pb[:, 1:] - Pb[:, :1])
        d = np.linalg.norm(Sa[:, :, None] - Sb[:, None], axis=-1).min((1, 2))
        return d - (r[sep_pairs[:, 0]] + r[sep_pairs[:, 1]] + sep_gap)

    cons = [dict(type="ineq", fun=con_stress), dict(type="ineq", fun=con_space), dict(type="ineq", fun=con_sep)]
    scale = max(vol(x0), 1.0)
    res = minimize(lambda x: vol(x) / scale, x0, method="SLSQP", bounds=bounds, constraints=cons,
                   options=dict(maxiter=maxiter, ftol=1e-6))
    nodes, r = unpack(res.x)
    out = Layout(nodes, [(i, j, float(r[b])) for b, (i, j) in enumerate(pairs)], lay.movable, lay.blend, lay.note, lay.kfac, lay.blend_keep, lay.opening, lay.pads)
    info = dict(success=bool(res.success), msg=str(res.message)[:60], vol=vol(res.x),
                min_stress_margin=float(np.min(con_stress(res.x))), min_space_margin=float(np.min(con_space(res.x))), min_sep=float(np.min(con_sep(res.x))))
    return out, info


def allowed_interpolator(dom):
    """置いてよい域(保持を含む)の符号付き距離 mm を三線形補間で返す。"""
    from scipy import ndimage
    ok = dom.allowed | dom.case.keep_f
    sdf = (ndimage.distance_transform_edt(ok) - ndimage.distance_transform_edt(~ok)) * dom.h
    sdf = -sdf
    return RegularGridInterpolator(tuple(dom.xyz), sdf, bounds_error=False, fill_value=50.0)


def prune(fp, lay, kfac, sigma_t, r_min, r_max, *, tilt_sigma=None, max_tries=3, log=print):
    """細いまま余っている棒を 1 本ずつ外し、骨組みで解き直して体積が減れば採る。片持ちで垂れた棒も外す。"""
    lay, info = optimize_layout(fp, lay, kfac, sigma_t, r_min, r_max, tilt_sigma=tilt_sigma)
    kfac = np.asarray(kfac, float)
    tries = 0
    while tries < max_tries:
        s = fp.solve(lay.nodes, [(b[0], b[1]) for b in lay.bars], [b[2] for b in lay.bars])
        if s is None:
            break
        util = kfac * s[0].max(1) / sigma_t
        thin = [b for b, (_i, _j, r) in enumerate(lay.bars) if r <= r_min + 0.05]
        cand = sorted(thin, key=lambda b: util[b])
        if not cand or util[cand[0]] > 0.6:
            break
        b = cand[0]
        trial = remove_bars(fp, lay, [b])
        kt = np.delete(kfac, b) if len(trial.bars) == len(lay.bars) - 1 else None
        tries += 1
        if kt is None or fp.solve(trial.nodes, [(x[0], x[1]) for x in trial.bars], [x[2] for x in trial.bars]) is None:
            log(f"prune: bar {b} を外すと不安定")
            continue
        t2, i2 = optimize_layout(fp, trial, kt, sigma_t, r_min, r_max, tilt_sigma=tilt_sigma)
        if i2["vol"] < info["vol"] and i2["min_stress_margin"] > -0.02:
            log(f"prune: bar {b} を外した vol {info['vol']:.0f} -> {i2['vol']:.0f}")
            lay, info, kfac = t2, i2, kt
        else:
            log(f"prune: bar {b} は残す ({i2['vol']:.0f})")
            break
    return lay, info, kfac


def remove_bars(fp, lay, drop):
    bars = [b for k, b in enumerate(lay.bars) if k not in set(drop)]
    return Layout(np.asarray(lay.nodes).copy(), bars, lay.movable, lay.blend, lay.note, lay.kfac, lay.blend_keep, lay.opening, lay.pads)

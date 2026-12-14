"""グランドストラクチャ(塑性設計の LP)で、残す棒を選ぶ。

- 節点: 探索格子のセル中心から `step` セルおきに取った格子点のうち、設計空間か保持に入るもの。
- 保持ボディ: 拘束面を持つものは支点(その中の節点は動かない)、荷重面を持つものは剛体(力とモーメントの釣り合い 6 式)。
- 棒: 格子のずれ (di,dj,dk) の最大成分が `max_steps` 以下で gcd=1(途中の節点を素通りする重複を除く)、
  線分の全標本点が設計空間か保持に入るもの。費用は保持の外に出ている長さ。
- 多荷重: min Σ L a  s.t.  B q^k = -f^k,  |q^k| <= σ_k a。列生成(Gilbert & Tyas 2003)で棒を足していく。
  双対の判定は Σ_k σ_k |B_i^T u^k| <= L_i。
"""
from __future__ import annotations

import math

import numpy as np
from scipy import ndimage, sparse
from scipy.optimize import linprog

from common import Case, anchor


def _face_points(case: Case, faces) -> np.ndarray:
    cond, g = case.prob.prepared.conditions, case.grid
    pts = []
    for f in faces:
        ids = anchor.face_node_ids(cond.table, f)
        ijk = np.stack(np.unravel_index(ids, np.array(g.shape) + 1), 1)
        pts.append(np.asarray(g.origin) + ijk * g.spacing)
    return np.concatenate(pts)


def keep_roles(case: Case):
    """保持ボディのラベル図と、各ラベルの役割('fixed' / 'load' / None)、荷重点、力。"""
    cond, g = case.prob.prepared.conditions, case.grid
    lab, n = ndimage.label(case.keep_c)
    near = ndimage.grey_dilation(lab, size=5)
    roles = {i: None for i in range(1, n + 1)}

    def labels_of(points):
        ijk = np.clip(np.floor((points - np.asarray(g.origin)) / g.spacing).astype(int), 0, np.array(g.shape) - 1)
        vals = near[ijk[:, 0], ijk[:, 1], ijk[:, 2]]
        vals = vals[vals > 0]
        return np.bincount(vals).argmax() if len(vals) else 0

    for f in cond.fixed_faces:
        roles[labels_of(_face_points(case, [f]))] = "fixed"
    load_pts = _face_points(case, cond.load_faces)
    load_label = labels_of(load_pts)
    roles[load_label] = "load"
    force = np.sum(np.asarray(cond.forces, float), axis=0)
    return lab, roles, load_pts.mean(0), force


def holes_of_keep(case: Case, lab) -> np.ndarray:
    """保持ボディの外接箱の内側にある非保持セル(穴)。拘束のボルト穴などを材料で埋めないため。"""
    out = np.zeros(case.grid.shape, bool)
    for i, sl in enumerate(ndimage.find_objects(lab), start=1):
        box = np.zeros_like(out)
        box[sl] = True
        out |= box & ~case.keep_c
    return out


def tilt_cases(force: np.ndarray, deg: float) -> list[np.ndarray]:
    """傾きの代わりに、荷重に直交する 2 方向の荷重 F·sin(deg)。上下限が対称な塑性設計では ± は同じ解になるので 2 つで足りる。"""
    F = np.linalg.norm(force)
    u = force / F
    ref = np.array([1.0, 0, 0]) if abs(u[0]) < 0.8 else np.array([0, 1.0, 0])
    e1 = np.cross(u, ref); e1 /= np.linalg.norm(e1)
    e2 = np.cross(u, e1)
    s = math.sin(math.radians(deg))
    return [F * s * e1, F * s * e2]


class GroundStructure:
    method = "highs"
    align_keep = False

    def __init__(self, case: Case, step: int, max_steps: int, forbid_c=None):
        g = case.grid
        self.case = case
        lab, roles, self.load_point, self.force = keep_roles(case)
        self.lab, self.roles = lab, roles
        space = case.prob.prepared.space.mask
        forbid = holes_of_keep(case, lab) if forbid_c is None else forbid_c
        self.inside_c = (space | case.keep_c) & ~forbid
        # 節点
        off = [(n % step) // 2 for n in g.shape]
        if self.align_keep:
            # 保持ボディが探索格子で 1 セルの厚みしかないと、間引いた節点が乗らず支点が消える(hanger90 の座金)。
            # 軸ごとに、保持セルの載る数が最も多いずれを選ぶ
            kc = np.argwhere(case.keep_c)
            off = [int(np.argmax(np.bincount(kc[:, a] % step, minlength=step))) for a in range(3)]
        ii = [np.arange(off[a], g.shape[a], step) for a in range(3)]
        I, J, K = np.meshgrid(*ii, indexing="ij")
        ijk = np.stack([I.ravel(), J.ravel(), K.ravel()], 1)
        ok = self.inside_c[ijk[:, 0], ijk[:, 1], ijk[:, 2]]
        ijk = ijk[ok]
        self.ijk = ijk
        self.xyz = g.centers_of(ijk)
        node_lab = lab[ijk[:, 0], ijk[:, 1], ijk[:, 2]]
        self.kind = np.zeros(len(ijk), int)  # 0 自由, 1 支点, 2 荷重剛体
        for L, r in roles.items():
            if r == "fixed":
                self.kind[node_lab == L] = 1
            elif r == "load":
                self.kind[node_lab == L] = 2
        self.node_lab = node_lab
        free = np.where(self.kind == 0)[0]
        self.row_of = -np.ones(len(ijk), int)
        self.row_of[free] = np.arange(len(free))
        self.n_free = len(free)
        self.n_rows = 3 * self.n_free + 6
        # 候補の棒(全部)
        lat = {tuple(p): n for n, p in enumerate((ijk - np.array(off)) // step)}
        latp = (ijk - np.array(off)) // step
        A, B = [], []
        rng = range(-max_steps, max_steps + 1)
        offsets = [(a, b, c) for a in rng for b in rng for c in rng
                   if (a, b, c) > (0, 0, 0) and math.gcd(math.gcd(abs(a), abs(b)), abs(c)) == 1]
        index = np.full(tuple(latp.max(0) + 1), -1, int)
        index[latp[:, 0], latp[:, 1], latp[:, 2]] = np.arange(len(latp))
        for d in offsets:
            q = latp + np.array(d)
            ok = np.all((q >= 0) & (q < np.array(index.shape)), 1)
            src = np.where(ok)[0]
            dst = index[q[ok, 0], q[ok, 1], q[ok, 2]]
            m = dst >= 0
            A.append(src[m]); B.append(dst[m])
        A, B = np.concatenate(A), np.concatenate(B)
        ka, kb = self.kind[A], self.kind[B]
        la, lb = node_lab[A], node_lab[B]
        bad = ((ka == 1) & (kb == 1)) | ((ka == 2) & (kb == 2)) | ((la > 0) & (la == lb))
        A, B = A[~bad], B[~bad]
        # 標本点で設計空間の内外と保持の外の長さを見る
        pa, pb = self.xyz[A], self.xyz[B]
        L = np.linalg.norm(pb - pa, axis=1)
        ns = np.maximum(2, np.ceil(L / (0.5 * g.spacing)).astype(int) + 1)
        nmax = ns.max()
        inside = np.ones(len(A), bool)
        outside_keep = np.zeros(len(A))
        for s in range(nmax):
            t = np.minimum(s / (ns - 1), 1.0)
            p = pa + t[:, None] * (pb - pa)
            c = np.clip(np.floor((p - np.asarray(g.origin)) / g.spacing).astype(int), 0, np.array(g.shape) - 1)
            valid = s < ns
            inside &= ~valid | self.inside_c[c[:, 0], c[:, 1], c[:, 2]]
            outside_keep += valid * (~case.keep_c[c[:, 0], c[:, 1], c[:, 2]])
        A, B, L = A[inside], B[inside], L[inside]
        frac = (outside_keep[inside] / ns[inside])
        self.A, self.B, self.L = A, B, L
        self.cost = np.maximum(L * frac, 0.25 * g.spacing)
        self.e = (self.xyz[B] - self.xyz[A]) / L[:, None]

    # 棒 i の列(B 行列)を行・値で返す
    def _columns(self, bars):
        rows, cols, vals = [], [], []
        base = 3 * self.n_free
        for end, sign in ((self.A, 1.0), (self.B, -1.0)):
            nodes = end[bars]
            e = sign * self.e[bars]
            k = self.kind[nodes]
            j = np.arange(len(bars))
            fr = k == 0
            for a in range(3):
                rows.append(3 * self.row_of[nodes[fr]] + a); cols.append(j[fr]); vals.append(e[fr, a])
            ld = k == 2
            if ld.any():
                r = self.xyz[nodes[ld]] - self.load_point
                m = np.cross(r, e[ld])
                for a in range(3):
                    rows.append(np.full(ld.sum(), base + a)); cols.append(j[ld]); vals.append(e[ld, a])
                    rows.append(np.full(ld.sum(), base + 3 + a)); cols.append(j[ld]); vals.append(m[:, a])
        return (np.concatenate(rows), np.concatenate(cols), np.concatenate(vals))

    def _rhs(self, f):
        b = np.zeros(self.n_rows)
        b[3 * self.n_free:3 * self.n_free + 3] = -f
        return b

    def solve(self, bars, loads, sigmas, weight=None):
        """bars の部分集合で LP を解く。戻り値 (面積, 各荷重の軸力, 双対 u のリスト, 目的値)。"""
        m, K = len(bars), len(loads)
        r, c, v = self._columns(bars)
        Bm = sparse.csr_matrix((v, (r, c)), shape=(self.n_rows, m))
        # 変数: [a, q1+, q1-, ..., qK+, qK-]
        nv = m * (1 + 2 * K)
        w = self.cost[bars] if weight is None else self.cost[bars] * weight
        cost = np.concatenate([w, np.zeros(2 * K * m)])
        eq_blocks, ub_blocks = [], []
        I = sparse.identity(m, format="csr")
        Z = sparse.csr_matrix((self.n_rows, m))
        for k in range(K):
            row = [Z] + [sparse.csr_matrix((self.n_rows, m))] * (2 * K)
            row[1 + 2 * k] = Bm
            row[2 + 2 * k] = -Bm
            eq_blocks.append(sparse.hstack(row))
            urow = [-sigmas[k] * I] + [sparse.csr_matrix((m, m))] * (2 * K)
            urow[1 + 2 * k] = I
            urow[2 + 2 * k] = I
            ub_blocks.append(sparse.hstack(urow))
        A_eq = sparse.vstack(eq_blocks).tocsc()
        b_eq = np.concatenate([self._rhs(f) for f in loads])
        A_ub = sparse.vstack(ub_blocks).tocsc()
        res = linprog(cost, A_ub=A_ub, b_ub=np.zeros(K * m), A_eq=A_eq, b_eq=b_eq,
                      bounds=(0, None), method=self.method)
        if res.status != 0:
            raise RuntimeError(f"LP: {res.message}")
        x = res.x
        a = x[:m]
        q = [x[m * (1 + 2 * k):m * (2 + 2 * k)] - x[m * (2 + 2 * k):m * (3 + 2 * k)] for k in range(K)]
        u = [res.eqlin.marginals[k * self.n_rows:(k + 1) * self.n_rows] for k in range(K)]
        return a, q, u, res.fun

    def violation(self, u_list, sigmas):
        tot = np.zeros(len(self.A))
        for u, s in zip(u_list, sigmas):
            dot = np.zeros(len(self.A))
            for end, sign in ((self.A, 1.0), (self.B, -1.0)):
                k = self.kind[end]
                e = sign * self.e
                fr = k == 0
                rows = self.row_of[end[fr]]
                dot[fr] += np.einsum("ij,ij->i", e[fr], u.reshape(-1)[:3 * self.n_free].reshape(-1, 3)[rows])
                ld = k == 2
                if ld.any():
                    uF, uM = u[3 * self.n_free:3 * self.n_free + 3], u[3 * self.n_free + 3:]
                    r = self.xyz[end[ld]] - self.load_point
                    dot[ld] += e[ld] @ uF + np.cross(r, e[ld]) @ uM
            tot += s * np.abs(dot)
        return tot / self.cost

    def optimize(self, loads, sigmas, init_steps=1, max_add=3000, tol=1e-4, log=print):
        step_c = np.abs(self.ijk[self.B] - self.ijk[self.A])
        unit = np.max(step_c, 1)
        # はじめの棒の集まりで釣り合えなければ、つなぐ距離を広げてやり直す(格子が粗いと隣どうしだけでは荷重剛体に届かない)
        for init in range(init_steps, int(unit.max()) + 1):
            bars = np.where(unit <= init)[0]
            if len(bars) == 0:
                continue
            try:
                self.solve(bars, loads, sigmas)
                break
            except (RuntimeError, ValueError):
                continue
        hist = []
        for it in range(80):
            a, q, u, fun = self.solve(bars, loads, sigmas)
            viol = self.violation(u, sigmas)
            viol[bars] = 0
            cand = np.where(viol > 1 + tol)[0]
            hist.append(fun)
            if it % 5 == 0 or len(cand) == 0:
                log(f"  LP it{it}: bars {len(bars)} vol {fun:.1f} violators {len(cand)}")
            if len(cand) == 0 or (len(hist) > 4 and hist[-4] - fun < 1e-3 * fun):
                break
            cand = cand[np.argsort(-viol[cand])][:max(max_add, len(bars) // 20)]
            bars = np.union1d(bars, cand)
        return bars, a, q, fun

    def sparsify(self, bars, loads, sigmas, a_min, iters=12, eps=0.05, log=print):
        """最小断面 a_min を持つ棒の費用 L*max(a, a_min) に近づける再重み付け LP(細い棒を減らし、少数の棒へ集める)。"""
        a = self.solve(bars, loads, sigmas)[0]
        live = a > 1e-6 * a.max()
        bars, a = bars[live], a[live]
        for it in range(iters):
            w = np.maximum(1.0, a_min / np.maximum(a, eps * a_min))
            a, q, u, fun = self.solve(bars, loads, sigmas, weight=w)
            live = a > 1e-4 * a_min
            real = float(np.sum(self.cost[bars] * np.maximum(a, a_min) * live))
            log(f"  sparsify it{it}: bars {int(live.sum())} real vol {real:.0f}")
            bars, a, q = bars[live], a[live], [x[live] for x in q]
        return bars, a, q

    def anneal(self, bars, loads, sigmas, a_min, eps=(1.0, 0.5, 0.25, 0.12, 0.06, 0.03, 0.015), log=print):
        """Σ L log(a+ε) の局所線形化(重み 1 + a_min/(a+ε))を ε を下げながら解く。最小断面の固定費を近似する。
        戻り値は実体積 Σ L max(a, a_min) が最も小さかった解。"""
        a = self.solve(bars, loads, sigmas)[0]
        best = None
        for e in eps:
            w = 1.0 + a_min / (a + e * a_min)
            a, q, _, _ = self.solve(bars, loads, sigmas, weight=w)
            v, live = self.real_volume(bars, a, a_min)
            log(f"  anneal eps {e}: bars {int(live.sum())} real vol {v:.0f}")
            if best is None or v < best[0]:
                best = (v, bars[live], a[live], [x[live] for x in q])
        return best[1], best[2], best[3]

    def real_volume(self, bars, a, a_min):
        live = a > 1e-3 * a_min
        return float(np.sum(self.cost[bars][live] * np.maximum(a[live], a_min))), live

    def prune(self, bars, loads, sigmas, a_min, tries=25, log=print):
        """貪欲に棒を外す。1 本外して LP を解き直し、実体積 Σ L·max(a, a_min) が減れば採る(釣り合えなければ戻す)。
        外す順は面積の小さい順。"""
        method, self.method = self.method, "highs"
        try:
            a, q, _, _ = self.solve(bars, loads, sigmas)
            best, live = self.real_volume(bars, a, a_min)
            bars, a = bars[live], a[live]
            rounds = 0
            while True:
                rounds += 1
                improved = False
                for j in np.argsort(a)[:tries]:
                    trial = np.delete(bars, j)
                    try:
                        at = self.solve(trial, loads, sigmas)[0]
                    except RuntimeError:
                        continue
                    v, live = self.real_volume(trial, at, a_min)
                    if v < best - 1e-6:
                        best, bars, a = v, trial[live], at[live]
                        improved = True
                        break
                if rounds % 10 == 0 or not improved:
                    log(f"  prune round {rounds}: bars {len(bars)} real vol {best:.0f}")
                if not improved:
                    break
            a, q, _, _ = self.solve(bars, loads, sigmas)
            return bars, a, q
        finally:
            self.method = method

    def members(self, bars, a):
        return [(self.xyz[self.A[b]], self.xyz[self.B[b]], float(ai), int(self.kind[self.A[b]]), int(self.kind[self.B[b]]))
                for b, ai in zip(bars, a)]


def simplify_members(members, frac=0.05, angle_deg=8.0):
    """面積が最大の frac 未満の棒を落とし、自由節点で 2 本だけが一直線に会う鎖を 1 本にまとめる。
    members: (p0, p1, area, kind0, kind1) のリスト。まとめた棒の面積は大きい方。"""
    amax = max(m[2] for m in members)
    ms = [m for m in members if m[2] >= frac * amax]
    key = lambda p: tuple(np.round(np.asarray(p, float), 3))
    changed = True
    while changed:
        changed = False
        inc = {}
        for i, m in enumerate(ms):
            inc.setdefault(key(m[0]), []).append((i, 0))
            inc.setdefault(key(m[1]), []).append((i, 1))
        for node, lst in inc.items():
            if len(lst) != 2:
                continue
            (i, ei), (j, ej) = lst
            if i == j:
                continue
            mi, mj = ms[i], ms[j]
            if (mi[3 + ei] != 0) or (mj[3 + ej] != 0):
                continue
            pa = np.asarray(mi[1 - ei], float); pb = np.asarray(mj[1 - ej], float); pc = np.asarray(node, float)
            u, v = pc - pa, pb - pc
            cos = u @ v / (np.linalg.norm(u) * np.linalg.norm(v))
            if cos < math.cos(math.radians(angle_deg)):
                continue
            new = (pa, pb, max(mi[2], mj[2]), mi[3 + (1 - ei)], mj[3 + (1 - ej)])
            ms = [m for k, m in enumerate(ms) if k not in (i, j)] + [new]
            changed = True
            break
    return ms


def milp_truss(gs: "GroundStructure", bars, loads, sigmas, a_min, time_limit=120.0, log=print):
    """最小断面つきの最小体積トラス: min Σ L a  s.t.  B q^k = -f^k, |q^k| <= σ_k a, a_min z <= a <= A z, z ∈ {0,1}。
    棒が最小断面で決まる領域(この題材の小さい荷重)では、LP の解は細い棒が散らばり、本当の体積 Σ L max(a, a_min) を
    測ると重い。棒の候補 bars(LP の解の台)の中で、使う棒の組を整数計画で選ぶ。"""
    from scipy.optimize import Bounds, LinearConstraint, milp
    m, K = len(bars), len(loads)
    r, c, v = gs._columns(bars)
    Bm = sparse.csr_matrix((v, (r, c)), shape=(gs.n_rows, m))
    big = max(sum(np.linalg.norm(f) for f in loads) / min(sigmas) * 2.0, 4 * a_min)
    # 変数: [a (m), z (m), q^1 (m), ..., q^K (m)]
    nv = m * (2 + K)
    cost = np.concatenate([gs.cost[bars], np.zeros(m * (1 + K))])
    I = sparse.identity(m, format="csr")
    Z = sparse.csr_matrix((m, m))
    rows, lo, hi = [], [], []
    for k in range(K):
        blk = [sparse.csr_matrix((gs.n_rows, m))] * (2 + K)
        blk[2 + k] = Bm
        rows.append(sparse.hstack(blk)); b = gs._rhs(loads[k]); lo.append(b); hi.append(b)
        for sgn in (1.0, -1.0):  # sgn q - σ a <= 0
            blk = [-sigmas[k] * I, Z] + [Z] * K
            blk[2 + k] = sgn * I
            rows.append(sparse.hstack(blk)); lo.append(np.full(m, -np.inf)); hi.append(np.zeros(m))
    rows.append(sparse.hstack([I, -big * I] + [Z] * K)); lo.append(np.full(m, -np.inf)); hi.append(np.zeros(m))
    rows.append(sparse.hstack([I, -a_min * I] + [Z] * K)); lo.append(np.zeros(m)); hi.append(np.full(m, np.inf))
    A = sparse.vstack(rows).tocsc()
    integrality = np.concatenate([np.zeros(m), np.ones(m), np.zeros(K * m)])
    lb = np.concatenate([np.zeros(2 * m), np.full(K * m, -np.inf)])
    ub = np.concatenate([np.full(m, np.inf), np.ones(m), np.full(K * m, np.inf)])
    res = milp(cost, constraints=LinearConstraint(A, np.concatenate(lo), np.concatenate(hi)),
               integrality=integrality, bounds=Bounds(lb, ub),
               options=dict(time_limit=time_limit, disp=False, mip_rel_gap=0.02))
    if res.x is None:
        raise RuntimeError(f"MILP: {res.message}")
    x = res.x
    a, z = x[:m], x[m:2 * m]
    used = z > 0.5
    log(f"  MILP: {res.message.strip()[:60]} bars {int(used.sum())}/{m} vol {res.fun:.0f}")
    q = [x[m * (2 + k):m * (3 + k)][used] for k in range(K)]
    return bars[used], a[used], q

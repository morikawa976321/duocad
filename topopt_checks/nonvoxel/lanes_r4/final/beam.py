"""保持の塊を剛体、部材を 6 自由度の梁(楕円断面、幅の下限つき)とみなし、つなぎ方を総当たりして、付け根の位置・通り道・断面を同時に解く。軽い順に場へ直して out/beam<k>_<題材>_s0.npz に書く(仕上げは sH-beam<k>)。
python beam.py <題材> [書く本数] [制限秒]     応力の拘束は 0° と 15°(12 方位)で目標の安全率 2.0。保持の中の長さは体積にも応力にも数えない。"""
import sys, time, math, json, itertools, numpy as np, adj_bench as B, networkx as nx
from adj_bench import H, HERE
from scipy import ndimage as ndi
from scipy.optimize import minimize
E_, G_ = 1.0, 0.37      # 弾性率は比だけ効く(固定は剛)
RB, RHI, NPH, PN, ADD = 2.45, 12.0, 12, 16.0, 1.5      # 半径の下限・上限(mm)、断面の周の点、p ノルム、付け根の食い込み(mm)。自分で置いた値
LOOKREP = __import__("os").environ.get("BEAM_LOOKREP") == "1"      # 試し: 候補の順位付けを、幅を直した後の形で見る(neon 相談 12)
DET = __import__("os").environ.get("BEAM_PRE", "beam") == "beamg" or __import__("os").environ.get("BEAM_DET") == "1"; NTRY, MSD = 40, 4      # DET: 時間で打ち切らず、回数で打ち切る(機械や並列の負荷で出発形が変わらない)。試すつなぎ方の数と、解き直しの回数は自分で置いた値
GT = float(__import__("os").environ.get("BEAM_GT", "1.0")); PRE = __import__("os").environ.get("BEAM_PRE", "beam"); MS = int(__import__("os").environ.get("BEAM_MS", "8")); JD = float(__import__("os").environ.get("BEAM_JD", "2.0")); JW = 1.0; SM = float(__import__("os").environ.get("BEAM_SM", "0.02")); KE = float(__import__("os").environ.get("BEAM_KE", "0.0")); KAPPA = float(__import__("os").environ.get("BEAM_K", "1.15"))      # 立体の応力 / 梁の応力の見込み。中ほどは KAPPA × p ノルムの余分(約 1.2)で 1.4 ほど。保持の面だけ (1 + KE) 倍にする案は、体積が増えて立体の強度は上がらなかった(kb04・kb01、既定は 0)。kb04・kb01 の 4 形で測ると中ほど 1.2〜1.5、付け根 1.5〜2.0(beamcal.py)

class Prob:
    def __init__(s, case):
        prob, ctx, ev, req = B.setup(case); s.case, s.prob, s.ctx, s.ev, s.req = case, prob, ctx, ev, req; sp = prob.prepared.space; c = prob.prepared.conditions; s.o, s.h = np.asarray(ctx.grid.origin), ctx.h
        pk = np.asarray(ctx.phi_keep, float); lab, n = ndi.label(pk > 0); so = sp.soup; T = np.asarray(so.positions, float)[np.asarray(so.triangles)]; fi = np.asarray(so.face_index)
        s.pk, s.pd, s.n = pk, np.asarray(ctx.phi_design, float), n; s.comp = []
        for k in range(1, n + 1): m = lab == k; s.comp.append((ndi.distance_transform_edt(m) - ndi.distance_transform_edt(~m)) * s.h)
        def cen(f): t = T[fi == f]; a = np.linalg.norm(np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0]), axis=1); return (t.mean(1) * a[:, None]).sum(0) / a.sum()
        body = lambda p: int(np.argmax([s.samp(d, p[None])[0] for d in s.comp])); s.cm = np.array([(np.argwhere(d > 0).mean(0) + 0.5) * s.h + s.o for d in s.comp]); s.fixed = sorted({body(cen(f)) for f in c.fixed_faces}); s.loads = []
        for f, F in zip(c.load_faces, np.asarray(c.forces, float)): p = cen(f); s.loads.append((body(p), p, F, H.tiltlib.orthogonal_axes(F)))
        s.allow = float(c.allowable_mpa) if hasattr(c, "allowable_mpa") else None
    def samp(s, d, p): return ndi.map_coordinates(d, ((p - s.o) / s.h - 0.5).reshape(-1, 3).T, order=1, mode="nearest").reshape(p.shape[:-1])

def frame(t, ref):
    y = np.cross(ref, t); y /= np.maximum(np.linalg.norm(y, axis=-1, keepdims=True), 1e-9); return y, np.cross(t, y)

class Model:
    """つなぎ方 edges = [(塊, 塊)…] と、部材ごとの中間点の数 m の梁モデル。変数 = 部材ごとに 点(m+2)×3 と 断面(m+2)×3(a, b, θ)。"""
    def __init__(s, P, edges, m):
        s.P, s.ed, s.m = P, edges, m; s.np_ = m + 2; s.M = len(edges); s.nv = s.M * s.np_ * 6; s.J = [(e, i) for e, ab in enumerate(edges) for i, b in ((0, ab[0]), (s.np_ - 1, ab[1])) if b == P.n]; free = [k for k in range(P.n + bool(s.J)) if k not in P.fixed]      # 塊の番号 P.n = 途中の合流点(位置は、最初につながる部材の端点)
        s.bi = {k: 6 * i for i, k in enumerate(free)}; s.nd = 6 * len(free) + 6 * m * s.M; s.nf = 6 * len(free)
        s.W = np.array([[1, 0, 0]] + [[math.cos(math.radians(15)), math.sin(math.radians(15)) * math.cos(a), math.sin(math.radians(15)) * math.sin(a)] for a in np.arange(12) * math.pi / 6]); s.ph = np.arange(NPH) * 2 * math.pi / NPH
        F = np.zeros((s.nd, 3))
        for b, p, f, (e1, e2) in P.loads:
            if b in s.bi:
                for j, v in enumerate((f, np.linalg.norm(f) * np.asarray(e1), np.linalg.norm(f) * np.asarray(e2))): F[s.bi[b]:s.bi[b] + 3, j] += v; F[s.bi[b] + 3:s.bi[b] + 6, j] += np.cross(p - P.cm[b], v)
        s.F = F; s.ref = None; s.nst = 6; s.kap = np.full((s.M, m + 1, 5), KAPPA)
    def sync(s, x):
        """合流点につながる部材の端を、最初の部材の端にそろえる。x は (nv,) か (B, nv)。"""
        if len(s.J) < 2: return x
        x = np.array(x, float); at = lambda e, i: 3 * (e * s.np_ + i); a = at(*s.J[0])
        for q in s.J[1:]: b = at(*q); x[..., b:b + 3] = x[..., a:a + 3]
        return x
    def setref(s, x):
        x = s.sync(x); X = x[:s.M * s.np_ * 3].reshape(s.M, s.np_, 3); t = X[:, -1] - X[:, 0]; s.nst = max(3, int(np.ceil(np.linalg.norm(np.diff(X, axis=1), axis=2).max() / 3.0))); s.ref = np.eye(3)[np.argmin(np.abs(t), axis=1)]
    def dof(s, e, i):
        """部材 e の点 i の自由度の頭(-1 = 固定の塊)と、剛体の基準点(無ければ None)。"""
        if i in (0, s.np_ - 1): b = s.ed[e][0 if i == 0 else 1]; return s.bi.get(b, -1), s.P.cm[b] if b < s.P.n else None
        return s.nf + 6 * (e * s.m + i - 1), None
    def ev(s, x, full=False):
        """x (B, nv) → 体積 (B,)、部材ごとの応力の p ノルム(目標比) (B, M)、罰 (B,)。"""
        P = s.P; x = s.sync(x); nB = len(x); k = s.M * s.np_ * 3; X = x[:, :k].reshape(nB, s.M, s.np_, 3); S = x[:, k:].reshape(nB, s.M, s.np_, 3); K = np.zeros((nB, s.nd, s.nd)); rec = []
        pin = np.stack([P.samp(P.comp[b], X[:, e, i]) for e, (b0, b1) in enumerate(s.ed) for b, i in ((b0, 0), (b1, -1)) if b < P.n], 1); pen = (np.maximum(ADD - pin, 0) ** 2).sum(1) * 4.0; s.pin = pin
        if s.J: j = X[:, s.J[0][0], s.J[0][1]]; pen += JW * (np.maximum(P.samp(P.pk, j) + JD, 0) ** 2 + np.maximum(4.0 - P.samp(P.pd, j), 0) ** 2)      # 合流点は保持の面から JD、空ける所から 4 mm 離す。BEAM_JD の既定 2 mm は自分で置いた値
        d = X[:, :, 1:] - X[:, :, :-1]; L = np.maximum(np.linalg.norm(d, axis=-1), 1e-3); t = d / L[..., None]
        pen += 0.02 * ((L - L.mean(2, keepdims=True)) ** 2).sum((1, 2)); y, z = frame(t, s.ref[None, :, None]); q = np.stack([X[:, :, :-1] + d * f for f in (0.17, 0.5, 0.83)], 3); out = 1 / (1 + np.exp(np.clip(P.samp(P.pk, q) / 0.4, -40, 40))); sec = 0.5 * (S[:, :, 1:] + S[:, :, :-1]); ar = math.pi * sec[..., 0] * sec[..., 1]; vol = (ar * L * out.mean(-1)).sum((1, 2)); R0 = np.stack([t, y, z], -2)
        if s.np_ > 3: d2 = X[:, :, 2:] - 2 * X[:, :, 1:-1] + X[:, :, :-2]; pen += SM * ((d2 ** 2).sum((1, 2, 3)) + 1.0 * (np.diff(S[..., :2], axis=2) ** 2).sum((1, 2, 3)))      # 折れと断面の急な変化を嫌う
        pen += 0.8 * (np.diff(S[..., 2], axis=2) ** 2).sum((1, 2))      # ねじれを嫌う
        cs = (np.cos(s.ph), np.sin(s.ph)); mid = X[:, :, :-1] + 0.5 * d
        sl = lambda A, f: A[:, :, :-1] * (1 - f) + A[:, :, 1:] * f
        fr_ = np.linspace(0, 1, s.nst + 1); c0 = np.concatenate([sl(X, f) for f in fr_], 2); aa = np.concatenate([sl(S, f) for f in fr_], 2)      # 断面の周が設計空間の外へ出ない。調べる断面の間は 3 mm まで(setref)。広いと、最適化が隙間をすり抜けて空ける所に入る(kb29 で断面の 47% が削られていた)
        ct, st = np.cos(aa[..., 2:]), np.sin(aa[..., 2:]); u, w = aa[..., :1] * cs[0], aa[..., 1:2] * cs[1]; ie = np.tile(np.arange(s.np_ - 1), len(fr_)); g = c0[..., None, :] + (u * ct - w * st)[..., None] * y[:, :, ie, None, :] + (u * st + w * ct)[..., None] * z[:, :, ie, None, :]; wo = 1 / (1 + np.exp(np.clip(P.samp(P.pk, c0) / 0.4, -40, 40))); pen += ((np.maximum(0.4 - P.samp(P.pd, g), 0) ** 2).sum(-1) * wo).sum((1, 2)) * 0.5 * 3.0 / len(fr_)
        for e in range(s.M):
            for i in range(s.np_ - 1):
                a, b, th = sec[:, e, i].T; l = L[:, e, i]; A = math.pi * a * b; I1, I2 = math.pi * a ** 3 * b / 4, math.pi * a * b ** 3 / 4; J = math.pi * a ** 3 * b ** 3 / (a * a + b * b); ct, st = np.cos(th), np.sin(th); y1 = ct[:, None] * y[:, e, i] + st[:, None] * z[:, e, i]; z1 = -st[:, None] * y[:, e, i] + ct[:, None] * z[:, e, i]; R = np.stack([t[:, e, i], y1, z1], 1)      # y1 方向の半径 a、z1 方向の半径 b。Iz(y1 へのたわみ)= I1、Iy = I2
                k_ = np.zeros((nB, 12, 12)); ea, gj = E_ * A / l, G_ * J / l
                for p0, v in ((0, ea), (3, gj)): k_[:, p0, p0] = k_[:, p0 + 6, p0 + 6] = v; k_[:, p0, p0 + 6] = k_[:, p0 + 6, p0] = -v
                for (v1, r1, I, sg) in ((1, 5, I1, 1.0), (2, 4, I2, -1.0)):
                    c1, c2, c3, c4 = 12 * E_ * I / l ** 3, sg * 6 * E_ * I / l ** 2, 4 * E_ * I / l, 2 * E_ * I / l; ix = [v1, r1, v1 + 6, r1 + 6]; M4 = np.stack([np.stack(r) for r in ((c1, c2, -c1, c2), (c2, c3, -c2, c4), (-c1, -c2, c1, -c2), (c2, c4, -c2, c3))]).transpose(2, 0, 1)
                    k_[np.ix_(range(nB), ix, ix)] = M4
                Tm = np.zeros((nB, 12, 12)); ids = []
                for j, pt in ((0, i), (1, i + 1)):
                    q0, cm = s.dof(e, pt); ids.append(q0); Tm[:, 6 * j:6 * j + 3, 6 * j:6 * j + 3] = R; Tm[:, 6 * j + 3:6 * j + 6, 6 * j + 3:6 * j + 6] = R
                    if cm is not None: v = X[:, e, pt] - cm; sk = np.zeros((nB, 3, 3)); sk[:, 0, 1], sk[:, 0, 2], sk[:, 1, 0], sk[:, 1, 2], sk[:, 2, 0], sk[:, 2, 1] = v[:, 2], -v[:, 1], -v[:, 2], v[:, 0], v[:, 1], -v[:, 0]; Tm[:, 6 * j:6 * j + 3, 6 * j + 3:6 * j + 6] = R @ sk      # u = u0 + ω×v
                kT = k_ @ Tm; Kg = Tm.transpose(0, 2, 1) @ kT; rec.append((e, i, ids, kT, a, b))
                for j1, q1 in enumerate(ids):
                    for j2, q2 in enumerate(ids):
                        if q1 >= 0 and q2 >= 0: K[:, q1:q1 + 6, q2:q2 + 6] += Kg[:, 6 * j1:6 * j1 + 6, 6 * j2:6 * j2 + 6]
        K[:, np.arange(s.nd), np.arange(s.nd)] += 1e-6; U = np.linalg.solve(K, np.broadcast_to(s.F, (nB, *s.F.shape))); sums = np.zeros((nB, s.M)); mx = np.zeros((nB, s.M)); s.raw = np.zeros((nB, s.M, s.np_ - 1, 5))
        for e, i, ids, kT, _, _ in rec:
            ue = np.zeros((nB, 12, 3))
            for j, q0 in enumerate(ids):
                if q0 >= 0: ue[:, 6 * j:6 * j + 6] = U[:, q0:q0 + 6]
            f = kT @ ue
            fa, fb = -f[:, :6], f[:, 6:]      # 始点・終点の断面力(軸力・ねじりは一定、曲げは直線)
            for j, fr in enumerate((0.0, 0.25, 0.5, 0.75, 1.0)):      # 断面の向きは場所ごとに回す。平均の向きで見ると、最適化が途中でねじって計算上だけ強い形を作る(kb27 で立体の応力が 3.7 倍)
                sc = S[:, e, i] * (1 - fr) + S[:, e, i + 1] * fr; a, b = sc[:, 0], sc[:, 1]; c_ = X[:, e, i] * (1 - fr) + X[:, e, i + 1] * fr; N, Mx, My, Mz, Vy, Vz = (fa[:, r] * (1 - fr) + fb[:, r] * fr for r in (0, 3, 4, 5, 1, 2)); de = sc[:, 2] - sec[:, e, i, 2]; cd, sd = np.cos(de)[:, None], np.sin(de)[:, None]; My, Mz, Vy, Vz = My * cd + Mz * sd, Mz * cd - My * sd, Vy * cd + Vz * sd, Vz * cd - Vy * sd; A = math.pi * a * b; Y, Z = a[:, None] * cs[0], b[:, None] * cs[1]; I1, I2 = (A * a * a / 4)[:, None], (A * b * b / 4)[:, None]
                sg_ = (N / A[:, None])[:, None] + (Z / I2)[..., None] * My[:, None] - (Y / I1)[..., None] * Mz[:, None]; ta = (2 / A[:, None] * np.sqrt((Z / (b * b)[:, None]) ** 2 + (Y / (a * a)[:, None]) ** 2))[..., None] * Mx[:, None] + (4 / 3 / A[:, None] * -cs[1])[..., None] * Vy[:, None] + (4 / 3 / A[:, None] * cs[0])[..., None] * Vz[:, None]; pk = P.samp(P.pk, c_)      # ねじりと横せん断(周の接線方向、符号つき)
                v2 = ((sg_ @ s.W.T) ** 2 + 3 * (ta @ s.W.T) ** 2 + 1e-12) * (2.0 / P.allow) ** 2; kp = s.kap[e, i, j] * (1.0 + KE * np.exp(np.minimum(pk, 0.0) / 3.0)); w = 1 / (1 + np.exp(np.clip((pk + 0.5) / 0.4, -40, 40))) * (0.5 if fr in (0.0, 1.0) else 1.0)
                if full: top = np.sqrt(v2.max((1, 2))); s.raw[:, e, i, j] = top; mx[:, e] = np.maximum(mx[:, e], (w > 0.25) * top * kp)
                q8 = v2 * (kp * kp)[:, None, None]; q8 = q8 * q8; q8 = q8 * q8; q8 = q8 * q8; sums[:, e] += w * q8.sum((1, 2))      # (応力)^16
        g = (sums + 1e-12) ** (1 / PN); return (vol, g, pen, mx) if full else (vol, g, pen)
    def solve(s, x0, it=80, tmax=30.0, wp=100.0, ftol=3e-5):
        tmax = 1e9 if DET else tmax; s.setref(x0); k = s.M * s.np_ * 3; hs = np.full(s.nv, 1e-4); memo = {}; t0 = time.time(); lo = np.full(s.nv, -np.inf); hi = np.full(s.nv, np.inf); q = np.arange(k, s.nv); r = (q - k) % 3; lo[q[r < 2]], hi[q[r < 2]] = RB, RHI; lo[q[r == 2]], hi[q[r == 2]] = -4, 4
        def both(x):
            key = x.tobytes()
            if key not in memo: memo.clear(); XB = np.vstack([x[None], x[None] + np.diag(hs)]); v, g, p = s.ev(XB); f = (v + wp * p) / 100.0; c = np.log(GT) - np.log(g); memo[key] = f[0], (f[1:] - f[0]) / hs, c[0], ((c[1:] - c[0]) / hs[:, None]).T
            return memo[key]
        class Stop(Exception): pass
        best = [None, np.inf]
        def cb(x):
            f, _, c, _ = both(x); a = 100.0 * f * float(np.exp(np.maximum(-c, 0).max())) ** 2
            if a < best[1]: best[:] = x.copy(), a      # 途中で一番良い答え(体積 + 罰、強度不足の 2 乗で割り増し)を残す
            if time.time() - t0 > tmax: raise Stop
        try: x = minimize(lambda x: both(x)[0], x0, jac=lambda x: both(x)[1], bounds=list(zip(lo, hi)), constraints=[dict(type="ineq", fun=lambda x: both(x)[2], jac=lambda x: both(x)[3])], method="SLSQP", callback=cb, options=dict(maxiter=it, ftol=ftol)).x; cb(x)
        except Stop: pass
        x = best[0]
        v, g, p, mx = (y[0] for y in s.ev(x[None], True)); return x, float(v), g, float(p), mx

def match(P, M, x, rounds=5, tmax=20.0):
    """立体で解いた応力 / 梁の応力を断面ごとに測って梁の割り増し(M.kap)に戻し、解き直す。戻り [(体積, 比, 場, x)]。"""
    from scipy.spatial import cKDTree as T; out = []; f = np.array([0, .25, .5, .75, 1.0]); k = M.M * M.np_ * 3
    for it in range(rounds):
        x = M.sync(x); phi, one = H.tidy(field(P, M, x), P.ctx); q = H.solve(P.ev, phi, (P.ev.fine[0],) if it else (P.ev.coarse,), 8, False)
        if not q["ok"]: print("   合わせ", it, q["reason"][:80], flush=True); break
        L = H.lack(q); out.append((q["vol"], L, phi, x)); print("   合わせ", it, f"立体の体積 {q['vol']:.0f} 比 {L:.2f} 割り増しの中央値 {np.median(M.kap):.2f}", flush=True)
        if it == rounds - 1: break
        M.ev(x[None], True); raw = M.raw[0]; X = x[:k].reshape(M.M, M.np_, 3); S = x[k:].reshape(M.M, M.np_, 3); t = T(q["pts"]); r = np.full(raw.shape, np.nan)
        for e in range(M.M):
            for i in range(M.np_ - 1):
                ax = X[e, i + 1] - X[e, i]; ax /= np.linalg.norm(ax)
                for j, fr in enumerate(f):
                    p = X[e, i] * (1 - fr) + X[e, i + 1] * fr; rr = (S[e, i, :2] * (1 - fr) + S[e, i + 1, :2] * fr).max()
                    if P.samp(P.pk, p[None])[0] > -0.3: continue
                    a = [b for b in t.query_ball_point(p, rr + 1.5) if abs((q["pts"][b] - p) @ ax) < 1.2]
                    if a: r[e, i, j] = q["util"][a].max() / max(raw[e, i, j], 1e-3)
        r = np.where(np.isfinite(r), np.clip(r, 0.7, 4.0), M.kap); M.kap = (M.kap ** 0.3 * r ** 0.7) if it else r; x = M.solve(x, 80, tmax, 300.0)[0]
    return out

def start(P, edges, m, rng, jit=0.0, far=0.0):
    """まっすぐな部材(付け根は、相手に近い保持の面の内側)から始める。"""
    X = []; n = P.n; nb = [b if a == n else a for a, b in edges if n in (a, b)]; J = None
    if nb:      # 合流点は、つながる塊の重心と荷重の塊の中間から、部材が入る一番近い所
        ld = [l[0] for l in P.loads if l[0] in nb] or nb; w = 0.5 * P.cm[nb].mean(0) + 0.5 * P.cm[ld].mean(0); c = np.argwhere((P.pd > 2.6) & (P.pk < -2.0)); c = P.o + (c + 0.5) * P.h; w = w + rng.normal(0, 1.0, 3) * far; J = c[np.argmin(np.linalg.norm(c - w, axis=1))]
    ctr = lambda v: J if v == n else P.cm[v]
    for e, (a, b) in enumerate(edges):
        ends = []
        for u, v in ((a, b), (b, a)):
            if u == n: ends.append(J); continue
            c = np.argwhere(P.comp[u] >= ADD + 0.2); c = P.o + (c + 0.5) * P.h; d = np.linalg.norm(c - ctr(v), axis=1); ends.append(c[np.argmin(d + rng.normal(0, 1e-3 + jit, len(d)))])
        w = np.linspace(0, 1, m + 2)[:, None]; X.append(ends[0] * (1 - w) + ends[1] * w)
    X = np.array(X); ed_ = [tuple(q) for q in edges]
    for e, q in enumerate(ed_):      # 同じ塊どうしを結ぶ 2 本は、逆向きに 5 mm ずつ離して始める(重なったまま動けなくなるのを防ぐ)
        if ed_.count(q) == 2 and ed_.index(q) == e: f = e + 1 + ed_[e + 1:].index(q); t = X[e, -1] - X[e, 0]; u = np.cross(t, rng.normal(0, 1, 3)); u *= 5.0 / max(np.linalg.norm(u), 1e-9); w = np.array([0.0 if v == n else 1.0 for v in (q[0],) + (-1,) * m + (q[1],)])[:, None]; X[e] += u * w; X[f] -= u * w
    X[:, 1:-1] += rng.normal(0, 0.3 + jit, X[:, 1:-1].shape); S = np.tile([3.2, 3.2, 0.0], (len(edges), m + 2, 1)); S[..., 2] = rng.uniform(-0.5, 0.5, S.shape[:2]); return np.concatenate([X.ravel(), S.ravel()])

def graphs(n, fixed):
    """塊を 1 つにつなぐ辺の組。木と、木に 1 本足したもの(同じ組の 2 本目を含む)。"""
    ed = list(itertools.combinations(range(n), 2)); out = []
    for k, pool in ((n - 1, itertools.combinations(ed, n - 1)), (n, itertools.combinations_with_replacement(ed, n))):
        for c in pool:
            g = nx.Graph(c)
            if g.number_of_nodes() == n and nx.is_connected(g) and max(c.count(x) for x in c) <= 2: out.append(list(c))
    return out

def field(P, M, x):
    x = M.sync(x); k = M.M * M.np_ * 3; X, S = x[:k].reshape(M.M, M.np_, 3), x[k:].reshape(M.M, M.np_, 3); phi = np.full(P.pk.shape, -50.0); g = P.o + (np.indices(phi.shape).reshape(3, -1).T + 0.5) * P.h; F = phi.ravel()
    for e in range(M.M):
        for i in range(M.np_ - 1):
            p0, p1 = X[e, i], X[e, i + 1]; L = np.linalg.norm(p1 - p0); t = (p1 - p0) / L; y, z = frame(t, M.ref[e])
            s = np.clip((g - p0) @ t / L, 0, 1); r = g - p0 - s[:, None] * (p1 - p0); near = np.einsum("ij,ij->i", r, r) < 17.0 ** 2; r, s_ = r[near], s[near]; a, b, th = (S[e, i, c] * (1 - s_) + S[e, i + 1, c] * s_ for c in range(3)); u, w, v = r @ y, r @ z, r @ t; u, w = u * np.cos(th) + w * np.sin(th), -u * np.sin(th) + w * np.cos(th)
            q = np.sqrt((u / a) ** 2 + (w / b) ** 2 + (v / np.minimum(a, b)) ** 2); F[near] = np.maximum(F[near], (1 - q) * np.minimum(a, b))
    return F.reshape(phi.shape)

if __name__ == "__main__":
    case = sys.argv[1]; N = int(sys.argv[2]) if len(sys.argv) > 2 else 3; tm = float(sys.argv[3]) if len(sys.argv) > 3 else 400.0; t0 = time.time(); P = Prob(case); P.allow = P.allow or float(P.prob.prepared.conditions.allowable_mpa); rng = np.random.default_rng(0); n = P.n; print(case, "塊", n, "固定", P.fixed, "荷重", [(b, np.round(p, 1).tolist(), np.round(f, 1).tolist()) for b, p, f, _ in P.loads], "許容", P.allow, flush=True); R = []; seen = set(); far = 0.15 * max(np.linalg.norm(a - b) for a in P.cm for b in P.cm)
    def tryit(ed):
        ed = tuple(sorted(tuple(sorted(e)) for e in ed))
        if ed in seen or (len(seen) >= NTRY if DET else time.time() - t0 > 0.5 * tm): return
        seen.add(ed); M = Model(P, list(ed), 1)
        try:
            x, v, g, p, mx = M.solve(start(P, ed, 1, rng), 40, 8.0, 300.0, 2e-4)
            if p > 1.0 or g.max() > 1.02: q = M.solve(start(P, ed, 1, rng, 4.0, far), 40, 8.0, 300.0, 2e-4); x, v, g, p, mx = min(((x, v, g, p, mx), q), key=lambda r: r[1] * max(1.0, r[2].max()) + 100 * r[3])      # 空ける所に引っかかったら、離れた所からもう 1 回
        except Exception as ex: print("  失敗", ed, repr(ex)[:80]); return      # noqa: BLE001
        a = v * max(1.0, g.max()) + 100 * p
        if np.isfinite(a): R.append((a, v, g.max(), p, list(ed), x))
    tree = lambda c, m: (lambda g: g.number_of_nodes() == m and nx.is_connected(g))(nx.Graph(list(c)))
    for c in itertools.combinations(list(itertools.combinations(range(n), 2)), n - 1):
        if tree(c, n): tryit(c)
    for c in itertools.combinations(list(itertools.combinations(range(n + 1), 2)), n):      # 合流点を 1 つ置く木(合流点の枝は 3 本以上)
        if tree(c, n + 1) and sum(n in e for e in c) >= 3: tryit(c)
    print(f"木 {len(R)} 通り {time.time() - t0:.0f}s", flush=True)
    for grow in (5, 3):      # 軽い順の上位に、部材を 1 本ずつ足す(同じ組の 2 本目も含む)
        R.sort(key=lambda r: r[0])
        for r in list(R[:grow]):
            for e in itertools.combinations(range(n + (n in {q for z in r[4] for q in z})), 2):
                if r[4].count(e) < 2: tryit(r[4] + [e])
    R.sort(key=lambda r: r[0]); U = []
    for r in R:      # 左右を入れ替えただけの組(体積がほぼ同じで、塊ごとの本数の並びも同じ)は 1 つにする
        key = sorted(sum(b in e for e in r[4]) for b in range(n + 1)); 
        if not any(abs(r[1] / u[1] - 1) < 0.003 and key == u[6] for u in U): U.append((*r, key))
    R = [u[:6] for u in U]
    # 上位のつなぎ方は、合流点と中間点の始めの位置を変えて MS 回ずつ解き直し、一番軽い答えを残す(kb05・kb29 では初めの 1 回より最大 9% 軽くなった)
    for c, r in enumerate(list(R[:6])):
        for _ in range(MSD if DET else MS):
            if not DET and time.time() - t0 > 0.75 * tm: break
            M = Model(P, r[4], 1)
            try: x, v, g, p, mx = M.solve(start(P, r[4], 1, rng, 3.0, far), 40, 8.0, 300.0, 2e-4)
            except Exception: continue      # noqa: BLE001
            a = v * max(1.0, g.max()) + 100 * p
            if np.isfinite(a) and a < R[c][0]: R[c] = (a, v, g.max(), p, r[4], x)
    R.sort(key=lambda r: r[0]); print(f"{len(R)} 通り {time.time() - t0:.0f}s"); [print(f"  {a:.0f} 体積 {v:.0f} 応力比 {g:.2f} 罰 {p:.2f} {ed}") for a, v, g, p, ed, _ in R[:12]]; Q = []
    H.CTX[0] = P.ctx; H.AL[0] = 15; (HERE / "beam").mkdir(exist_ok=True); Z = {}; vk = float((P.pk > 0).sum() * P.h ** 3)      # 仕上げの後の体積の見込み(look)の係数 0.2・0.41 は、19 形の仕上げの結果に合わせた(predfit.py。題材を抜いて測った誤差は、同じ題材の中で 1.7%)
    def look(M, x):
        """場に直して粗い格子で解き、つなぎ方ごとに見込みの軽い方を残す。"""
        x = M.sync(x); phi, one = H.tidy(field(P, M, x), P.ctx); phi = H.repair(P.ev, phi, P.ctx, P.req)[0] if LOOKREP and one else phi; q = H.solve(P.ev, phi, (P.ev.coarse,), 8, False)
        if not q["ok"]: return
        L = H.lack(q); u = np.sort(q["util"][P.samp(P.pk, q["pts"]) <= -2.5]); top = u[-max(1, len(u) // 100):].mean() if len(u) else 1.0; a = q["vol"] + 0.2 * (q["vol"] - vk) * (top - 1.0) + 0.41 * q["vol"] * (max(min(1.0, L), 0.05) ** -0.15 - 1.0); key = tuple(M.ed)
        if key not in Z or a < Z[key][0]: Z[key] = (a, q["vol"], L, phi, x, M)
    for r in R[:10]:
        if not DET and time.time() - t0 > 0.8 * tm: break
        M1 = Model(P, r[4], 1); M1.setref(r[5]); look(M1, r[5])
    print("  1 点の形を立体で見た", [(round(z[0]), round(z[1]), round(z[2], 2)) for z in sorted(Z.values(), key=lambda z: z[0])], f"{time.time() - t0:.0f}s", flush=True)
    for z in sorted(Z.values(), key=lambda z: z[0])[:5]:      # 中間点を 3 つに増やして解き直す
        if not DET and time.time() - t0 > tm: break
        M1, x = z[5], z[4]; M3 = Model(P, M1.ed, 3); k = M1.M * 9; X = x[:k].reshape(-1, 3, 3); S = x[k:].reshape(-1, 3, 3); w = lambda A: np.stack([A[:, 0], (A[:, 0] + A[:, 1]) / 2, A[:, 1], (A[:, 1] + A[:, 2]) / 2, A[:, 2]], 1)
        x = M3.solve(np.concatenate([w(X).ravel(), w(S).ravel()]), 80, 0.06 * tm)[0]; x, v, g, p, mx = M3.solve(x, 100, 0.06 * tm, 1000.0); look(M3, x); b = Z[tuple(M1.ed)]; print(f"  細かく {v:.0f} 最大応力比 {mx.max():.2f} 罰 {p:.2f} 立体の体積 {b[1]:.0f} 比 {b[2]:.2f} 中間点 {b[5].m} {M1.ed} {time.time() - t0:.0f}s", flush=True)
    for n, (a, vol, L, phi, x, M) in enumerate(sorted(Z.values(), key=lambda z: z[0])[:N], 1): np.savez(HERE / "beam" / f"{PRE}{n}_{case}.npz", x=x, edges=np.array(M.ed), m=M.m, vol=vol, ref=M.ref); mv, mf = P.ev.mesh(phi); np.savez_compressed(HERE / "out" / f"{PRE}{n}_{case}_s0.npz", vertices=mv, faces=mf); print(f"{case} {PRE}{n} 立体の体積 {vol:.0f} 比 {L:.2f} 見込み {a:.0f} {M.ed} {time.time() - t0:.0f}s", flush=True)

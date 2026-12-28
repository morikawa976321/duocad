"""梁の出発形を、立体で解いた応力の随伴感度で直す。梁の変数(付け根・通り道・断面)のまま動かすので、棒は棒のまま、梁の計算が見落とす所(付け根まわり、空ける所で削れた断面)だけに材料が行く。
python beamfit.py <題材> <元の名前 beame1> <出す名前 beamr1> [回数] [制限秒]    beam/<元>_<題材>.npz を読み、beam/<出>_<題材>.npz と out/<出>_<題材>_s0.npz を書く。"""
import sys, time, math, numpy as np, beam as BM
from scipy.optimize import minimize
from scipy.spatial import cKDTree
H, HERE = BM.H, BM.HERE; SEC = __import__("os").environ.get("FIT_SEC", "el"); BM.RB = float(__import__("os").environ.get("FIT_RB", "2.45"))      # 半径の下限。仕上げの幅の基準(4.92〜4.98 mm)より細い棒は、仕上げの最初に太らされる
DX, DR, DT, WP = 0.6, 0.4, 0.2, float(__import__("os").environ.get("FIT_WP", "400"))      # 1 回に動かす上限(点 mm、半径 mm、向き rad)と、罰の重み。自分で置いた値


def seg(M, X, S, e, i, g):
    """部材 e の区間 i だけの場の値。"""
    p0, p1 = X[e, i], X[e, i + 1]; L = np.linalg.norm(p1 - p0); t = (p1 - p0) / L; y, z = BM.frame(t, M.ref[e]); s = np.clip((g - p0) @ t / L, 0, 1); r = g - p0 - s[:, None] * (p1 - p0)
    a, b, th = (S[e, i, c] * (1 - s) + S[e, i + 1, c] * s for c in range(3)); u, w, v = r @ y, r @ z, r @ t; u, w = u * np.cos(th) + w * np.sin(th), -u * np.sin(th) + w * np.cos(th); m = np.minimum(a, b)
    if SEC == "el": return (1 - np.sqrt((u / a) ** 2 + (w / b) ** 2 + (v / m) ** 2)) * m
    return m - np.sqrt(np.maximum(np.abs(u) - (a - m), 0) ** 2 + np.maximum(np.abs(w) - (b - m), 0) ** 2 + v * v)      # 両端の丸い板。平たい楕円は両端の内接球が 2 b^2 / a と細く、幅の判定に落ちる


def field(P, M, x):
    x = M.sync(x); k = M.M * M.np_ * 3; X, S = x[:k].reshape(M.M, M.np_, 3), x[k:].reshape(M.M, M.np_, 3); phi = np.full(P.pk.size, -50.0); g = P.o + (np.indices(P.pk.shape).reshape(3, -1).T + 0.5) * P.h
    for e in range(M.M):
        for i in range(M.np_ - 1): d = X[e, i + 1] - X[e, i]; s = np.clip((g - X[e, i]) @ d / (d @ d), 0, 1); near = ((g - X[e, i] - s[:, None] * d) ** 2).sum(1) < 17.0 ** 2; phi[near] = np.maximum(phi[near], seg(M, X, S, e, i, g[near]))
    return phi.reshape(P.pk.shape)


def grads(P, M, x, r):
    """立体の体積と応力(p ノルムの対数)の、梁の変数での傾き。"""
    A = r["adj"]; k = M.M * M.np_ * 3; x = M.sync(x); X, S = x[:k].reshape(M.M, M.np_, 3).copy(), x[k:].reshape(M.M, M.np_, 3).copy(); g = A["pts"]; h = math.sqrt(A["a"]); t = cKDTree(g); nb = t.query(g, k=min(32, len(g)), distance_upper_bound=2.0 * h)[1]; ok = nb < len(g); ss = (np.append(A["s"], 0.0)[nb] * ok).sum(1) / np.maximum(ok.sum(1), 1)
    F = np.stack([[seg(M, X, S, e, i, g) for i in range(M.np_ - 1)] for e in range(M.M)]); top = F.max((0, 1)); use = (np.abs(top) < 1.0) & (P.samp(P.pk, g) < 0.0) & (P.samp(P.pd, g) > 0.4 * h); gV, gJ = np.zeros(M.nv), np.zeros(M.nv)
    for e in range(M.M):
        for i in range(M.np_ - 1):
            m = use & (F[e, i] >= top - 1e-9)
            if not m.any(): continue
            q, f0 = g[m], F[e, i][m]; n = np.stack([(seg(M, X, S, e, i, q + d) - seg(M, X, S, e, i, q - d)) / 0.02 for d in np.eye(3) * 0.01], 1); gn = np.maximum(np.linalg.norm(n, axis=1), 0.05); w = A["a"] * np.abs((n / gn[:, None] * A["nrm"][m]).sum(1)); wj = w * ss[m] / A["J"]
            for pt in (i, i + 1):
                for B, o in ((X, 0), (S, k)):
                    for c in range(3): B[e, pt, c] += 1e-3; d = (seg(M, X, S, e, i, q) - f0) / 1e-3 / gn; B[e, pt, c] -= 1e-3; j = o + 3 * (e * M.np_ + pt) + c; gV[j] += (w * d).sum(); gJ[j] -= (wj * d).sum()
    for q in M.J[1:]: a, b = (3 * (y[0] * M.np_ + y[1]) for y in (M.J[0], q)); gV[a:a + 3] += gV[b:b + 3]; gJ[a:a + 3] += gJ[b:b + 3]; gV[b:b + 3] = gJ[b:b + 3] = 0.0
    return gV, gJ


def move(M, x, gV, gJ, need, tau, V):
    """体積を減らす向きへ、応力の p ノルムが need(対数)だけ下がる条件で 1 歩。空ける所・付け根・ねじれの罰は梁の式のまま。"""
    k = M.M * M.np_ * 3; lim = np.concatenate([np.full(k, DX), np.tile([DR, DR, DT], M.M * M.np_)]) * tau; q = np.arange(k, M.nv); lo, hi = -lim, lim.copy(); r = q[(q - k) % 3 < 2]; lo[r] = np.maximum(lo[r], np.minimum(BM.RB - x[r], 0.0)); hi[r] = np.maximum(np.minimum(hi[r], BM.RHI - x[r]), lo[r]); hs = 1e-4; memo = {}
    def f(y):
        key = y.tobytes()
        if key not in memo:
            memo.clear(); d = y[:-1] * lim; p = M.ev((x + d)[None] + np.vstack([np.zeros(M.nv), np.eye(M.nv) * hs]))[2]; v = gV @ d + WP * p[0] + 3.0 * V * y[-1] + 0.002 * V * (y[:-1] ** 2).mean(); g = np.append((gV + WP * (p[1:] - p[0]) / hs) * lim + 0.004 * V * y[:-1] / M.nv, 3.0 * V); memo[key] = v / V * 100, g / V * 100
        return memo[key]
    gl = gJ * lim; c = dict(type="ineq", fun=lambda y: 20 * (-gl @ y[:-1] + y[-1] - need), jac=lambda y: 20 * np.append(-gl, 1.0)); s0 = max(0.0, need); b = [(a / l, c_ / l) for a, c_, l in zip(lo, hi, lim)] + [(0.0, 1.0)]
    y = minimize(lambda y: f(y)[0], np.append(np.zeros(M.nv), s0), jac=lambda y: f(y)[1], bounds=b, constraints=[c], method="SLSQP", options=dict(maxiter=25, ftol=1e-4)).x; d = np.clip(y[:-1], [a[0] for a in b[:-1]], [a[1] for a in b[:-1]]) * lim; return M.sync(x + d), float(gV @ d), float(gJ @ d)


def choose(R, vk):
    """強度が足りた形(比 0.98 以上)の中で一番軽い形。無ければ (体積 − 保持) / 比^1.5 が一番小さい形。体積 / 比 で選ぶと、kb29 で収束した 9,005 @ 1.02 を捨てて 8,066 @ 0.905 を採っていた。"""
    ok = [q for q in R if q[1] >= 0.98]
    return min(ok, key=lambda q: q[0]) if ok else min(R, key=lambda q: (q[0] - vk) / max(q[1], 0.05) ** 1.5)


def promote(M, x):
    """中間点 1 の形を、中間点 3 の形に直す(beam.py の細分と同じ)。"""
    if M.m != 1: return M, x
    M3 = BM.Model(M.P, M.ed, 3); k = M.M * 9; X = x[:k].reshape(-1, 3, 3); S = x[k:].reshape(-1, 3, 3); w = lambda A: np.stack([A[:, 0], (A[:, 0] + A[:, 1]) / 2, A[:, 1], (A[:, 1] + A[:, 2]) / 2, A[:, 2]], 1); x3 = np.concatenate([w(X).ravel(), w(S).ravel()]); M3.setref(x3); M3.ref = M.ref; return M3, x3


def fit(P, M, x, n=20, tmax=200.0, log=print):
    """戻り [(体積, 比, 場, x)]。"""
    t0 = time.time(); H.CTX[0] = P.ctx; H.AL[0] = 15; tau = 1.0; out = []; best = None; stay = 0; x = np.array(x, float); k = M.M * M.np_ * 3; q = np.arange(k, M.nv); q = q[(q - k) % 3 < 2]; x[q] = np.maximum(x[q], BM.RB); x = M.sync(x)
    for it in range(n + 1):
        phi, one = H.tidy(field(P, M, x), P.ctx); r = H.solve(P.ev, phi, (P.ev.coarse,), 8, False, True) if one else dict(ok=False, reason="離れた")
        if not r["ok"]:
            log("   直せない", it, r["reason"][:60]); tau *= 0.5
            if best is None or tau < 0.1: break
            x = best[4]; r, L, V = best[1], best[2], best[3]
        else:
            L, V = H.lack(r), r["vol"]; a = V * max(1.0, 1.0 / L); out.append((V, L, phi, x)); act = math.log(r["adj"]["J"] / out_J) if it and out_J else 0.0; log(f"   直し {it} 体積 {V:.0f} 比 {L:.3f} 罰 {float(M.ev(x[None])[2][0]):.2f} 応力の変化 見積もり {pj if it else 0:+.3f} 実際 {act:+.3f} 歩幅 {tau:.2f} {time.time() - t0:.0f}s")
            if best is None or a < best[0] * 0.999: best = (a, r, L, V, x); stay = 0
            elif L >= 0.97: stay += 1
            if it: tau = float(np.clip(tau * (0.6 if act - pj > 0.04 else 1.25 if act - pj < 0.015 else 1.0), 0.15, 1.5))
        if it == n or stay >= 8 or (not BM.DET and time.time() - t0 > tmax): break      # 回数で打ち切る梁(BEAM_PRE=beamg)では時間で切らない。並列の負荷で結果が変わるため(kb29 で手元とMac が 12% ずれた)
        gV, gJ = grads(P, M, x, r); out_J = r["adj"]["J"]; x, pv, pj = move(M, x, gV, gJ, float(np.clip(-math.log(L), -0.05, 0.12)), tau, V)
    return out


def fit2(P, M, x, n=16, tmax=240.0, log=print):
    """採点の格子(1/4)で、幅の直しをした後の形を見ながら続ける。1/5 との比を 1 回測って目標に入れる。戻り [(体積, 目標に対する比, 場, x)]、比。"""
    t0 = time.time(); H.CTX[0] = P.ctx; H.AL[0] = 15; tau, out, best, stay, aim, J0, pj = 0.4, [], None, 0, 1.0, None, 0.0; fa, fb = P.ev.fine[0], P.ev.fine[-1]
    for it in range(n + 1):
        raw, one = H.tidy(field(P, M, x), P.ctx); phi, nt = H.repair(P.ev, raw, P.ctx, P.req) if one else (raw, -1); r = H.solve(P.ev, phi, (fa,), 8, False, True) if one and nt == 0 else dict(ok=False, reason=f"幅 {nt}")
        if r["ok"] and aim == 1.0 and H.lack(r) >= 0.97:
            q = H.solve(P.ev, phi, (fb,), 8, False)
            if q["ok"]: aim = float(np.clip(H.lack(r) / H.lack(q), 1.001, 1.15)); out = [(v, l / aim, p, y) for v, l, p, y in out]; best = None; log("   1/5 との比", round(1 / aim, 3))
        if not r["ok"]:
            log("   直せない", it, r["reason"][:60]); tau *= 0.5
            if best is None or tau < 0.05: break
            _, r, L, V, x = best
        else:
            L, V = H.lack(r) / aim, r["vol"]; a = V * max(1.0, 1.0 / L); out.append((V, L, phi, x)); act = math.log(r["adj"]["J"] / J0) if J0 else 0.0; log(f"   細 {it} 梁のまま {float((raw > 0).sum() * P.h ** 3):.0f} 体積 {V:.0f} 比 {L:.3f} 応力の変化 見積もり {pj:+.3f} 実際 {act:+.3f} 歩幅 {tau:.2f} {time.time() - t0:.0f}s")
            if best is None or a < best[0] * 0.999: best = (a, r, L, V, x); stay = 0
            elif L >= 0.97: stay += 1
            if J0: tau = float(np.clip(tau * (0.6 if act - pj > 0.03 else 1.25 if act - pj < 0.01 else 1.0), 0.08, 1.0))
        if it == n or stay >= 6 or (not BM.DET and time.time() - t0 > tmax): break      # 回数で打ち切る梁(BEAM_PRE=beamg)では時間で切らない。並列の負荷で結果が変わるため(kb29 で手元とMac が 12% ずれた)
        gV, gJ = grads(P, M, x, r); J0 = r["adj"]["J"]; x, pv, pj = move(M, x, gV, gJ, float(np.clip(-math.log(L), -0.04, 0.08)), tau, V)
    return out, aim


if __name__ == "__main__":
    case, src, dst = sys.argv[1:4]; n = int(sys.argv[4]) if len(sys.argv) > 4 else 40; tm = float(sys.argv[5]) if len(sys.argv) > 5 else 200.0; P = BM.Prob(case); P.allow = P.allow or float(P.prob.prepared.conditions.allowable_mpa); z = np.load(HERE / "beam" / f"{src}_{case}.npz")
    M = BM.Model(P, [tuple(e) for e in z["edges"].tolist()], int(z["m"])); M.setref(z["x"]); M.ref = z["ref"]; M, x0 = promote(M, z["x"]) if __import__("os").environ.get("FIT_M3", "0") == "1" else (M, z["x"]); vk = float((P.pk > 0).sum() * P.h ** 3); print("中間点", M.m, flush=True); R = fit(P, M, x0, n, tm, lambda *a: print(*a, flush=True)); V, L, phi, x = choose(R, vk); R2, aim = fit2(P, M, x, log=lambda *a: print(*a, flush=True)) if __import__("os").environ.get("FIT_FINE", "0") == "1" else ([], 1.0)      # 採点の格子での続き(fit2)は、仕上げを通すと得にならなかった(kb27)ので既定では使わない
    if R2: V, L, phi, x = choose(R2, vk); r, ok = H.confirm(P.ev, phi, [1.0]); print("   採点の確かめ", ok, round(r["vol"]), round(H.lack(r), 3), {k: {a: round(v, 2) for a, v in q.items()} for k, q in r["sf"].items()}, r["width"]["status"], flush=True)
    np.savez(HERE / "beam" / f"{dst}_{case}.npz", x=x, edges=np.array(M.ed), m=M.m, vol=V, ref=M.ref); mv, mf = P.ev.mesh(phi); np.savez_compressed(HERE / "out" / f"{dst}_{case}_s0.npz", vertices=mv, faces=mf); print(f"{case} {src} 体積 {R[0][0]:.0f} 比 {R[0][1]:.2f} → {dst} 体積 {V:.0f} 比 {L:.2f}")

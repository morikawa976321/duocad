"""完成形が「つぶれる」荷重。弾完全塑性(J2、微小変形、H8 + B-bar)を、荷重の形を保ったまま変位で押して解く。lanes/tilt の .venv。

    python collapse.py bench                           梁の厳密解(つぶれ荷重 σy b h²/4L)と比べる
    python collapse.py <case> <形.npz> <出力.json> [factor]

荷重は元の設計荷重に対する倍率で出す。降伏応力 σy=40 MPa(製品の許容応力)で解く。つぶれ荷重は σy に比例する。
"""
from __future__ import annotations
import json, sys, time
from pathlib import Path
import numpy as np, scipy.sparse as sp
HERE = Path(__file__).resolve().parent; sys.path.insert(0, str(HERE.parent / "tilt" / "r3")); sys.path.insert(0, str(HERE))
import tiltlib as T, cases4
cases4.register_tilt(T)
from duocad.topopt import anchor, fem, finalize, stress
import pypardiso
E, NU, SY = 2000.0, fem.POISSON_RATIO, 40.0; H = 1e-3 * E; G, K = E / (2 * (1 + NU)), E / (3 * (1 - 2 * NU))
M = np.array([1.0, 1, 1, 0, 0, 0]); IDEV = np.diag([1, 1, 1, .5, .5, .5]) - np.outer(M, M) / 3
g = 1 / np.sqrt(3); GP = [(a, b, c) for a in (-g, g) for b in (-g, g) for c in (-g, g)]


def bbar(h):
    B = np.stack([stress._strain_displacement_at(*p) for p in GP]) / h; v = np.einsum("i,gij->gj", M, B)
    return B + np.einsum("i,gj->gij", M, (v.mean(0) - v) / 3)


def update(eps, ep, al):
    """ひずみ → 応力と接線。eps,ep (N,6) 工学せん断、al 相当塑性ひずみ。"""
    ee = eps - ep; vol = ee[:, :3].sum(1); e = ee.copy(); e[:, :3] -= vol[:, None] / 3; e[:, 3:] *= .5; s = 2 * G * e
    n = np.sqrt((s[:, :3] ** 2).sum(1) + 2 * (s[:, 3:] ** 2).sum(1)); q = np.sqrt(1.5) * n; y = SY + H * al; f = q - y; pl = f > 0
    C = np.broadcast_to(K * np.outer(M, M) + 2 * G * IDEV, (len(eps), 6, 6)).copy() if pl.any() else None; ep2, al2 = ep.copy(), al.copy()
    if pl.any():
        dg = f[pl] / (3 * G + H); beta = 1 - 3 * G * dg / q[pl]; nn = s[pl] / n[pl, None]; s[pl] *= beta[:, None]
        flow = np.sqrt(1.5) * nn * dg[:, None]; flow[:, 3:] *= 2; ep2[pl] += flow; al2[pl] += dg; gb = 1 / (1 + H / (3 * G)) - (1 - beta)
        C[pl] = K * np.outer(M, M) + 2 * G * beta[:, None, None] * IDEV - 2 * G * gb[:, None, None] * np.einsum("ni,nj->nij", nn, nn)
    s[:, :3] += K * vol[:, None]
    return s, ep2, al2, C, pl


def run(edof, free, ndof, F, h, steps=60, dmax_ratio=12.0, log=print):
    B = bbar(h); w = h**3 / 8; nel = len(edof); D = K * np.outer(M, M) + 2 * G * IDEV; ke0 = np.einsum("gia,ij,gjb->ab", B, D, B) * w
    pos = np.full(ndof, -1); pos[free] = np.arange(len(free)); ed = pos[edof]; I = np.repeat(ed, 24, 1).ravel(); J = np.tile(ed, (1, 24)).ravel(); keep = (I >= 0) & (J >= 0) & (I <= J)
    nf = len(free); key = I[keep].astype(np.int64) * nf + J[keep]; uk, inv = np.unique(key, return_inverse=True); ri, ci = (uk // nf).astype(np.int32), (uk % nf).astype(np.int32); ptr = np.concatenate([[0], np.cumsum(np.bincount(ri, minlength=nf))]).astype(np.int32)
    Ff = F[free]; ref = np.abs(F).sum(); solver = pypardiso.PyPardisoSolver(mtype=2); sym = [False]
    def solve(Kel, rhs):
        A = sp.csr_matrix((np.bincount(inv, weights=Kel.ravel()[keep], minlength=len(uk)), ci, ptr), shape=(nf, nf))
        solver.factorize(A); return np.asarray(solver.solve(A, np.asfortranarray(rhs))).reshape(nf, -1)
    Kel0 = np.broadcast_to(ke0, (nel, 24, 24)); u1 = solve(np.array(Kel0), Ff[:, None])[:, 0]; c1 = Ff @ u1   # 単位荷重倍率のときの仕事共役変位
    ue = np.zeros(ndof); ue[free] = u1; eps1 = np.einsum("gij,ej->egi", B, ue[edof]).reshape(-1, 6); s1, *_ = update(eps1 * 1e-9, np.zeros_like(eps1), np.zeros(len(eps1))); vm1 = stress.von_mises(s1) * 1e9; lam_y = SY / vm1.max()
    u, ep, al, lam = np.zeros(ndof), np.zeros((nel * 8, 6)), np.zeros(nel * 8), 0.0; hist = [(0.0, 0.0, 0.0, 0)]; first = np.full(nel, np.inf); d = lam_y * c1; target = 0.0
    inc = d * .5
    for k in range(steps):
        if target > 0 and target >= dmax_ratio * d: break
        target += inc; u0, ok = u.copy(), False
        for it in range(25):
            eps = np.einsum("gij,ej->egi", B, u[edof]).reshape(-1, 6); s, ep2, al2, C, pl = update(eps, ep, al)
            fe = np.einsum("gij,egi->ej", B, s.reshape(nel, 8, 6)) * w; fint = np.bincount(edof.ravel(), weights=fe.ravel(), minlength=ndof)
            r = lam * F - fint; gap = target - F @ u; rn = np.abs(r[free]).sum() / (max(lam, 1e-9) * ref)
            if it and rn < 1e-4 and abs(gap) < 1e-6 * target: ok = True; break
            Kel = np.array(Kel0); pe = np.flatnonzero(pl.reshape(nel, 8).any(1))
            if len(pe):
                Ce = C.reshape(nel, 8, 6, 6)[pe]; CB = np.einsum("egij,gjb->egib", Ce, B); Kel[pe] = np.einsum("gia,egib->eab", B, CB, optimize=True) * w
            x = solve(Kel, np.stack([r[free], Ff], 1)); dl = (gap - Ff @ x[:, 0]) / (Ff @ x[:, 1]); u[free] += x[:, 0] + dl * x[:, 1]; lam += dl
        if not ok:
            u[:] = u0; lam = hist[-1][1]; target -= inc; inc *= .5
            if inc < .02 * d: log("収束せず"); break
            continue
        ep, al = ep2, al2; now = (al.reshape(nel, 8).max(1) > 1e-4) & ~np.isfinite(first); first[now] = lam; a = np.sort(al)[::-1]; n4 = max(1, int(round(8.0 / (h**3 / 8)))); hist.append((float(F @ u), float(lam), float(a[min(n4, len(a) - 1)]), int(pl.sum())))
        log(f"  変位 {target / d:5.2f} 倍率 {lam:.4f} 塑性点 {int(pl.sum())} ひずみ(8mm³) {hist[-1][2]:.4f} 反復 {it}")
        if k > 2: inc = d * (.5 if target < 4 * d else 1.0)
        if len(hist) > 6 and (hist[-1][1] - hist[-3][1]) / hist[-1][1] < .004: break
    solver.free_memory(everything=True)
    return dict(first_yield_gp=float(lam_y), collapse=float(hist[-1][1]), flat=bool(len(hist) > 6 and (hist[-1][1] - hist[-3][1]) / hist[-1][1] < .01), compliance=float(c1), hist=hist, first=first)


def main():
    if sys.argv[1] == "bench":
        # 固定端: 全部止める / 軸方向だけ止める(上下は中央の線、横は1点の列だけ。梁理論の条件)。引張は厳密解 σy·断面積
        for n in (4, 8):
            for kind in ("引張", "曲げ・軸だけ固定", "曲げ・全部固定"):
                h = 8.0 / n; L, bw, hh = 48.0, 8.0, 8.0; mat = np.ones((int(L / h), n, n), bool); nodes = np.arange(np.prod([x + 1 for x in mat.shape])).reshape([x + 1 for x in mat.shape])
                F = np.zeros(nodes.size * 3); ww = np.outer(*[np.r_[.5, np.ones(m - 1), .5] for m in mat.shape[1:]]).ravel(); F[nodes[-1].ravel() * 3 + (0 if kind == "引張" else 2)] = (1 if kind == "引張" else -1) * ww / ww.sum()
                fx = (nodes[0].ravel()[:, None] * 3 + np.arange(3)).ravel() if "全部" in kind else np.concatenate([nodes[0].ravel() * 3, nodes[0][:, n // 2] * 3 + 2, nodes[0][n // 2, :] * 3 + 1])
                exact = SY * bw * hh if kind == "引張" else SY * bw * hh**2 / (4 * L); edof = fem._build_edof(*mat.shape).astype(np.int64); r = run(edof, np.setdiff1d(np.arange(F.size), fx), F.size, F, h, log=lambda *a: None)
                print(f"{kind} 要素 {n} 個/高さ: つぶれ {r['collapse']:.2f} N、理論 {exact:.2f} N、比 {r['collapse'] / exact:.3f} 平ら {r['flat']}", flush=True)
        return
    case, path, out = sys.argv[1:4]; fac = int(sys.argv[4]) if len(sys.argv) > 4 else 2; t0 = time.time(); p = T.load_case(case, None if case in cases4.NEW else "A"); d = np.load(path)
    v, f = finalize.finalize(np.asarray(d["vertices"], float), np.asarray(d["faces"], np.int64), p.keep_shapes, p.exclude_shapes); s = T.fine_setup(p, v, f, fac); mat, tb, cond, h = s["material"], s["table"], s["cond"], float(s["fine"].spacing)
    F = sum(tb.load_vector([x], cond.forces[i]) for i, x in enumerate(cond.load_faces)); m = fem.Model(*mat.shape, fixed_dofs=tb.fixed_dofs(cond.fixed_faces), load=F, extra_fixed_dofs=anchor.floating_dofs(mat), active_mask=mat)
    el = np.flatnonzero(mat.ravel()); r = run(np.asarray(m.edof)[el].astype(np.int64), m.free, m.ndof, np.asarray(F, float), h, log=lambda *a: print(*a, flush=True)); p.cleanup()
    np.savez_compressed(Path(out).with_suffix(".npz"), first=r.pop("first"), cell=np.stack(np.unravel_index(el, mat.shape), 1), origin=np.asarray(s["fine"].origin, float), spacing=h)
    r.update(case=case, shape=str(path), spacing=h, cells=int(len(el)), load_N=float(np.linalg.norm(cond.forces[0])), seconds=round(time.time() - t0)); Path(out).write_text(json.dumps(r, ensure_ascii=False), encoding="utf-8"); print("RESULT", {k: v for k, v in r.items() if k != "hist"}, flush=True)


if __name__ == "__main__":
    main()

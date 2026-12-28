"""仕上げで使う随伴感度。表面の各点を外へ動かすと、部材域の応力の p ノルム(傾き 0〜AL° の全方向)がいくら下がるかを返す。
式は lanes/tilt/r3/ls/core.py の adjoint_sensitivity_cone(検査は test_adjoint_cone.py)と同じ。違いは、分解を使い回すことと、表面の面ごとに返すこと。"""
import numpy as np
import fixmem, tiltlib
from duocad.topopt import fem, stress
P_NORM = 10.0      # 自分で置いた値


def _gate(n):
    """LAB_GATE(鍵のファイル)があるとき: 20 万自由度を超える直接法は 1 つずつ、空きメモリが足りるまで待って始める。戻り = 閉じると次へ譲る鍵(要らなければ None、10 分待っても空かなければ False = 反復法で解く)。
    必要な量は 1 自由度 13 KB とみる(34.8 万で 4.2 GB だった)。GPU の無い ThinkPad 用: 反復法を CPU で回すと 1 回 600〜800 秒、直接法は 15〜24 秒。"""
    import os, sys
    if n <= 200_000 or n > fixmem.BIG: return None
    if sys.platform == "darwin":      # Mac: 同時に 2 つまで。鍵は解き終わるまで持つ(1 回 27 秒。反復法は 155 秒)
        import fcntl, time; F = [open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "../../runs", f"gate{i}.lock"), "a+") for i in (0, 1)]
        for _ in range(1200):
            for f in F:
                try: fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB); return f
                except OSError: pass
            time.sleep(0.5)
        return False
    if not os.environ.get("LAB_GATE"): return None
    import memguard, msvcrt, time
    f = open(os.environ["LAB_GATE"], "a+"); held = False
    for _ in range(1200):
        if not held:
            try: f.seek(0); msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1); held = True
            except OSError: pass
        if held and memguard._avail() > n * 13e3 / 1e9 + 1.8: return f
        time.sleep(0.5)
    f.close(); return False


class Sol:
    """剛性行列の分解 1 回で、右辺を何度でも解く。自由度が fixmem.BIG を超えたら、行列を組み立てない反復法で毎回解く(tiltlib.pardiso_solve と同じ振り分け・同じ残差の検算)。"""
    def __init__(self, m, mat):
        import scipy.sparse as sp
        self.m, self.d, self.big = m, mat.astype(float), len(m.free) > fixmem.BIG
        gate = _gate(len(m.free))
        if gate is False: self.big = True
        if self.big: return
        if tiltlib._PARDISO is None: import pypardiso; tiltlib._PARDISO = pypardiso.PyPardisoSolver(mtype=2)
        self.full = m.assemble(self.d, stress.PENAL).tocsr()[m.free][:, m.free]; self.kf = sp.triu(self.full, format="csr"); self.kf.sort_indices(); tiltlib._PARDISO.factorize(self.kf)
        self.gate = gate
        if gate and __import__("sys").platform == "win32": gate.close()      # 分解が済めばメモリは確保済み。次の計算は、残りの空きを見て始める

    def solve(self, rhs):
        if self.big: return np.atleast_2d(fixmem._iter(self.m, self.d, np.atleast_2d(rhs)))
        fr = self.m.free; x = np.asarray(tiltlib._PARDISO.solve(self.kf, np.ascontiguousarray(rhs[:, fr].T))).reshape(len(fr), -1).T; out = np.zeros((len(rhs), self.m.ndof)); out[:, fr] = x
        for i in range(len(rhs)):
            r = np.linalg.norm(self.full @ x[i] - rhs[i, fr]) / max(np.linalg.norm(rhs[i, fr]), 1e-300)
            if not r <= fem.SOLVE_RESIDUAL_TOL: raise RuntimeError(f"pardiso 残差 {r:.2e}")
        return out

    def free(self):
        if not self.big: tiltlib._PARDISO.free_memory(everything=False); self.full = self.kf = None
        if getattr(self, "gate", None): self.gate.close(); self.gate = None


def sens(m, mat, reg, fine, U, so, sf, al, n_az=8, p=P_NORM, tilt=1.0):
    """戻り dict(pts 全部の露出面の中心, s その面の内側のセルに 1 mm3 足したとき下がる J [MPa/mm3], J [MPa], a 面 1 枚の面積)。"""
    h = float(fine.spacing); W, meta = tiltlib.cone_weights(15.0, 5.0, n_az); th = np.array([x[0] for x in meta]); W = (W * np.where(th > 0, tilt, 1.0)[:, None])[th <= al + 1e-6]; D = fem.elasticity_matrix(m.E, m.nu); flat = np.flatnonzero((mat & reg).ravel()); edof = m.edof[flat]; ue = U[:, edof]; pad = np.pad(mat, 1); idx = np.unravel_index(flat, mat.shape); rows = []
    for q, pt in enumerate(stress._FACE_POINTS):
        ax, st = q // 2, (-1 if q % 2 == 0 else 1); nb = [i + 1 for i in idx]; nb[ax] = nb[ax] + st; ex = ~pad[tuple(nb)]
        if ex.any(): DB = D @ stress._strain_displacement_at(*pt); rows.append((ex, DB, (ue[:, ex] @ DB.T) * sf))
    vm = [np.concatenate([stress.von_mises(np.einsum("kb,bnc->knc", W[i:i + 4], t)) for i in range(0, len(W), 4)]) for _, _, t in rows]; vmax = max(float(x.max()) for x in vm); J = vmax * sum(float(((x / vmax) ** p).sum()) for x in vm) ** (1.0 / p); g = np.zeros((3, m.ndof))
    for (ex, DB, t), x in zip(rows, vm):
        gb = np.zeros_like(t)
        for i in range(0, len(W), 4):
            a, b, c, d, e, z = np.moveaxis(np.einsum("kb,bnc->knc", W[i:i + 4], t), -1, 0); vv = x[i:i + 4]; dv = np.stack([2 * a - b - c, 2 * b - c - a, 2 * c - a - b, 6 * d, 6 * e, 6 * z], -1) / (2 * np.maximum(vv, 1e-12)[..., None]); gb += np.einsum("kb,knc->bnc", W[i:i + 4], ((vv / J) ** (p - 1.0))[..., None] * dv)
        for b in range(3): np.add.at(g[b], edof[ex], (gb[b] @ DB) * sf)
    g[:, m.fixed] = 0.0; lam = so.solve(g); act = np.flatnonzero(mat.ravel()); ed = m.edof[act]; val = sum(np.einsum("ij,jk,ik->i", lam[b][ed], m.ke, U[b][ed]) for b in range(3)) * (m.E - m.emin) / h ** 3      # −dJ/d(体積)。材料を実際に足す・削るときの 1 次の値なので、PENAL は掛けない
    ids = np.unravel_index(act, mat.shape); pts, ss, nr = [], [], []
    for q in range(6):
        ax, st = q // 2, (-1 if q % 2 == 0 else 1); nb = [i + 1 for i in ids]; nb[ax] = nb[ax] + st; ex = ~pad[tuple(nb)]; c = np.stack([i[ex] for i in ids], 1) + 0.5; c[:, ax] += 0.5 * st; pts.append(np.asarray(fine.origin) + c * h); ss.append(val[ex]); e = np.zeros((int(ex.sum()), 3)); e[:, ax] = st; nr.append(e)
    return dict(pts=np.concatenate(pts), s=np.concatenate(ss), J=J, a=h * h, nrm=np.concatenate(nr))

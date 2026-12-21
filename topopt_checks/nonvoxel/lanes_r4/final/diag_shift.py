"""原点をずらすと安全率が下がる形で、応力の高い面がどこにあるか・判定から外れる範囲(固定荷重の1層と保持)がどう変わるかを出す。
    python diag_shift.py <題材> <npz> [原点の番号,...]      lanes/tilt の .venv
"""
import sys
from pathlib import Path
import numpy as np
HERE = Path(__file__).resolve().parent; LAB = HERE.parents[1]
sys.path.insert(0, str(HERE)); sys.path.insert(0, str(LAB / "lanes/widthshift/r3")); import cases4, fixmem, shiftlib  # noqa: E402
sys.path.insert(0, str(LAB / "ref")); import score, score2, keepout  # noqa: E402
fixmem.install()
for k, v in cases4.NEW.items(): score.CASES[k] = (v["model"], v["kw"])
z = keepout.zones; keepout.zones = lambda c, t: [] if c in cases4.NEW else z(c, t)
score.evaluate_off_axis_sf = lambda *x, **k: {"worst_tilted_sf": None}
from duocad.topopt import final_check as F, stress as ST  # noqa: E402
SHIFTS = ((0.0, 0.0, 0.0), (0.2, 0.3, 0.1), (0.35, 0.15, 0.4), (0.1, 0.45, 0.25))
orig = F._strength; REC = []; EV = ST.exposed_face_von_mises
def strength(material, region, keep, layer, fine, fixed, load, conditions, target, solver=None):
    G = {}
    def ev(model, disp, mat, scale, cells=None, **kw):
        r = EV(model, disp, mat, scale, cells=cells, **kw)
        if "all" not in G: G["all"] = np.nan_to_num(EV(model, disp, mat, scale, cells=mat), nan=0.0).max(-1)
        return r
    ST.exposed_face_von_mises = ev
    try: r = orig(material, region, keep, layer, fine, fixed, load, conditions, target, solver)
    finally: ST.exposed_face_von_mises = EV
    REC.append((r, G["all"], region, keep, layer, fine, material)); return r
F._strength = strength
def cl(vm, fine, n=5, R=4.0):
    idx = np.argsort(vm.ravel())[::-1][:1500]; p = np.asarray(fine.origin) + (np.array(np.unravel_index(idx, vm.shape)).T + .5) * fine.spacing; left = np.arange(len(p)); out = []
    while len(left) and len(out) < n:
        a = left[0]; d = np.linalg.norm(p[left] - p[a], axis=1) < R
        if vm.ravel()[idx[a]] <= 0: break
        out.append((p[a], float(vm.ravel()[idx[a]]), int(d.sum()))); left = left[~d]
    return out
def at(m, fine, p):
    i = tuple(np.clip(np.floor((p - np.asarray(fine.origin)) / fine.spacing).astype(int), 0, np.array(m.shape) - 1)); return m[i]
if __name__ == "__main__":
    case, npz = sys.argv[1:3]; which = [int(i) for i in sys.argv[3].split(",")] if len(sys.argv) > 3 else [0, 2]
    q = np.load(npz); R = {}
    for i in which:
        REC.clear()
        with shiftlib.shifted_grid(*SHIFTS[i]): r = score2.score2(case, q["vertices"], q["faces"])
        for j, x in enumerate(REC):
            s, a, reg, keep, lay, fine, mat = x; R[i, j] = x
            print(f"{case} 原点{i} h {fine.spacing:.3f} SF {s['safety_factor']:.3f} 部材域の外 {(mat & keep).sum()*fine.spacing**3:.0f}(保持) {(mat & lay).sum()*fine.spacing**3:.0f}(1層) mm3 高い所", [(np.round(p, 1).tolist(), round(v, 1), n) for p, v, n in cl(np.where(reg, a, 0), fine)], flush=True)
    a, b = which[0], which[-1]
    for j in range(2):
        if (a, j) not in R or (b, j) not in R: continue
        s0, v0, r0, k0, l0, f0, m0 = R[a, j]; s1, v1, r1, k1, l1, f1, m1 = R[b, j]
        for p, v, n in cl(np.where(r1, v1, 0), f1, 3):
            c = np.linalg.norm(np.stack(np.meshgrid(*[np.arange(x) for x in v0.shape], indexing="ij"), -1) * f0.spacing + np.asarray(f0.origin) + .5 * f0.spacing - p, axis=-1) < 1.2
            print(f"  h {f1.spacing:.2f} 原点{b}の高い所 {np.round(p,1).tolist()} {v:.1f} MPa ← 原点{a}では 材料 {bool(at(m0,f0,p))} 保持 {bool(at(k0,f0,p))} 1層 {bool(at(l0,f0,p))} 半径1.2 mm の最大 {v0[c].max():.1f} MPa(部材域だけなら {np.where(r0, v0, 0)[c].max():.1f})", flush=True)

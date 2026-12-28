"""完成形で安全率を決めている所(判定の上位の面積を占める面、0°、h/5 の格子)が、設計空間のふさがれた角か、ふさがれた平らな面か、自由な面かを数える。
    python diag_hot.py <出力.json> <タグ>...     lanes/coresdf の .venv
    余地 = 仕上げが使う phi_design(設計空間の縁までの距離、mm)。割合 = 半径 3 mm の球のうち設計空間の割合。平らな面 0.5、直角の内向きの角 0.75。
"""
import json, math, os, sys
from pathlib import Path
import numpy as np
import scipy.ndimage as ndi
HERE = Path(__file__).resolve().parent; LAB = HERE.parents[1]; sys.path.insert(0, str(HERE)); import cases4, fixmem  # noqa: E402
sys.path.insert(0, str(LAB / "lanes/coresdf/r3")); import core, geo, judge, fastfem, widthloc, sdf_v2  # noqa: E402,F401
keep = list(sys.path); sys.path.insert(0, str(LAB / "lanes/tilt/r3")); import tiltlib; sys.path[:] = keep; fixmem.install()  # noqa: E402
for k, v in cases4.NEW.items(): core.CASES[k] = (v["model"], v["kw"])
import shaveG as G  # noqa: E402
from duocad.topopt import fem, anchor, stress  # noqa: E402
DIRS = (HERE.parent / "loop/mac/out", HERE / "out"); BLOCK, CORNER = 0.5, 0.62      # ふさがれている余地(mm)、角とみなす割合。自分で置いた値


def hot(case, v, f, k=5):
    c = judge.case_at(case, 1); v, f = judge.finalized(case, v, f); cx = G.context(c.prob); s = tiltlib.fine_setup(c.prob, v, f, k); fine, mat, tb, cond = s["fine"], s["material"], s["table"], s["cond"]
    f0 = sum(tb.load_vector([x], cond.forces[i]) for i, x in enumerate(cond.load_faces)); m = fem.Model(*mat.shape, fixed_dofs=tb.fixed_dofs(cond.fixed_faces), load=f0, extra_fixed_dofs=anchor.floating_dofs(mat), active_mask=mat)
    X, _ = tiltlib.solve3(m, mat, np.stack([f0, *tiltlib.tilted_loads(tb, cond.load_faces, cond.forces)]), "pardiso"); T, ids = tiltlib.exposed_face_tensors(m, X, mat, s["region"], stress.UnitScale(element_mm=float(fine.spacing), load_n=1.0, youngs_modulus_mpa=float(cond.youngs_modulus_mpa), solved_load=1.0, solved_youngs_modulus=float(m.E)))
    vm = stress.von_mises(T[0]); face = ids % 6; x = np.stack(np.unravel_index(ids // 6, mat.shape), 1) + 0.5; x[np.arange(len(x)), face // 2] += np.where(face % 2 == 0, -0.5, 0.5); P = np.asarray(fine.origin) + x * float(fine.spacing)
    n = tiltlib.top_count(fine.spacing); o = np.argsort(vm)[::-1][:n]; top = vm[o[-1]]; p = P[o]
    q = 3; pd = ndi.zoom(np.asarray(cx.phi_design, float), q, order=1, grid_mode=True, mode="nearest"); h = cx.h / q; pd = np.pad(pd, 8, constant_values=-1.0); org = np.asarray(cx.grid.origin) - 8 * h
    R = int(math.ceil(3.0 / h)); b = np.stack(np.meshgrid(*[np.arange(-R, R + 1)] * 3, indexing="ij"), -1).reshape(-1, 3); b = b[(b ** 2).sum(1) <= (3.0 / h) ** 2]; i = np.floor((p - org) / h).astype(int); cl = lambda j: tuple(np.clip(j, 0, np.array(pd.shape) - 1).T)
    room = pd[cl(i)]; fr = np.array([(pd[cl(a + b)] > 0).mean() for a in i]); bl = room < BLOCK; co = bl & (fr >= CORNER)
    return dict(sf=float(cond.allowable_mpa / top), n=int(n), corner=float(co.mean()), flat=float((bl & ~co).mean()), free=float((~bl).mean()), at=p[0].round(1).tolist(), room=float(np.median(room)), frac=float(np.median(fr)))


if __name__ == "__main__":
    dst = Path(sys.argv[1]); rows = json.loads(dst.read_text(encoding="utf-8")) if dst.exists() else {}
    for tag in sys.argv[2:]:
        if tag in rows: continue
        d = next((x for x in DIRS if (x / f"{tag}.npz").exists()), None)
        if d is None: print(tag, "形が無い"); continue
        z = np.load(d / f"{tag}.npz")
        try: rows[tag] = hot(tag.split("_")[1], np.asarray(z["vertices"], float), np.asarray(z["faces"]))
        except Exception as e: rows[tag] = dict(error=f"{type(e).__name__}: {e}"[:200])  # noqa: BLE001
        dst.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8"); print(tag, {x: (round(y, 2) if isinstance(y, float) else y) for x, y in rows[tag].items()}, flush=True)

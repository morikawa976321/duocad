"""採点の露出面応力の上位の位置を出す(採点と同じ関数を呼び直す)。"""
import sys, json, numpy as np
sys.path.insert(0, str(__import__('pathlib').Path(__file__).resolve().parents[1]))
from tetopt import case as cs
score = cs.score
from duocad.topopt import final_check, acceptance, stress
cap = {}
orig = final_check._strength
def wrapped(material, region, keep, layer, fine, fixed, load, conditions, target, solver=None):
    model, _d, disp, scale, _r = acceptance.solve_material(material, fine, fixed, load,
        youngs_modulus_mpa=conditions.youngs_modulus_mpa, solver=conditions.solver if solver is None else solver)
    faces = stress.exposed_face_von_mises(model, disp, material, scale, cells=region)
    cap.update(faces=faces, fine=fine, shape=material.shape)
    return orig(material, region, keep, layer, fine, fixed, load, conditions, target, solver)
final_check._strength = wrapped
case, path = sys.argv[1], sys.argv[2]
d = np.load(path)
res = score.score(case, d['vertices'], d['faces'])
print({k: res.get(k) for k in ['valid', 'volume_mm3', 'safety_factor', 'top_area_mpa', 'peak_mpa']})
f = cap['faces'].reshape(-1); fine = cap['fine']; h = fine.spacing
ok = np.isfinite(f); idx = np.flatnonzero(ok); vals = f[idx]
order = np.argsort(vals)[::-1]
cells = np.array(np.unravel_index(idx // 6, cap['shape'])).T
pos = np.array(fine.origin) + (cells + 0.5) * h
side = idx % 6
off = np.zeros((len(idx), 3)); off[np.arange(len(idx)), side // 2] = np.where(side % 2 == 0, -0.5, 0.5) * h
pos = pos + off
print('top faces (mpa, pos):')
for k in order[:12]:
    print(f'  {vals[k]:6.2f}  {pos[k].round(1)}')
for q in [0.5, 0.75, 0.9, 0.99]:
    print(f'  quantile {q}: {np.quantile(vals, q):.2f} MPa')
np.savez(path.replace('.npz', '.facestress.npz'), pos=pos, vals=vals)

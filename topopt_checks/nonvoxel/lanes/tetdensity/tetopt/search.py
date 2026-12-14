"""1 条件の提出物を作る(コマンド 1 つ): 粗い四面体で SIMP → 材料の周りを切り出して 1:8 細分 → 体積を変えて SIMP・抽出・採点を
繰り返し、安全率が目標を割らない最小の体積を選ぶ。

    .venv/Scripts/python.exe -u -m tetopt.search <case> --vt0 <設計部の体積 mm3>
"""
from __future__ import annotations

import argparse
import json
import shutil
import time
from pathlib import Path

import numpy as np

from . import case as cs, extract, simp, tetmesh

ROOT = Path(__file__).resolve().parents[1]
KEYS = ['valid', 'reasons', 'volume_mm3', 'safety_factor', 'peak_mpa', 'sf_tilt15_worst', 'min_width_mm', 'thin_points',
        'medial_points', 'neck_suspects']


def tilt_dirs(c, angle):
    u = c.forces[0] / np.linalg.norm(c.forces[0])
    e1 = np.cross(u, [1, 0, 0] if abs(u[0]) < 0.8 else [0, 1, 0])
    e1 /= np.linalg.norm(e1)
    e2 = np.cross(u, e1)
    return tuple((angle, s * e) for e in (e1, e2) for s in (1, -1))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('case')
    ap.add_argument('--vt0', type=float, required=True)
    ap.add_argument('--sf-target', type=float, default=2.1)
    ap.add_argument('--rounds', type=int, default=4)
    ap.add_argument('--eta-e', type=float, default=0.75)
    ap.add_argument('--r1', type=float, default=None)
    ap.add_argument('--r2', type=float, default=None)
    ap.add_argument('--edge1', type=float, default=3.0)
    ap.add_argument('--tilt', type=float, default=0.0)
    ap.add_argument('--tilt-weight', type=float, default=0.3)
    ap.add_argument('--tag', default='')
    ap.add_argument('--stress-k', type=float, default=0.0)
    ap.add_argument('--wall-slab', action='store_true')
    ap.add_argument('--seat', type=float, default=0.0, help='穴の座面の円柱の半径/穴の半径(0 で空けない)')
    args = ap.parse_args()
    t0 = time.perf_counter()
    log = lambda *a: print(f'[{time.perf_counter() - t0:6.0f}s]', *a, flush=True)
    c = cs.load(args.case)
    tetmesh.SEAT_RATIO = args.seat
    tetmesh.WALL_SLAB = args.wall_slab
    extra = tilt_dirs(c, args.tilt) if args.tilt > 0 else ()
    weights = [1.0] + [args.tilt_weight] * len(extra) if extra else None
    r1 = args.r1 or max(4.0, 1.3 * c.min_width_mm)
    r2 = args.r2 or max(4.0, 1.3 * c.min_width_mm)
    common = dict(extra_dirs=extra, weights=weights, eta_e=args.eta_e, log=log)
    m1 = tetmesh.build(c, edge_mm=args.edge1)
    log(f'level1 r={r1} vt={args.vt0}')
    o1 = simp.optimize(c, m1, args.vt0, radius=r1, iters=60, **common)
    # 孤立する支持ボディは、最小幅の管(材料 1 で固定)で荷重側の塊へつなぐ
    segs = tetmesh.bridge_segments(c, m1, o1['rho'])
    tube_r = 0.5 * c.min_width_mm + 0.25
    for p, q in segs:
        log(f'bridge {p.round(1)} -> {q.round(1)} length {np.linalg.norm(q - p):.1f} radius {tube_r}')
    sel = tetmesh.grow(m1, (o1['rho'] > 0.05) | m1.keep | tetmesh.near_segments(m1.centroids, segs, tube_r + 2), 2)
    m2 = tetmesh.refine(c, tetmesh.crop(m1, sel))
    m2.keep |= tetmesh.near_segments(m2.centroids, segs, tube_r) & ~m2.void
    x = np.repeat(o1['x'][sel], 8)
    out_dir = ROOT / 'work' / f'{args.case}{args.tag}'
    out_dir.mkdir(parents=True, exist_ok=True)
    vt, prev, rows = args.vt0, None, []
    for k in range(args.rounds):
        first = k == 0
        log(f'level2 round {k} r={r2} vt={vt:.0f}')
        o2 = simp.optimize(c, m2, vt, x0=x, radius=r2, iters=40 if first else 25, move=0.1, stress_k=args.stress_k,
                           betas=((0, 4), (10, 8), (25, 16), (35, 32)) if first else ((0, 16), (10, 32)), **common)
        x = o2['x']
        v, f, info = extract.surface(c, m2, o2['rho'], o2['el'].vol, log=log)
        path = out_dir / f'vt{vt:.0f}.npz'
        np.savez(path, vertices=v, faces=f)
        np.savez(path.with_suffix('.design.npz'), nodes=m2.nodes, tets=m2.tets, keep=m2.keep, void=m2.void,
                 rho=o2['rho'])
        res = cs.score.score(args.case, v, f)
        res.update(vt=vt, extract=info, eta_e=args.eta_e, r1=r1, r2=r2, tilt=args.tilt, stress_k=args.stress_k, seat=args.seat,
                   wall_slab=args.wall_slab)
        path.with_suffix('.score.json').write_text(json.dumps(res, ensure_ascii=False, indent=1, default=float))
        log('score', json.dumps({k2: res.get(k2) for k2 in KEYS}, ensure_ascii=False, default=float))
        rows.append((vt, res, path))
        sf = res.get('safety_factor')
        if sf is None:
            break
        # 安全率 ∝ vt^a。2点あれば a を測り、無ければ 1.2 と置く
        a = 1.2
        if prev is not None and prev[1] > 0 and abs(np.log(vt / prev[0])) > 1e-3:
            a = float(np.clip(np.log(sf / prev[1]) / np.log(vt / prev[0]), 0.5, 3.0))
        prev = (vt, sf)
        if res['valid'] and sf < args.sf_target * 1.05:
            break
        vt = float(vt * (args.sf_target / sf) ** (1 / a))
    ok = [r for r in rows if r[1]['valid']]
    if ok:
        best = min(ok, key=lambda r: r[1]['volume_mm3'])
        sub = ROOT / 'submissions' / f'{args.case}.npz'
        sub.parent.mkdir(exist_ok=True)
        shutil.copy(best[2], sub)
        shutil.copy(best[2].with_suffix('.score.json'), sub.with_suffix('.score.json'))
        log(f'best vt={best[0]:.0f} volume={best[1]["volume_mm3"]:.0f} sf={best[1]["safety_factor"]:.3f} -> {sub}')
    else:
        log('no valid candidate')


if __name__ == '__main__':
    main()

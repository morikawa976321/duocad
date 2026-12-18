"""今の方式(peel)の完成形に、幅不足の中軸点へ球を足す後処理だけを掛ける(v2 の width_fix を移したときの効きを見る)。

使い方: <python> r3/peelfix.py <case> <入力.npz> <出力.npz> [--rounds 3]
各回: finalize → 採点と同じ中軸判定(widthloc.medial_widths)で不足点を拾う → 半径 0.5*要求+0.30 mm の球を足す(manifold3d の和)。
球は設計空間を気にせず足す(はみ出しは score2 の outside_design_space で見える)。書き出すのは finalize 済み(除外を引いた)の形。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "r3"))
sys.path.insert(0, str(ROOT / "topopt_checks" / "sdf_remodel"))
sys.path.insert(0, str(ROOT))

import manifold3d as m3  # noqa: E402

import widthloc  # noqa: E402
from bench_common import load_problem  # noqa: E402
from run_sdf import CASES  # noqa: E402
from duocad.topopt import finalize  # noqa: E402


def man(v, f):
    return m3.Manifold(m3.Mesh(vert_properties=np.asarray(v, np.float32), tri_verts=np.asarray(f, np.uint32)))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("case")
    ap.add_argument("src")
    ap.add_argument("dst")
    ap.add_argument("--rounds", type=int, default=3)
    ap.add_argument("--grow", type=float, default=0.0, help="3 回目以降の球の半径を、回ごとにこの mm ずつ太くする(除外の壁で切られて残る不足点への対策)")
    a = ap.parse_args()
    model, kw = CASES[a.case]
    prob = load_problem(model, target_safety_factor=2.0, **kw)
    try:
        req = float(prob.resolved.min_width.requested_mm)
        sp = float(prob.prepared.space.grid.spacing)
        d = np.load(a.src)
        cur = man(d["vertices"], d["faces"])
        pts_all = np.zeros((0, 3))
        for k in range(a.rounds + 1):
            g = cur.to_mesh()
            v, f = np.asarray(g.vert_properties, float)[:, :3], np.asarray(g.tri_verts, np.int64)
            fv, ff = finalize.finalize(v, f, prob.keep_shapes, prob.exclude_shapes)
            w, c, h = widthloc.medial_widths(fv, ff, sp, req)
            strict = w < req - 0.5 * h
            vol = float(man(fv, ff).volume())
            print(f"round {k}: volume {vol:.0f} medial {len(w)} thin {int((w < req - h).sum())} thin_strict {int(strict.sum())} "
                  f"min {w.min():.2f}", flush=True)
            if not strict.any() or k == a.rounds:
                break
            new = c[strict]
            # 1 mm の格子で間引いて球の数を減らす
            key = np.unique(np.round(new / 1.0).astype(int), axis=0)
            new = key.astype(float) * 1.0
            pts_all = np.vstack([pts_all, new])
            r = 0.5 * req + 0.30 + a.grow * max(k - 1, 0)
            balls = [m3.Manifold.sphere(r, 16).translate(tuple(p)) for p in new]
            cur = m3.Manifold.batch_boolean([cur] + balls, m3.OpType.Add)
        # finalize 済み(除外を引いた)形を書く。score2 の小型題材は除外を引かず、球が除外域へ出ると失格になるため
        np.savez_compressed(a.dst, vertices=fv, faces=ff)
    finally:
        prob.cleanup()


if __name__ == "__main__":
    main()

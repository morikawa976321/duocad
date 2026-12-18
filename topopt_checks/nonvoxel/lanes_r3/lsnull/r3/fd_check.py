"""応力の p ノルム J の随伴感度 G(core.adjoint_sensitivity)を、セル1個の除去・追加の有限差分で確かめる。

    .venv/Scripts/python.exe r3/fd_check.py <case> [--n 40] [--iters 12]

状態は 2 回目と同じ手順(2 mm 段 → 1 mm 段を iters 反復)で作る。予測は G/PENAL(SIMP の ρ^3 の微分を線形剛性の
1 次差に直す)。実測は、そのセルだけ外した(足した)形で FEM を解き直した J と上位 4 mm² の応力 top の差。
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np
from scipy import ndimage
from scipy.stats import spearmanr

sys.path.insert(0, str(Path(__file__).resolve().parent / "ls"))
import core  # noqa: E402
import judge  # noqa: E402
import lsopt  # noqa: E402
import run2  # noqa: E402
from duocad.topopt import stress  # noqa: E402

OUT = Path(__file__).resolve().parent / "out"


def build_state(name: str, iters: int, log):
    f = OUT / f"fd_state_{name}_{iters}.npy"
    c2 = judge.case_at(name, 2)
    if f.exists():
        return c2, np.load(f)
    c1 = judge.case_at(name, 1)
    psi = lsopt.init_psi(lsopt.hull_mask(c1), 1.0)
    psi, q = run2.evolve(c1, psi, 12, log, last=True)
    psi = run2.resample(psi, 1, 2, c2.fine.shape)
    psi[c2.keep] = -1.0
    psi[~c2.domain] = 1.0
    psi, _q = run2.evolve(c2, psi, iters, log, q=q)
    np.save(f, psi)
    return c2, psi


def pick(vals, n):
    """値の順位で n 個を等間隔に選ぶ。"""
    order = np.argsort(vals)
    return order[np.unique(np.linspace(0, len(vals) - 1, n).round().astype(int))]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("case")
    ap.add_argument("--n", type=int, default=40)
    ap.add_argument("--iters", type=int, default=12)
    a = ap.parse_args()
    t0 = time.time()

    def log(s):
        print(f"[{time.time() - t0:6.1f}s] {s}", flush=True)

    c2, psi = build_state(a.case, a.iters, log)
    mat, ok = run2.project(c2, psi)
    base = core.strength(c2, mat, adjoint=True)
    G, J0, top0 = base["sens"], base["J"], base["top"]
    log(f"状態: 材料 {int(mat.sum())} セル vol={mat.sum() * c2.fine.spacing ** 3:.0f} sf={base['sf']:.3f} "
        f"top={top0:.2f} J={J0:.2f} (J/top={J0 / top0:.2f})")
    known = np.isfinite(G)
    surf = known & ndimage.binary_dilation(~mat)
    # 除去: 表面の材料セル
    idx = np.argwhere(surf)
    gv = G[surf]
    rows = []
    for k in pick(gv, a.n):
        e = tuple(idx[k])
        m2 = mat.copy()
        m2[e] = False
        lab, _ = ndimage.label(m2)
        ids = np.unique(lab[c2.keep])
        if (ids > 0).sum() != 1:
            continue
        r = core.strength(c2, m2, adjoint=True, want_field=False)
        if r.get("sf") is None:
            continue
        rows.append(dict(kind="rem", cell=list(map(int, e)), G=float(G[e]), pred=float(G[e] / stress.PENAL),
                         dJ=r["J"] - J0, dtop=r["top"] - top0))
    # 追加: 材料に接する置ける空セル。感度は最寄りの材料セルの値(velocity の延長と同じ)
    ind = ndimage.distance_transform_edt(~known, return_distances=False, return_indices=True)
    Gx = G[tuple(ind)]
    cand = ndimage.binary_dilation(mat) & ~mat & c2.domain
    idx2 = np.argwhere(cand)
    gv2 = Gx[cand]
    for k in pick(gv2, a.n):
        e = tuple(idx2[k])
        m2 = mat.copy()
        m2[e] = True
        r = core.strength(c2, m2, adjoint=True, want_field=False)
        if r.get("sf") is None:
            continue
        rows.append(dict(kind="add", cell=list(map(int, e)), G=float(Gx[e]), pred=float(-Gx[e] / stress.PENAL),
                         dJ=r["J"] - J0, dtop=r["top"] - top0))
    summ = {}
    for kind in ("rem", "add"):
        R = [r for r in rows if r["kind"] == kind]
        pred = np.array([r["pred"] for r in R]); dJ = np.array([r["dJ"] for r in R]); dt = np.array([r["dtop"] for r in R])
        slope = float(pred @ dJ / max(pred @ pred, 1e-12))
        summ[kind] = dict(n=len(R), spearman_J=float(spearmanr(pred, dJ)[0]), pearson_J=float(np.corrcoef(pred, dJ)[0, 1]),
                          slope_J=slope, spearman_top=float(spearmanr(pred, dt)[0]), slope_top=float(pred @ dt / max(pred @ pred, 1e-12)),
                          sign_agree=float(np.mean(np.sign(pred) == np.sign(dJ))))
        log(f"{kind}: {summ[kind]}")
    res = dict(case=a.case, iters=a.iters, J0=J0, top0=top0, vol=float(mat.sum() * c2.fine.spacing ** 3), sf=base["sf"],
               summary=summ, rows=rows)
    (OUT / f"fd_{a.case}_{a.iters}.json").write_text(json.dumps(res, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()

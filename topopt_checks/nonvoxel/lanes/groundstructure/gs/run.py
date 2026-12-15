"""1 条件を最初から作る: LP で棒を選ぶ → 肉付け → 細格子 FEM で太さ合わせ → メッシュ → submissions/<case>.npz。

    .venv/Scripts/python.exe gs/run.py <case> [--step 3 --max-steps 4 --tilt-sf 1.0 ...]
"""
from __future__ import annotations

import argparse
import json
import math
import pickle
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import ROOT, TARGET_SF, load_case, mesh_from_field  # noqa: E402
from flesh import Flesh, size_members  # noqa: E402
from lp import GroundStructure, milp_truss, simplify_members, tilt_cases  # noqa: E402

# 条件ごとの既定値(REPORT.md の表を作った設定)
PRESETS = {
    "dilution120": dict(step=3, max_steps=4, tilt_sf=0.0, hole_cap=0.0),
    "dilution300": dict(step=3, max_steps=4, tilt_sf=0.0, hole_cap=3.0),
    "path600": dict(step=3, max_steps=4, tilt_sf=1.0, hole_cap=3.0),
    "path3000": dict(step=3, max_steps=4, tilt_sf=1.0, hole_cap=3.0),
}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("case")
    ap.add_argument("--step", type=int)
    ap.add_argument("--max-steps", type=int)
    ap.add_argument("--hole-cap", type=float, help="穴の口の先の禁止域を横に広げる距離 mm(0 は穴の軸に沿った柱だけ)")
    ap.add_argument("--tilt-sf", type=float, help="15°傾いた荷重に課す安全率(0 なら傾き荷重を入れない)")
    ap.add_argument("--iters", type=int, default=30)
    ap.add_argument("--k-blend", type=float, default=1.5)
    ap.add_argument("--k-keep", type=float, default=2.0)
    ap.add_argument("--frac", type=float, default=0.05, help="LP の面積が最大のこの割合未満の棒は捨てる")
    ap.add_argument("--lp-prune", action="store_true")
    ap.add_argument("--pool", type=int, default=400)
    ap.add_argument("--milp-time", type=float, default=120.0)
    ap.add_argument("--tilt-guard", type=float, default=0.0, help="FEM で 15° 傾いた荷重にもこの安全率を課す(0 で課さない)")
    ap.add_argument("--members-json", help="gs/out/<case>.json の棒から形だけ作り直す")
    ap.add_argument("--lp-pickle", help="LP の結果を読み直す(LP を飛ばす)")
    ap.add_argument("--out", help="出力 npz(既定 submissions/<case>.npz)")
    args = ap.parse_args()
    pre = dict(PRESETS[args.case])
    for k in ("step", "max_steps", "tilt_sf", "hole_cap"):
        if getattr(args, k) is not None:
            pre[k] = getattr(args, k)
    t0 = time.time()
    case = load_case(args.case)
    out_dir = ROOT / "gs" / "out"
    out_dir.mkdir(parents=True, exist_ok=True)
    try:
        if args.members_json:
            # 保存した棒(位置と半径)から形を作り直すだけ(LP と削除を飛ばす)
            from flesh import evaluate
            d = json.load(open(args.members_json))
            P0 = np.array([m["p0"] for m in d["members"]]); P1 = np.array([m["p1"] for m in d["members"]])
            R0 = np.array([m["r0"] for m in d["members"]]); R1 = np.array([m["r1"] for m in d["members"]])
            ev = evaluate(Flesh(case, pre["hole_cap"]), P0, P1, R0, R1, args.k_blend, args.k_keep)
            print(f"rebuilt: vol {ev['vol']:.0f} sf {ev['sf']}")
            v, f = mesh_from_field(case, ev["G"], ev["mat"])
            np.savez_compressed(args.out, vertices=v, faces=f)
            return
        if args.lp_pickle:
            members = pickle.load(open(args.lp_pickle, "rb"))
        else:
            # LP の棒も肉付けと同じ禁止域(穴とその口の先)を避ける。棒の軸が禁止域を通ると、肉付けで切られて
            # 太らせても断面が増えない(dilution300 で安全率が 1.2 で止まった)
            # (--hole-cap 0 のときは外接箱の中の穴だけを避ける。dilution120 はこの方が軽かった)
            forbid_c = None
            if pre["hole_cap"] > 0:
                fb = Flesh(case, pre["hole_cap"]).forbid
                nx, ny, nz = case.grid.shape
                forbid_c = fb.reshape(nx, 3, ny, 3, nz, 3).any(axis=(1, 3, 5)) & ~case.keep_c
            gs = GroundStructure(case, pre["step"], pre["max_steps"], forbid_c=forbid_c)
            loads, sig = [gs.force], [case.allowable / TARGET_SF]
            if pre["tilt_sf"] > 0:
                loads += tilt_cases(gs.force, 15.0)
                sig += [case.allowable / pre["tilt_sf"]] * 2
            print(f"nodes {len(gs.xyz)} candidates {len(gs.A)}")
            bars, a, q, _ = gs.optimize(loads[:1], sig[:1])  # 列生成は公称荷重だけ。傾き荷重はこの棒の集まりの中で解く
            a_min = math.pi * (case.min_width / 2 + 0.05) ** 2
            if len(loads) > 1:
                gs.method = "highs-ipm"  # 3 荷重 × 1 万本は単体法だと 10 分を超える。内点法は約 20 秒
                a, q, _, _ = gs.solve(bars, loads, sig)
                gs.method = "highs"
            v, live = gs.real_volume(bars, a, a_min)
            bars, a = bars[live], a[live]
            print(f"LP: bars {len(bars)} real vol {v:.0f}")
            if args.lp_prune:
                bars, a, q = gs.prune(bars, loads, sig, a_min)
            members = gs.members(bars, a)
            pickle.dump(members, open(out_dir / f"lp_{args.case}.pkl", "wb"))
        members = simplify_members(members, frac=args.frac)
        print(f"members {len(members)}  ({time.time() - t0:.0f}s)")
        for m in members:
            print(f"   {m[2]:7.2f} {np.round(m[0], 0)} {np.round(m[1], 0)} {m[3]}{m[4]}")
        fl = Flesh(case, pre["hole_cap"])
        best, hist = size_members(fl, members, iters=args.iters, k_blend=args.k_blend, k_keep=args.k_keep,
                                  tilt_min=args.tilt_guard)
        if best is None:
            print("合格する形が無かった")
            G, mat = None, None
            return
        print(f"best it{best['it']} vol {best['vol']:.0f} sf {best['sf']:.3f}")
        v, f = mesh_from_field(case, best["G"], best["mat"])
        out = Path(args.out) if args.out else ROOT / "submissions" / f"{args.case}.npz"
        out.parent.mkdir(parents=True, exist_ok=True)
        np.savez_compressed(out, vertices=v, faces=f)
        P0, P1 = best["P0"], best["P1"]
        json.dump(dict(case=args.case, preset=pre, members=[dict(p0=list(map(float, a)), p1=list(map(float, b)),
                                                                 r0=float(r0), r1=float(r1))
                                                            for a, b, r0, r1 in zip(P0, P1, best["R0"], best["R1"])],
                       history=hist, seconds=round(time.time() - t0, 1)),
                  open(out.with_suffix(".json"), "w"), indent=1)
        print(f"wrote {out} tris {len(f)}  ({time.time() - t0:.0f}s)")
    finally:
        case.prob.cleanup()


if __name__ == "__main__":
    main()

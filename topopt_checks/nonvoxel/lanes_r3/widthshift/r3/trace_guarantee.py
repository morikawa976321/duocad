"""探索の最小幅の保証(min_width.py の R(m))が、完成形のどの工程で破れるかを、塊ごとに追う(問い1-5)。

使い方: python r3/trace_guarantee.py <case> <形.npz(run_shift.py の出力。mask 入り)> <label>
工程: voxel(探索の最終マスクをそのまま箱として) → raw(marching cubes) → smooth(Taubin) → smooth+keep(保持を足す) → final(除外を引く、保存した完成形)
各工程の同じ場所で、向かい合う面の間の弦(aligned chord)の最小を測る。場所は完成形の「要求 - h を割る中軸点」の塊ごとの代表点の近傍(±0.5 mm)。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import shiftlib  # noqa: E402

score = shiftlib.import_ref()
import analyze_width as AW  # noqa: E402
import widthlib as W  # noqa: E402
from duocad.topopt import final_width, finalize, mesh, min_width  # noqa: E402


def run_lengths(mask, axis):
    """各セルを通る、軸方向の連続した材料の長さ(セル数)。材料でないセルは 0。"""
    m = np.moveaxis(mask, axis, 0)
    n = m.shape[0]
    idx = np.arange(n).reshape((n,) + (1,) * (m.ndim - 1))
    start = np.where(~m, idx, -1)
    start = np.maximum.accumulate(start, axis=0)               # 直前の空きセルの添字
    stop = np.where(~m, idx, n)
    stop = np.minimum.accumulate(stop[::-1], axis=0)[::-1]      # 直後の空きセルの添字
    run = np.where(m, stop - start - 1, 0)
    return np.moveaxis(run, 0, axis)


def stage_chord(win, centers, dirs, tmax):
    best = np.inf
    for c in centers:
        La, _, _ = W.aligned_chord(win, c, dirs, tmax, AW.PHI_DEG)
        best = min(best, La)
    return best


def main() -> None:
    case, npz, label = sys.argv[1], sys.argv[2], sys.argv[3]
    d = np.load(npz)
    fv, ff = np.asarray(d["vertices"], float), np.asarray(d["faces"], np.int64)
    mask, origin, h_cell = np.asarray(d["mask"], bool), np.asarray(d["mask_origin"], float), float(d["mask_spacing"])
    prob = score.load_case(case)
    try:
        req = float(prob.resolved.min_width.requested_mm)
        m_cells = int(prob.resolved.min_width.cells)
        keep_cells = prob.prepared.conditions.keep_cells
        keep_shapes = list(prob.keep_shapes)
    finally:
        prob.cleanup()
    res = dict(label=label, case=case, required_mm=req, m_cells=m_cells, stages={}, clusters=[])
    # 探索の保証そのもの: 材料セルが m 立方に覆われるか(保持セルは対象外)
    exempt = keep_cells if keep_cells is not None else np.zeros_like(mask)
    covered = min_width.cube_opening(mask, m_cells) if m_cells > 1 else mask
    res["voxel_uncovered_cells"] = int((mask & ~covered & ~exempt).sum())
    # 保持セルを cube の一部にできる抜け道: 保持セルを除いた材料だけで覆えないセル
    nokeep = mask & ~exempt
    covered_nokeep = min_width.cube_opening(nokeep, m_cells) if m_cells > 1 else nokeep
    runs = np.minimum(np.minimum(run_lengths(mask, 0), run_lengths(mask, 1)), run_lengths(mask, 2))
    res["voxel_material_cells"] = int(mask.sum())
    # 工程ごとのメッシュ
    surf = mesh.build_surface_from_mask(mask)
    place = lambda v: origin + np.asarray(v) * h_cell  # noqa: E731
    stages = {"raw": (place(surf.verts_raw), surf.faces), "smooth": (place(surf.verts_smooth), surf.faces)}
    kv, kf = finalize.finalize(place(surf.verts_smooth), surf.faces, keep_shapes, [])
    stages["smooth+keep"] = (np.asarray(kv, float), np.asarray(kf, np.int64))
    stages["final"] = (fv, ff)
    for k, (v, f) in stages.items():
        res["stages"][k] = dict(volume_mm3=float(mesh.mesh_volume(v, f)))
    # 完成形の塊
    ctx = AW.Context(case)
    inside, grid = W.sample_inside(fv, ff, ctx.spacing)
    m = W.medial_points(inside, grid)
    hs = m["h"]
    thin = m["width"] < req - hs
    P, ww = m["center"][thin], m["width"][thin]
    lab = W.cluster(P, AW.LINK_FACTOR * hs)
    hf = req / AW.FINE_DIV
    fd = W.fib_dirs(200)
    dirs = np.concatenate([fd, -fd])
    tmax = AW.WINDOW_FACTOR * req
    offs = np.array([[a, b, c] for a in (-0.5, 0, 0.5) for b in (-0.5, 0, 0.5) for c in (-0.5, 0, 0.5)])
    # 工程ごとの中軸点(同じ規則 = final_width の中軸、完成形と同じ標本間隔 hs)
    from scipy.spatial import cKDTree
    med = {}
    for stage, (v, f) in stages.items():
        ins, g = W.sample_inside(v, f, ctx.spacing)
        mm = W.medial_points(ins, g)
        med[stage] = (cKDTree(mm["center"]) if len(mm["center"]) else None, mm["width"], mm["h"])
    kk = 3                                   # ボクセルは final_width.measure_voxels と同じく各軸 3 等分して測る
    fine = np.pad(mask, 1)
    for axis in range(3):
        fine = np.repeat(fine, kk, axis=axis)
    fg = W.voxelize.Grid(tuple(origin - h_cell), h_cell / kk, fine.shape)
    mm = W.medial_points(fine, fg)
    med["voxel"] = (cKDTree(mm["center"]) if len(mm["center"]) else None, mm["width"], mm["h"])
    res["global_min_medial_mm"] = {k: (float(w.min()) if len(w) else None) for k, (_, w, _) in med.items()}
    for rank, k in enumerate(sorted(range(lab.max() + 1) if len(P) else [], key=lambda k: ww[lab == k].min())):
        S, wk = P[lab == k], ww[lab == k]
        order = np.argsort(wk)
        sel = order[:4].tolist() + order[:: max(1, len(order) // 6)].tolist()
        rec = dict(id=rank, n_points=int(len(S)), medial_min_mm=float(wk.min()), at=S[order[0]].round(2).tolist(), chord={}, medial_local_min={})
        for stage in ("voxel", "raw", "smooth", "smooth+keep", "final"):
            tree, w, hs_stage = med[stage]
            near = np.unique(np.concatenate(tree.query_ball_point(S, 2.0))) if tree is not None else np.zeros(0, int)
            rec["medial_local_min"][stage] = round(float(w[near].min()), 2) if len(near) else None
            if stage == "voxel":
                continue
            best = np.inf
            v, f = stages[stage]
            for i in sel:
                c = S[i]
                win = W.Window(v, f, c - tmax - 1.5, c + tmax + 1.5, hf, need_D=False)
                best = min(best, stage_chord(win, c + offs, dirs, tmax))
            rec["chord"][stage] = None if not np.isfinite(best) else round(float(best), 2)
        # 探索のマスクで、塊の近く(1.5 mm)の材料セル: 軸方向の連続の最小(セル)と、保持セルに頼って m 立方に覆われているセルの数
        mc = np.argwhere(mask)
        cc = origin + (mc + 0.5) * h_cell
        dnear = cKDTree(S).query(cc)[0] <= 1.5
        sel_cells = mc[dnear]
        if len(sel_cells):
            ix = tuple(sel_cells.T)
            rec["voxel_near_cells"] = int(len(sel_cells))
            rec["voxel_min_run_cells"] = int(runs[ix].min())
            rec["voxel_cells_run_below_m"] = int((runs[ix] < m_cells).sum())
            rec["voxel_cells_reliant_on_keep"] = int((~covered_nokeep[ix] & ~exempt[ix]).sum())
            rec["voxel_keep_cells_near"] = int(exempt[ix].sum())
        res["clusters"].append(rec)
        print(f"c{rank:02d} n={len(S):4d} medial(final) {wk.min():.2f} at {rec['at']}  local medial min by stage {rec['medial_local_min']}  chord {rec['chord']}  voxel run/cells {rec.get('voxel_min_run_cells')}/{rec.get('voxel_near_cells')} reliant_on_keep {rec.get('voxel_cells_reliant_on_keep')}", flush=True)
    out = HERE / "out" / "trace"
    out.mkdir(parents=True, exist_ok=True)
    (out / f"{label}.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print("voxel uncovered cells", res["voxel_uncovered_cells"], "of", res["voxel_material_cells"], "volumes", {k: round(v["volume_mm3"]) for k, v in res["stages"].items()})


if __name__ == "__main__":
    main()

"""採点と同じボクセル解析(0.667 mm、露出面の面中心の上位 4 mm²)を、格子の原点をずらして繰り返す。

    python vox_shift.py <case_npz> [--factor 3] [--json out.json]
final_check.inspect の強度の部分の写し。ずらすのは探索格子(したがって細格子)の原点で、保持・境界層のセル番号は変えない
(除外域が最大 0.3 mm ずれる)。ずらし量は細格子の間隔に対する比 u の組を同じ表にそろえる。
"""
import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, r"<lab>/ref")
import score  # noqa: E402
from duocad.topopt import acceptance, anchor, final_check, stress, voxelize  # noqa: E402

SHIFTS = [(0, 0, 0), (0.5, 0, 0), (0, 0.5, 0), (0, 0, 0.5), (0.5, 0.5, 0.5), (0.25, 0.1, 0.4), (0.8, 0.6, 0.3)]


def voxel_sf(prob, v, f, shift_mm, factor=3):
    cond, space = prob.prepared.conditions, prob.prepared.space
    g0 = space.grid
    h = float(g0.spacing)
    grid = voxelize.Grid(origin=tuple(float(o) + float(s) for o, s in zip(g0.origin, shift_mm)), spacing=h, shape=tuple(g0.shape))
    soup = voxelize.TriangleSoup(positions=v, triangles=f, face_index=np.zeros(len(f), dtype=np.int64))
    lo, hi = final_check._crop(grid, v)
    fine = voxelize.Grid(origin=tuple(float(o) + h * int(i) for o, i in zip(grid.origin, lo)), spacing=h / factor,
                         shape=tuple(int(n) * factor for n in hi - lo))
    material = voxelize.occupancy(soup, fine, allow_empty=True)[0]
    table = anchor.build_anchors(space.soup, fine, allowed_nodes=acceptance.active_nodes(material))
    report, fixed, load = acceptance.condition_check(material, table, cond.fixed_faces, cond.load_faces, cond.forces)
    nodes = [anchor.face_node_ids(cond.table, fc) for fc in tuple(cond.fixed_faces) + tuple(cond.load_faces)]
    layer_c = stress.boundary_layer_cells(g0.shape, np.concatenate(nodes))
    layer = final_check._refine_cells(layer_c, lo, hi, factor)
    keep = (np.zeros(material.shape, bool) if cond.keep_cells is None else final_check._refine_cells(cond.keep_cells, lo, hi, factor))
    region = material & ~layer & ~keep
    s = final_check._strength(material, region, keep, layer, fine, fixed, load, cond, 2.0)
    return s


def run(case_npz, json_path=None, factor=3):
    d = np.load(case_npz, allow_pickle=True)
    prob = score.load_case(str(d["case"]))
    out = []
    try:
        h = float(prob.prepared.space.grid.spacing) / factor
        for u in SHIFTS:
            t0 = time.perf_counter()
            s = voxel_sf(prob, d["vertices"], d["faces"], np.asarray(u) * h, factor)
            row = dict(u=list(u), sf=s.get("safety_factor"), spacing=s.get("spacing_mm"), top_mpa=s.get("top_area_mpa"),
                       seconds=round(time.perf_counter() - t0, 1), peak_position=s.get("peak_position_mm"))
            out.append(row)
            print(Path(case_npz).stem, json.dumps(row), flush=True)
    finally:
        prob.cleanup()
    if json_path:
        Path(json_path).write_text(json.dumps(out, indent=1), encoding="utf-8")
    return out


EXTRA_JITTER = ["dil120_A", "dil120_L2", "path600_L2"]


def extras():
    """仕事 cutcell-loops の枠(申告 3 GB・2 スレッド)の中で、ボクセルのずらしの直後に走らせる切断セルの追加分(引き継ぎ担当が足した)。
    ① 完成形 8 つを Q2 h=2 γ=1e-4 で ② 3 形の原点ずらしを Q1 h=1 γ=1e-3 で ③ dil120_A の原点ずらしを Q2 で ④ γ=1e-3 の Q2 を 4 形で。結果の JSON がある分は飛ばす。1件ずつ別プロセス(メモリを持ち越さない)。"""
    import subprocess
    import real_all

    here = Path(__file__).resolve().parent
    jobs = ([("q2h2g4", s, False) for s in real_all.SHAPES] + [("q1h1g3", s, True) for s in EXTRA_JITTER]
            + [("q2h2g4", "dil120_A", True)] + [("q2h2g3", s, False) for s in ("dil120_A", "dil120_L2", "path600_L2", "dil300_L2")])
    for cfg, shape, shifts in jobs:
        if (here / "out" / f"real_{shape}_{cfg}{'_shifts' if shifts else ''}.json").exists():
            continue
        t0 = time.perf_counter()
        cmd = [sys.executable, "real_all.py", cfg] + (["--shifts"] if shifts else []) + [shape]
        log = here / "out" / f"real_{shape}_{cfg}{'_shifts' if shifts else ''}.log"
        with open(log, "w", encoding="utf-8") as fh:
            code = subprocess.run(cmd, cwd=here, stdout=fh, stderr=subprocess.STDOUT).returncode
        print("extras", cfg, shape, "exit", code, f"{time.perf_counter() - t0:.0f}s", flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("case_npz")
    ap.add_argument("--factor", type=int, default=3)
    ap.add_argument("--json")
    a = ap.parse_args()
    run(a.case_npz, a.json, a.factor)
    try:
        extras()
    except Exception as error:  # noqa: BLE001  追加分の失敗でボクセルの結果は失わない
        print("extras 失敗", repr(error)[:300], flush=True)


if __name__ == "__main__":
    main()

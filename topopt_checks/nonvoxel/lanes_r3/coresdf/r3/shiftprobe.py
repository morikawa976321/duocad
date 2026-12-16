"""格子原点をずらしたとき、題材の入力検査(保持と除外の占有が重ならない)を通るかだけを見る。形は作らない(数秒)。

使い方: <python> r3/shiftprobe.py <case> <shift> [<shift> ...]    shift は run_sdf.py の --shift と同じ(h の倍数、全軸に同じ)
"""
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "topopt_checks" / "sdf_remodel"))
sys.path.insert(0, str(ROOT / "r3"))
sys.path.insert(0, str(ROOT))

from bench_common import load_problem  # noqa: E402
from run_sdf import CASES  # noqa: E402
from duocad.topopt import design_space as ds  # noqa: E402
from duocad.topopt import voxelize as vx  # noqa: E402

case = sys.argv[1]
orig = ds.grid_for_frame
model, kw = CASES[case]
for sh in map(float, sys.argv[2:]):
    def shifted(box_lo, box_hi, _sh=sh, **gkw):
        g = orig(box_lo, box_hi, **gkw)
        h = float(g.spacing)
        return vx.Grid(origin=tuple(float(o) - _sh * h for o in g.origin), spacing=h, shape=tuple(int(n) + 2 for n in g.shape))
    ds.grid_for_frame = shifted
    t0 = time.perf_counter()
    try:
        prob = load_problem(model, target_safety_factor=2.0, **kw)
        prob.cleanup()
        print(case, sh, "ok", round(time.perf_counter() - t0, 1), "s", flush=True)
    except Exception as e:  # noqa: BLE001
        print(case, sh, "NG", type(e).__name__, str(e)[:90].replace("\n", " "), flush=True)

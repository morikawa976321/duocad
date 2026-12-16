"""完成形 6 つ(out/case_*.npz)を切断セルで解く。  python real_all.py <config> [shape ...]
config:  q1h1(Q1, h=1)、q2h2(Q2, h=2)、q1h067(Q1, h=0.667)。結果は out/real_<shape>_<config>.json。
"""
import json
import sys
import time
from pathlib import Path

import numpy as np

import cc
import score_cc

OUT = Path(__file__).resolve().parent / "out"
CONFIGS = dict(
    q1h1g0=dict(h=1.0, p=1, n=8, gamma=0.0), q1h1g3=dict(h=1.0, p=1, n=8, gamma=1e-3),
    q2h2g4=dict(h=2.0, p=2, n=8, gamma=1e-4), q2h2g3=dict(h=2.0, p=2, n=8, gamma=1e-3),
    q2h2g5=dict(h=2.0, p=2, n=8, gamma=1e-5), q2h3g4=dict(h=3.0, p=2, n=8, gamma=1e-4),
    q1h067g3=dict(h=2.0 / 3.0, p=1, n=8, gamma=1e-3))
SHAPES = ["dil120_A", "dil120_L2", "dil300_A", "dil300_L2", "path600_A", "path600_L2", "dil120_L1", "dil300_L1"]
SHIFTS = [(0, 0, 0), (0.5, 0, 0), (0, 0.5, 0), (0, 0, 0.5), (0.5, 0.5, 0.5), (0.25, 0.1, 0.4), (0.8, 0.6, 0.3)]

def free_gb():
    import ctypes

    class MEM(ctypes.Structure):
        _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong)] + [
            (n, ctypes.c_ulonglong) for n in ("total", "avail", "tpf", "apf", "tv", "av", "aev")]
    m = MEM()
    m.dwLength = ctypes.sizeof(m)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
    return m.avail / 2 ** 30


def wait_memory(cfg, name, keep=1.5, patience_s=300):
    """申告より大きいピークの計算(Q2 h=2: 1.9〜3.3 GB)で他の仕事を巻き込まないよう、PC の空きが ピーク+keep GB になるまで待つ。
    待ちきれなければ False(その形は飛ばす)。ピークは実測: Q2 h=2 γ=1e-4 は dil120 系 2.0〜2.5、dil300 系 3.3 GB。Q1 h=1 は 0.9 GB。"""
    need = (3.4 if "dil300" in name or "dilution300" in name else 2.5) if cfg.startswith("q2") else 1.2
    t0 = time.time()
    while free_gb() < need + keep:
        if time.time() - t0 > patience_s:
            print(name, cfg, f"空き {free_gb():.1f} GB < {need + keep:.1f} GB のまま {patience_s} 秒待ったので飛ばす", flush=True)
            return False
        time.sleep(20)
    return True


def run(cfg, shapes=None, shifts=((0, 0, 0),)):
    for name in shapes or SHAPES:
        out_path = OUT / f"real_{name}_{cfg}{'_shifts' if len(shifts) > 1 else ''}.json"
        if out_path.exists():
            continue
        if not wait_memory(cfg, name):
            continue
        d = score_cc.load_case(OUT / f"case_{name}.npz")
        rows = []
        for sh in shifts:
            t0 = time.perf_counter()
            try:
                model, info = score_cc.solve_case(d, shift_cells=sh, **CONFIGS[cfg])
                t1 = time.perf_counter()
                rd = score_cc.reading(model, d, d["vertices"], d["faces"])
            except Exception as error:  # noqa: BLE001  1件の失敗で連鎖を止めない
                print(name, cfg, sh, "失敗", repr(error)[:300], flush=True)
                continue
            info.update(reading_seconds=round(time.perf_counter() - t1, 1), seconds=round(time.perf_counter() - t0, 1),
                        peak_mb=cc.peak_mb(), case=d["case"], shape=name, config=cfg, reading=rd)
            rows.append(info)
            print(name, cfg, sh, {k: round(rd[k]["sf"], 3) for k in ("S", "T", "d0.4", "X", "T_PM")},
                  dict(ndof=info["ndof"], sec=info["seconds"], mb=info["peak_mb"], res=info["residual"],
                       vol=round(info["volume_cut_mm3"]), vmesh=round(info["volume_mesh_mm3"])), flush=True)
            del model
        out_path.write_text(json.dumps(rows, ensure_ascii=False, indent=1, default=float), encoding="utf-8")


if __name__ == "__main__":
    cfg = sys.argv[1]
    args = sys.argv[2:]
    shifts = ((0, 0, 0),)
    if args and args[0] == "--shifts":
        shifts = SHIFTS
        args = args[1:]
    run(cfg, args or None, shifts)

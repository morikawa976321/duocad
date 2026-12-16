"""格子の原点ずらしと、メモリの最大値の記録。run_shift.py / score_shifted.py が使う。

原点のずらし方は topopt_checks/sdf_remodel/run_deep_experiments.py の run_origin_shift_stability と同じ
(design_space.grid_for_frame を差し替え、原点を mm だけ引き、各軸の要素数を 1 足す)。
"""
from __future__ import annotations

import ctypes
import sys
from contextlib import contextmanager
from pathlib import Path

LAB = Path("<lab>")
REF = LAB / "ref"


def import_ref():
    """ref/repo の duocad を先頭に置いて score / score2 / keepout を読む(採点・今の方式と同じコード)。"""
    if str(REF) not in sys.path:
        sys.path.insert(0, str(REF))
    import score  # noqa: F401  (sys.path に ref/repo を足す)
    return score


@contextmanager
def shifted_grid(dx: float, dy: float, dz: float):
    """design_space.grid_for_frame が返す格子の原点を (dx,dy,dz) mm だけ負の向きにずらす。"""
    from duocad.topopt import design_space as ds
    from duocad.topopt import voxelize as vx
    orig = ds.grid_for_frame

    def patched(box_lo, box_hi, **kw):
        g = orig(box_lo, box_hi, **kw)
        if dx == dy == dz == 0:
            return g
        o = tuple(float(a) - s for a, s in zip(g.origin, (dx, dy, dz)))
        return vx.Grid(origin=o, spacing=float(g.spacing), shape=tuple(int(n) + 1 for n in g.shape))

    ds.grid_for_frame = patched
    try:
        yield
    finally:
        ds.grid_for_frame = orig


def peak_mb() -> float:
    class PMC(ctypes.Structure):
        _fields_ = [("cb", ctypes.c_ulong), ("PageFaultCount", ctypes.c_ulong),
                    ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t)]
    pmc = PMC(); pmc.cb = ctypes.sizeof(pmc)
    k32 = ctypes.windll.kernel32
    k32.GetCurrentProcess.restype = ctypes.c_void_p
    fn = ctypes.windll.psapi.GetProcessMemoryInfo
    fn.argtypes = [ctypes.c_void_p, ctypes.POINTER(PMC), ctypes.c_ulong]
    fn(k32.GetCurrentProcess(), ctypes.byref(pmc), pmc.cb)
    return pmc.PeakWorkingSetSize / 2**20

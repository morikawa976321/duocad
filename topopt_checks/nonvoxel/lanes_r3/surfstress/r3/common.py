"""surfstress 共通: 題材の定義・探索の記録つき実行・パスの設定。

題材(case)は LAB/ref/score.py の CASES と同じ値。除外つき(ko=A)は models/ にある `__koA_<case>.json` を使う。
path3000 は除外つきだと今の方式でも解が無いので、除外なし(ko=None)で回す。
"""
from __future__ import annotations

import json
import shutil
import sys
import tempfile
import time
from pathlib import Path

import numpy as np

LANE = Path(__file__).resolve().parents[1]
LAB = LANE.parents[1]
for p in (LANE, LANE / "topopt_checks" / "sdf_remodel", LANE / "topopt_checks"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

CASES = {
    "dilution120": ("topopt_idle_dilution_small", dict(element_size_mm=2.0, min_width_mm=4.0, load_scale=0.4)),
    "dilution300": ("topopt_idle_dilution_small", dict(element_size_mm=2.0, min_width_mm=4.0, load_scale=1.0)),
    "path600": ("topopt_idle_path_small", dict(element_size_mm=2.0, min_width_mm=6.0, load_scale=0.2)),
    "path3000": ("topopt_idle_path_small", dict(element_size_mm=2.0, min_width_mm=6.0, load_scale=1.0)),
}
TARGET_SF = 2.0
#: ko=A の題材で除外ソリッドの数(keepout.zones と同じ)
EXCLUDES = {"dilution": 3, "path": 2}


def model_file(case: str, ko: str | None) -> str:
    base, _ = CASES[case]
    return f"{base}.json" if not ko else f"{base}__ko{ko}_{case}.json"


def open_problem(case: str, ko: str | None, *, search_target_factor: float = 2.4, max_evaluations=None,
                 target_safety_factor: float = TARGET_SF):
    """題材を開いて (doc, opts, temp_root) を返す。呼び出し側が temp_root を消す。"""
    from duocad import kernel, optimize_run
    from duocad.session import Session

    _, kw = CASES[case]
    name = model_file(case, ko)
    temp = Path(tempfile.mkdtemp(prefix="duocad-r3-"))
    (temp / "models").mkdir()
    (temp / "export").mkdir()
    shutil.copy2(LANE / "models" / name, temp / "models" / name)
    session = Session(kernel.DEFAULT_DEVIATION, models_dir=temp / "models", exports_dir=temp / "export")
    session.open_document(name)
    doc = session.document
    if ko:
        kind = "dilution" if case.startswith("dilution") else "path"
        assert len(doc.optimize.exclude_bodies) == EXCLUDES[kind], doc.optimize.exclude_bodies
    for item in doc.optimize.loads:
        item["magnitude"] = float(item["magnitude"]) * kw["load_scale"]
    opts = optimize_run.OptimizeOptions(
        target_safety_factor=float(target_safety_factor), search_target_factor=float(search_target_factor),
        element_size_mm=kw["element_size_mm"], min_width_mm=kw["min_width_mm"],
        max_evaluations=None if max_evaluations is None else int(max_evaluations))
    return doc, opts, temp


def peak_memory_gb() -> float:
    """このプロセスのピークのワーキングセット [GB](Windows)。job.py の --mem の申告を実測に合わせるため。"""
    import ctypes
    from ctypes import wintypes

    class Counters(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD), ("PeakWorkingSetSize", ctypes.c_size_t),
                    ("WorkingSetSize", ctypes.c_size_t), ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPagedPoolUsage", ctypes.c_size_t), ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t), ("PagefileUsage", ctypes.c_size_t),
                    ("PeakPagefileUsage", ctypes.c_size_t)]

    c = Counters()
    c.cb = ctypes.sizeof(c)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    kernel.K32GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD]
    kernel.K32GetProcessMemoryInfo(kernel.GetCurrentProcess(), ctypes.byref(c), c.cb)
    return c.PeakWorkingSetSize / 2 ** 30


def _announce_peak() -> None:
    try:
        print(f"peak_memory_gb {peak_memory_gb():.2f}", flush=True)
    except Exception:
        pass


import atexit  # noqa: E402

atexit.register(_announce_peak)


class NullEvents:
    def report(self, event: dict) -> None:
        pass

    def snapshot(self, name: str, **values) -> None:
        pass

    def final_mesh(self, raw, smooth, faces, grid, *, final_vertices, final_faces) -> None:
        pass

    def result(self, doc, result: dict) -> dict:
        return result


class Recorder:
    """find_best_feasible を包み、合格形(AcceptedShape)と評価ごとの事象を記録する。"""

    def __init__(self):
        self.accepted = []      # (evaluation, AcceptedShape, seconds)
        self.events = []        # on_evaluation の事象(軽量化)
        self.t0 = time.perf_counter()
        self.result = None

    def install(self):
        from duocad.topopt import binary_search
        original = binary_search.find_best_feasible
        rec = self

        def wrapper(design_space_mask, conditions, **kwargs):
            inner_eval = kwargs.get("on_evaluation")
            inner_accept = kwargs.get("on_accept")

            def on_evaluation(event):
                rec.events.append(dict(evaluation=event.get("evaluation"), outcome=event.get("outcome"),
                                       failed=event.get("failed"), candidate_sf=event.get("candidate_safety_factor"),
                                       cells=event.get("candidate_cells"), t=time.perf_counter() - rec.t0))
                if inner_eval is not None:
                    inner_eval(event)

            def on_accept(shape, evaluation):
                rec.accepted.append((int(evaluation), shape, time.perf_counter() - rec.t0))
                if inner_accept is not None:
                    inner_accept(shape, evaluation)

            kwargs["on_evaluation"] = on_evaluation
            kwargs["on_accept"] = on_accept
            rec.t0 = time.perf_counter()
            result = original(design_space_mask, conditions, **kwargs)
            rec.result = result
            return result

        binary_search.find_best_feasible = wrapper

    def save(self, path: Path) -> None:
        if not self.accepted:
            return
        shapes = [s for _, s, _ in self.accepted]
        np.savez_compressed(
            path, packed=np.stack([s.packed for s in shapes]), shape=np.asarray(shapes[0].shape),
            sf=np.asarray([s.safety_factor for s in shapes]), vol=np.asarray([s.material_mm3 for s in shapes]),
            evaluation=np.asarray([e for e, _, _ in self.accepted]), seconds=np.asarray([t for _, _, t in self.accepted]))


def load_accepted(path: Path):
    """record の npz から (masks のリスト, sf, vol, evaluation, seconds)。"""
    d = np.load(path)
    shape = tuple(int(v) for v in d["shape"])
    n = int(np.prod(shape))
    masks = [np.unpackbits(p, count=n).astype(bool).reshape(shape) for p in d["packed"]]
    return masks, d["sf"], d["vol"], d["evaluation"], d["seconds"]

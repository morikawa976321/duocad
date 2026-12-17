"""この計算の確保メモリを見張る。4・8 GB を超えた時に処理の場所を出し、上限を超えたら終了コード 77 で止める
(MemoryError は各方式の中で飲み込まれて「形が出ない」に化けるため、はっきり別の失敗にする)。"""
import ctypes, os, sys, threading, time, traceback
from ctypes import wintypes as w
class P(ctypes.Structure): _fields_ = [("cb", w.DWORD), ("pf", w.DWORD)] + [(n, ctypes.c_size_t) for n in ("pw", "ws", "a", "b", "c", "d", "page", "ppage", "priv")]
_k = ctypes.WinDLL("kernel32"); _k.GetCurrentProcess.restype = w.HANDLE; _k.K32GetProcessMemoryInfo.argtypes = [w.HANDLE, ctypes.c_void_p, w.DWORD]
PEAK = [0.0]
def priv(): s = P(); s.cb = ctypes.sizeof(P); _k.K32GetProcessMemoryInfo(_k.GetCurrentProcess(), ctypes.byref(s), s.cb); return s.priv / 1e9
class M(ctypes.Structure): _fields_ = [("n", w.DWORD), ("load", w.DWORD)] + [(n, ctypes.c_ulonglong) for n in ("tp", "ap", "tf", "af", "tv", "av", "x")]
def _avail(): s = M(); s.n = ctypes.sizeof(M); _k.GlobalMemoryStatusEx(ctypes.byref(s)); return s.ap / 1e9
def _where():
    for i, f in sys._current_frames().items():
        if i != threading.get_ident(): print("".join(traceback.format_stack(f)[-7:]), file=sys.stderr, flush=True)
def _run(limit):
    marks = [4., 8.]; low = 0
    while True:
        g = priv(); PEAK[0] = max(PEAK[0], g)
        while marks and g > marks[0]: print(f"MEMGUARD {g:.1f} GB", file=sys.stderr, flush=True); _where(); marks.pop(0)
        if g > limit: print(f"MEMGUARD 上限 {limit} GB を超えた({g:.1f} GB)ので止める", file=sys.stderr, flush=True); os._exit(77)
        low = low + 1 if g > 2.5 and _avail() < 1.2 else 0   # PC 全体の空きが 1.2 GB を切ったら、大きい計算から譲る
        if low > 12: print(f"MEMGUARD PC の空きが足りないので止める(この計算 {g:.1f} GB)", file=sys.stderr, flush=True); os._exit(77)
        time.sleep(.25)
def install(limit=None):
    if not getattr(install, "on", False): install.on = True; threading.Thread(target=_run, args=(limit or float(os.environ.get("LAB_MEMGB", "8")),), daemon=True).start(); import atexit; atexit.register(lambda: print(f"MEMPEAK {PEAK[0]:.2f} GB", file=sys.stderr, flush=True))

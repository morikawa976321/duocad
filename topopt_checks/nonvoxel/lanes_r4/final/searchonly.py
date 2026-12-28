"""環境変数 SEARCH_ONLY があるとき、探索の場(*_psi2.npy)を保存した直後に終える(12/20)。wrap.py・peels_wrap.py が方式を走らせる前に呼ぶ。
探索の後の各方式の仕上げを飛ばし、共通の仕上げ(shave*.py)へ場だけを渡すため。"""
import os
import numpy as np


def install():
    if not os.environ.get("SEARCH_ONLY"): return
    save = np.save
    def stop(file, arr, *a, **k):
        save(file, arr, *a, **k)
        if str(file).endswith("_psi2.npy"): print("探索だけで止めた:", file, flush=True); raise SystemExit(0)
    np.save = stop

"""検査の格子の細かさを、その時の空きメモリで変えない。製品の final_check は空きが少ないと粗い格子へ落ち、同じ入力でも結果が変わる。
組み立てる解法は見積もり 2.5 GB まで、それより大きければ組み立てない解法(答えは同じ)を使い、格子は常に要素数の上限だけで決める。
各方式が自前で使う直接法(PARDISO)は、自由度が BIG を超えたら製品の組み立てない反復法へ替える。直接法は 34万自由度で 6 GB、判定の格子では 13 GB を超えた。
答えの一致は big.py で確認(安全率が 9 桁一致)。"""
BIG = 200_000
RTOL = 1e-9   # sdf_v3 が量を探す間だけ緩める
def _iter(model, density, rhs):
    from duocad.topopt import stress
    return model.prepare(density, stress.PENAL, solver="matrix_free").solve(rhs, cg_rtol=RTOL)
def install():
    import sys, numpy as np, memguard; memguard.install()
    from duocad.topopt import final_check as F
    F.fits = lambda e, m, f, available=None, solver="assembled": e * f**3 <= F.MAX_FINE_ELEMENTS and F.estimated_bytes(e, m, f, solver) <= (2.5e9 if solver == "assembled" else 12e9)
    import importlib.util
    ff = __import__("fastfem") if importlib.util.find_spec("fastfem") else None   # 使う側が後から読む場合もあるので、ここで読んで差し替える
    if ff and not hasattr(ff, "_small"):
        ff._small = ff.Factored
        class Iterative:
            def __init__(self, model, material): self.model, self.density = model, material.astype(float); ff.STATS["n"] += 1
            def solve(self, rhs): return np.atleast_2d(_iter(self.model, self.density, np.atleast_2d(rhs)))
            def free(self): pass
        ff.Factored = lambda model, material: (Iterative if len(model.free) > BIG else ff._small)(model, material)
    T = sys.modules.get("tiltlib")
    if T and not hasattr(T, "_small"):
        T._small = T.pardiso_solve
        T.pardiso_solve = lambda model, density, rhs: _iter(model, density, rhs) if len(model.free) > BIG else T._small(model, density, rhs)

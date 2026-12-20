"""lsc11(12/21)= lsc9(run2j.py)で、レベルセットのぼかしのとき設計空間の外のマスを数えない(重みで割る)。lsc9 は外を「空」(+1)として混ぜるので、
縁の材料が削られやすかった。run2e.py の 1 行だけを替えて読み込み、あとは run2j.py をそのまま走らせる。引数は run2e.py と同じ。"""
import runpy
import sys
import types
from pathlib import Path

H = Path(__file__).resolve().parent
A = "psi = np.clip(ndimage.gaussian_filter(psi, smooth), -1.0, 1.0)"
B = ("_in = (case.domain | case.keep).astype(float); "
     "psi = np.clip(ndimage.gaussian_filter(psi * _in, smooth) / np.maximum(ndimage.gaussian_filter(_in, smooth), 0.1), -1.0, 1.0)")
src = (H / "run2e.py").read_text(encoding="utf-8")
assert src.count(A) == 1
mod = types.ModuleType("run2e")
mod.__file__ = str(H / "run2e.py")
sys.modules["run2e"] = mod
exec(compile(src.replace(A, B), str(H / "run2e.py"), "exec"), mod.__dict__)
if __name__ == "__main__":
    runpy.run_path(str(H / "run2j.py"), run_name="__main__")

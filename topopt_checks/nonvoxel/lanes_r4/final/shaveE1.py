"""第14版(shaveE.py)と同じ仕上げ。違いは、元の形が corec11 でも「途中の形」と扱うことだけ(shaveE.py は corec10 の名前だけを見ていて、
corec11 では元より 0.5% 以上軽くない合格形を捨て、不合格の骨組みを返した)。shaveE.py は固定中なので、読み込むときに 1 か所だけ替える。"""
from pathlib import Path
_p = Path(__file__).resolve().parent / "shaveE.py"
_A, _B = 'rough = raw or "corec10" in str(src)', 'rough = raw or "corec1" in str(src)'
_s = _p.read_text(encoding="utf-8")
assert _s.count(_A) == 1
exec(compile(_s.replace(_A, _B), str(_p), "exec"), globals())

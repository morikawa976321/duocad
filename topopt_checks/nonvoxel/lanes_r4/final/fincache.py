"""finalize の無駄を省く(結果は変わらない)。
1. 保持・除外の三角形分割と検査は、題材の間ずっと同じ形なのに毎回やり直していた。形ごとに 1 回だけにする。
2. 同じ場を、太さの測定と強度の計算で別々に仕上げていた。直近 4 つの場の仕上がり(失敗も)を控える。"""
from duocad.topopt import finalize as F
_body, _chk, _memo = {}, {}, []
def install():
    if getattr(F, "_fincache", False): return
    F._fincache = True; tess, chk = F.tessellate_body, F.input_mesh_checks
    def tessellate_body(shape):
        k = id(shape)
        if k not in _body: r = tess(shape); _body[k] = (shape, r); _chk[id(r[0])] = None      # shape と r を持ち続けるので、id が別の物に使い回されない
        return _body[k][1]
    def input_mesh_checks(v, f):
        k = id(v)
        if k not in _chk: return chk(v, f)
        if _chk[k] is None: _chk[k] = chk(v, f)
        return _chk[k]
    F.tessellate_body, F.input_mesh_checks = tessellate_body, input_mesh_checks
def finalized(ev, phi):
    """ev.judge.finalized(ev.name, *ev.mesh(phi)) と同じ。"""
    for p, r in _memo:
        if p is phi:
            if isinstance(r, Exception): raise r
            return r
    v, f = ev.mesh(phi)
    try: r = ev.judge.finalized(ev.name, v, f)
    except Exception as e: r = e  # noqa: BLE001
    _memo.append((phi, r)); del _memo[:-4]
    if isinstance(r, Exception): raise r
    return r

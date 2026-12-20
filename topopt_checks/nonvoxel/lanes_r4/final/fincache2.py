"""finalize の無駄を省く(結果は変わらない)。
1. 保持・除外の三角形分割と検査は、題材の間ずっと同じ形なのに毎回やり直していた。形ごとに 1 回だけにする。
2. 同じ場を、太さの測定と強度の計算で別々に仕上げていた。直近 4 つの場の仕上がり(失敗も)を控える。
3. light=True なら自己交差の検査を省く(途中の形の幅を測るだけのとき)。同じ場を後で light でなく求められたら、検査つきでやり直す。"""
from duocad.topopt import finalize as F
_body, _chk, _memo = {}, {}, []
LIGHT = [False]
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
        if _chk[k] is None:      # 控える分は、省略つきの呼び出しの中でも全部検査する
            o = LIGHT[0]; LIGHT[0] = False
            try: _chk[k] = chk(v, f)
            finally: LIGHT[0] = o
        return _chk[k]
    F.tessellate_body, F.input_mesh_checks = tessellate_body, input_mesh_checks; tri = F.triangle_intersections
    F.triangle_intersections = lambda v, f: dict(pairs=[], candidates=0, counts={}) if LIGHT[0] else tri(v, f)
def finalized(ev, phi, light=False):
    """ev.judge.finalized(ev.name, *ev.mesh(phi)) と同じ。light=True は自己交差の検査だけ省く。"""
    for p, r, li in _memo:
        if p is phi and (light or not li):
            if isinstance(r, Exception): raise r
            return r
    v, f = ev.mesh(phi); LIGHT[0] = light
    try: r = ev.judge.finalized(ev.name, v, f)
    except Exception as e: r = e  # noqa: BLE001
    finally: LIGHT[0] = False
    _memo[:] = [x for x in _memo if x[0] is not phi]; _memo.append((phi, r, light)); del _memo[:-4]
    if isinstance(r, Exception): raise r
    return r

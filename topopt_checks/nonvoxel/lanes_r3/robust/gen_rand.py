"""乱数で決めた多様な題材を作る。種は固定。方式の結果は見ずに、題材として成り立つ(全部埋めればつながり、要素数が範囲内)ことだけで採る。lanes/tilt の .venv。
    python gen_rand.py <始め> <終わり>      r00 から番号ごとに out: rand/<name>.json(記録) と models/<name>.json"""
import json, shutil, sys, traceback
from pathlib import Path
import numpy as np
import build_cases as BC
from build_cases import at, cyl, _face_with_normal, _select, _drill_through, scratch_session, query, T, LAB, HERE, OUT
R = HERE / "rand"; R.mkdir(exist_ok=True)
FAM = ("壁で留める", "ボルトで留める", "脚で立つ", "両端で留める")

def hit(a, b, gap): return all(a[0][k] - gap < b[0][k] + b[1][k] and b[0][k] - gap < a[0][k] + a[1][k] for k in range(3))
def draw(i, t):
    """寸法を決めるだけ。長さは要素の一辺 h を単位に引き、mm へ直す。"""
    g = np.random.default_rng([20261217, i, t]); u = lambda a, b: float(g.uniform(a, b)); h = float(g.choice([1.5, 2.0, 2.5, 3.0])); fam = i % 4; r = lambda v: [round(float(x) * h, 1) for x in v]
    pad = lambda: (u(4, 7), u(4, 7), u(3, 5)); fix, load, ex, holes = [], [], [], []; n_load = 1 if g.random() < .7 else 2; L = u(18, 30)
    if fam == 0:
        n = int(g.integers(1, 4)); pts = []
        for k in range(n): s = (u(3, 5), u(5, 8), u(5, 8)); fix.append(((0, u(-9, 9) if n > 1 else 0, u(-10, 10) if n > 1 else 0), s))
        for k in range(n_load): load.append(((L * u(.75, 1), u(-10, 10), u(-8, 8)), pad()))
        if g.random() < .6: ex.append(((-15, -40, -40), (15, 80, 80)))
        nrm = (-1, 0, 0)
    elif fam == 1:
        n = int(g.integers(1, 4)); w = 6.5 * n + 1; fix.append(((0, 0, 0), (8, w, u(4, 5)))); holes = [(4.0, 3.75 + 6.5 * k) for k in range(n)]
        for k in range(n_load): load.append(((L * u(.7, 1), u(-8, w), u(-8, 10)), pad()))
        nrm = None
    elif fam == 2:
        n = int(g.integers(3, 5)); W, Dp = u(16, 24), u(14, 22); C = [(0, 0), (W, 0), (0, Dp), (W, Dp)][:n]
        for c in C: fix.append(((c[0] + u(-2, 2), c[1] + u(-2, 2), 0), (u(4, 6), u(4, 6), u(3, 4))))
        for k in range(n_load): load.append(((u(0, W), u(0, Dp), u(12, 22)), pad()))
        ex.append(((-40, -40, -15), (110, 110, 15))); nrm = (0, 0, -1)
    else:
        fix = [((0, u(-5, 5), u(-5, 5)), (u(3, 5), u(5, 8), u(5, 8))), ((L + 4, u(-5, 5), u(-5, 5)), (u(3, 5), u(5, 8), u(5, 8)))]
        for k in range(n_load): load.append(((L * u(.2, .8), u(-8, 8), u(-9, 9)), pad()))
        nrm = "ends"
    keep = fix + load
    if any(hit(a, b, 1.5) for k, a in enumerate(keep) for b in keep[k + 1:]): return None
    lo = np.min([a[0] for a in keep], 0); hi = np.max([np.add(*a) for a in keep], 0); m = int(g.choice([0, 1, 2], p=[.4, .35, .25]))
    for k in range(m):
        for _ in range(40):
            s = np.maximum(3.0, (hi - lo) * g.uniform(.15, .4, 3)); p = lo + (hi - lo - s) * g.random(3); b = (tuple(p), tuple(s))
            if any(hit(a, b, 1.0) for a in keep): continue
            # 宙に浮いた障害物は製品が入力の時点で断る(閉じた空洞)。現実の障害物と同じく、6方向のどれかへ外まで伸ばす
            out = []
            for ax, up in ((ax, up) for ax in range(3) for up in (0, 1)):
                q, z = list(b[0]), list(b[1]); end = hi[ax] + 25 if up else lo[ax] - 25; z[ax] = end - q[ax] if up else q[ax] + z[ax] - end; q[ax] = q[ax] if up else end
                if not any(hit(a, (tuple(q), tuple(z)), 1.0) for a in keep): out.append((tuple(q), tuple(z)))
            if out: ex.append(out[int(g.integers(len(out)))]); break
    if any(hit(a, b, -.01) for a in keep for b in ex): return None
    dirs = []
    for k in range(n_load):
        q = g.random(); v = np.array([0, 0, -1.0]) if q < .4 else np.array([0, 0, 1.0]) if q < .5 else None
        if v is None:
            v = g.normal(size=3)
            if q < .75: v[2] = 0
        dirs.append([round(float(x), 4) for x in v / np.linalg.norm(v)])
    return dict(h=h, fam=fam, fix=[(r(a), r(b)) for a, b in fix], load=[(r(a), r(b)) for a, b in load], ex=[(r(a), r(b)) for a, b in ex], holes=[r(c) for c in holes], hole_r=round(1.5 * h, 2), nrm=nrm, dirs=dirs, mag=[1.0] + [round(u(.4, 1), 2)] * (n_load - 1), solid_goal=float(np.exp(u(np.log(3), np.log(20)))), obstacles=m)

def build(d, name, n):
    s = scratch_session(0.2); fx = [at(s, b, a) for a, b in d["fix"]]; ex = [at(s, b, a) for a, b in d["ex"]]; R0 = d["hole_r"]; hs = d["fix"][0][1][2]
    for c in d["holes"]: fx[0] = _drill_through(s, fx[0], R0, tuple(c), hs + 2)
    for c in d["holes"]: ex += [cyl(s, R0, c, -30, 40), cyl(s, 2 * R0, c, hs, hs + 30), cyl(s, 2 * R0, c, -30, 0)]
    pl = [at(s, b, a) for a, b in d["load"]]; body = lambda bs: [{"body": b.id, "kind": "body"} for b in bs]
    if d["holes"]: ff = [(fx[0], int(f["index"])) for f in query.describe_faces(fx[0].shape) if f["kind"] == "cylinder_full"]; assert len(ff) == len(d["holes"])
    elif d["nrm"] == "ends": ff = [(fx[0], _face_with_normal(fx[0], -1, 0, 0)), (fx[1], _face_with_normal(fx[1], 1, 0, 0))]
    else: ff = [(b, _face_with_normal(b, *d["nrm"])) for b in fx]
    _select(s, body(fx + pl)); s.set_preserve_bodies(); _select(s, [{"body": b.id, "kind": "face", "index": k} for b, k in ff]); s.set_fixtures()
    for b, v, m in zip(pl, d["dirs"], d["mag"]): _select(s, [{"body": b.id, "kind": "face", "index": _face_with_normal(b, 0, 0, 1)}]); s.set_loads(round(n * m, 1), v)
    if ex: _select(s, body(ex)); s.set_exclude_bodies()
    s.clear_selection(); (OUT / f"{name}.json").unlink(missing_ok=True); s.models_dir = OUT; s.save_document(f"{name}.json"); shutil.copy2(OUT / f"{name}.json", T.LANE / "models" / f"{name}.json")

def main(a, b):
    for i in range(a, b):
        name = f"r{i:02d}"; out = R / f"{name}.json"; log = []
        if out.exists(): continue
        for t in range(40):
            d = draw(i, t)
            if d is None: log.append("重なり"); continue
            try:
                build(d, name, 100.0); kw = dict(element_size_mm=d["h"], min_width_mm=2 * d["h"]); p = T.load_problem(f"{name}.json", target_safety_factor=2.0, load_scale=1.0, **kw); ne = int(p.prepared.space.element_count)
                if BC.acceptance.closed_voids(np.asarray(p.prepared.space.mask)): p.cleanup(); log.append('閉じた空洞'); continue
                if not 4000 <= ne <= 18000: p.cleanup(); log.append(f"要素{ne}"); continue
                sf, vol, _ = BC.solid_sf(p, 2); p.cleanup(); n = float(f"{100 * sf / d['solid_goal']:.2g}"); n = max(n, 1.0); build(d, name, n)
            except Exception as e: log.append(f"{type(e).__name__}: {str(e)[:80]}"); continue
            for x in ("lanes/tilt", "lanes/coresdf", "lanes/lsnull", "ref/repo"): shutil.copy2(OUT / f"{name}.json", LAB / x / "models" / f"{name}.json")
            out.write_text(json.dumps(dict(model=f"{name}.json", kw=dict(kw, load_scale=1.0), load=n, solid_sf=sf * 100 / n, solid_mm3=vol, elements=ne, family=FAM[d["fam"]], tries=t + 1, log=log, spec=d), ensure_ascii=False), encoding="utf-8")
            print(name, FAM[d["fam"]], f"h {d['h']} 荷重 {n:g} N x{len(d['load'])} 全部埋めた安全率 {sf * 100 / n:.1f} 要素 {ne} 障害物 {d['obstacles']} 引き直し {t} {log}", flush=True); break
        else: print(name, "作れない", log, flush=True)
if __name__ == "__main__": main(int(sys.argv[1]), int(sys.argv[2]))

"""区切りB: 実ワークフローに近いねじ留めの題材(gen_real.py の 6 種類)を、寸法・配置・ねじの太さを乱数で変えて作る。改善には使わず、区切りの比較にだけ使う。
方式の結果は見ずに、題材として成り立つこと(下の ok)だけで採る。番号 i の種類は i%6、種は SEED。lanes/tilt の .venv。
    python gen_realb.py geo <始め> <終わり>    形だけ作って調べる(軽い) → real/<名前>.json(荷重は仮の 100 N)
    python gen_realb.py check <始め> <終わり>  どの格子でも固定・荷重の面に節点が付くか
    python gen_realb.py load <始め> <終わり>   全部埋めた形の安全率を 0° と 15° で測って荷重を決め、各担当の models/ へ配る(1 題材 1〜2 分)"""
import json, shutil, sys, traceback
import numpy as np
import gen_real as GR
from gen_real import B, T, LAB, HERE, OUT, R, H, W, _face_with_normal
from duocad.topopt import acceptance, anchor, fem, finalize, stress, voxelize
SEED = 20261221
SCREW = {"M4": (7.4, 2.2, 5.0, 4.0), "M5": (8.6, 2.6, 5.0, 4.35), "M6": (10.0, 3.2, 6.0, 5.5)}   # 座の外半径・穴の半径・座の厚さ・ドライバーの通り道の半径。M5 は実物のハンガーの値、ほかは自分で置いた値(座の肉は最小幅 5 以上)
ELEMS = (5000, 18000)                                                                           # 採る要素数の範囲(自分で置いた値。k1〜k6 は 8,489〜16,296)

def params(i, t):
    g = np.random.default_rng([SEED, i, t]); u = lambda a, b: round(float(g.uniform(a, b)) * 2) / 2; s = str(g.choice(list(SCREW))); RO, RH, TH, RD = SCREW[s]; k = i % 6; d = dict(fam=k + 1, screw=s)
    if k == 0: r = u(5, 9); d.update(sx=u(RO + 2, RO + 12), sz=u(26, 46), x=u(42, 70), z=u(-14, 6), r=r, ro=r + u(5, 7), hw=u(6, 12))
    elif k == 1: sz = u(34, 56); d.update(sz=sz, x=u(26, 46), dx=u(14, 22), y=u(-9, 9), hw=u(8, 14), z=-u(RD + 2, sz - RD - 8))
    elif k == 2: z1 = -(RO + u(3, 9)); d.update(z1=z1, z2=z1 - u(26, 50), x=u(44, 78), y=u(-14, 14), board=u(12, 24))
    elif k == 3: d.update(sy=u(RO + 2, 22), x=u(RO + 12, 46), dx=u(14, 24), y=u(-12, 12), hw=u(8, 14), z=-u(34, 60))
    elif k == 4: my = u(RO + 1, RO + 8); d.update(my=my, fy=u(my + RO + RD + 1, my + RO + RD + 9), z=u(32, 54), x=u(12, 30), rm=my + RO + u(0, 4))
    else: r = u(9, 15); d.update(r=r, sz=r + RO + u(2, 7), x=u(44, 76), y=u(-12, 12), z=u(-6, 12))
    return d
def make(d):
    GR.RO, GR.RH, GR.TH, GR.RD = SCREW[d["screw"]]; hole = SCREW[d["screw"]][1]; b = B(); k = d["fam"]; GR.B.holeface.__defaults__ = (hole,); GR.B.ring.__defaults__ = (GR.RO, GR.RH); L = lambda p, i: b.load.append((p, i))
    if k == 1:
        for c in ((-d["sx"], 0), (d["sx"], 0), (0, -d["sz"])): b.screw("x", c, 0, 1, d["x"] + 40)
        p = b.ring("y", (d["x"], d["z"]), -d["hw"], d["hw"], d["ro"], d["r"]); b.keep.append(p); L(p, b.holeface(p)); b.ex += [b.cyl("y", (d["x"], d["z"]), d["r"], -70, 70), b.box((-30, -80, -100), (0, 80, 50))]
    elif k == 2:
        for z in (0, -d["sz"]): b.screw("x", (0, z), 0, 1, d["x"] + 50)
        x0, x1, z, y = d["x"], d["x"] + d["dx"], d["z"], d["y"]; p = b.box((x0, y - d["hw"], z - 6), (x1, y + d["hw"], z)); b.keep.append(p); L(p, _face_with_normal(p, 0, 0, 1)); b.ex += [b.box((x0 - 2, y - 30, z), (x1 + 2, y + 30, 45)), b.box((-30, -70, -110), (0, 70, 55))]
    elif k == 3:
        for z in (d["z1"], d["z2"]): b.screw("x", (0, z), 0, 1, d["x"] + 40)
        p = b.screw("z", (d["x"], d["y"]), 0, -1, d["z2"] - 50, fixed=False); L(p, _face_with_normal(p, 0, 0, 1)); b.ex += [b.box((0, -70, 0), (d["x"] + 50, 70, d["board"])), b.box((-30, -70, d["z2"] - 50), (0, 70, d["board"]))]
    elif k == 4:
        for y in (-d["sy"], d["sy"]): b.screw("z", (0, y), 0, -1, d["z"] - 60)
        x0, x1, z, y = d["x"], d["x"] + d["dx"], d["z"], d["y"]; p = b.box((x0, y - d["hw"], z - 6), (x1, y + d["hw"], z)); b.keep.append(p); L(p, _face_with_normal(p, 0, 0, 1)); b.ex += [b.box((x0 - 2, y - 35, z), (x1 + 2, y + 35, z + 24)), b.box((-60, -80, 0), (110, 80, 25))]
    elif k == 5:
        for y in (-d["fy"], d["fy"]): b.screw("z", (0, y), 0, 1, d["z"] + 50)
        for y in (-d["my"], d["my"]): p = b.screw("x", (y, d["z"]), d["x"], -1, -70, fixed=False); L(p, b.holeface(p))
        b.ex += [b.cyl("x", (0, d["z"]), d["rm"], d["x"], d["x"] + 55), b.box((-80, -90, -20), (100, 90, 0))]
    else:
        for z in (-d["sz"], d["sz"]): b.screw("x", (0, z), 0, 1, d["x"] + 40)
        p = b.screw("z", (d["x"], d["y"]), d["z"], -1, -80, fixed=False); L(p, b.holeface(p)); w = GR.RO + 18; b.ex += [b.cyl("y", (0, 0), d["r"], -70, 70), b.box((-30, -70, -75), (0, 70, 75)), b.box((d["x"] - w, d["y"] - 35, d["z"]), (d["x"] + 35, d["y"] + 35, d["z"] + 45))]
    return b
def occ(shapes, grid):
    m = np.zeros(grid.shape, bool)
    for s in shapes:
        v, f = finalize.tessellate_body(s)[:2]; m |= voxelize.occupancy(voxelize.TriangleSoup(positions=np.asarray(v, float), triangles=np.asarray(f), face_index=np.zeros(len(f), np.int64)), grid, allow_empty=True)[0]
    return m
def ok(p):
    """必要と除外の重なりが必要の 0.5% 以下(0.625 mm 格子)、必要どうしが離れている、要素数が範囲内。"""
    from scipy import ndimage
    e = int(p.prepared.space.element_count)
    if not ELEMS[0] <= e <= ELEMS[1]: return f"要素 {e}"
    g = p.prepared.space.grid; q = voxelize.Grid(origin=g.origin, spacing=g.spacing / 4, shape=tuple(int(n) * 4 for n in g.shape)); k = occ(p.keep_shapes, q); over = (k & occ(p.exclude_shapes or (), q)).sum() / k.sum()
    if over > .005: return f"重なり {over:.3f}"
    n = ndimage.label(k, np.ones((3, 3, 3)))[1]
    if n != len(p.keep_shapes): return f"必要のかたまり {n}/{len(p.keep_shapes)}"
    return nodes(p)
def nodes(p, Fs=(1, 2, 3, 4, 5)):
    """固定と荷重の面に、計算と採点で使うどの格子(1/1〜1/5)でも節点が付くこと。荷重の面が除外の物体と同じ平面だと、格子との位置関係で節点が 0 になる(kb03・kb08・kb14 の初めの寸法)。"""
    g, cond, sp = p.prepared.space.grid, p.prepared.conditions, p.prepared.space; keep = np.zeros(g.shape, bool) if cond.keep_cells is None else cond.keep_cells
    for F in Fs:
        fine = voxelize.Grid(origin=g.origin, spacing=g.spacing / F, shape=tuple(int(n) * F for n in g.shape)); mat = (np.asarray(sp.mask) | keep).repeat(F, 0).repeat(F, 1).repeat(F, 2) & ~occ(p.exclude_shapes or (), fine)
        tb = anchor.build_anchors(sp.soup, fine, allowed_nodes=acceptance.active_nodes(mat))
        for what, fs in (("固定", cond.fixed_faces), ("荷重", cond.load_faces)):
            for x in fs:
                try: tb.load_vector([x], (0.0, 0.0, -1.0))
                except ValueError: return f"1/{F} 格子で{what}の面 {x} に節点なし"
    return ""
def load(name): return T.load_problem(f"{name}.json", target_safety_factor=2.0, element_size_mm=H, min_width_mm=W)
def geo(i):
    name = f"kb{i:02d}"
    for t in range(60):
        d = params(i, t)
        try:
            b = make(d); b.save(name, 100.0); shutil.copy2(OUT / f"{name}.json", T.LANE / "models" / f"{name}.json"); p = load(name); why = ok(p); e = int(p.prepared.space.element_count); p.cleanup()
        except Exception as ex: why = f"{type(ex).__name__} {str(ex)[:90]}"
        if not why: break
        print("  ", name, t, why, flush=True)
    else: raise RuntimeError(name)
    (R / f"{name}.json").write_text(json.dumps(dict(model=f"{name}.json", kw=dict(element_size_mm=H, min_width_mm=W, load_scale=1.0), load=100.0, solid_sf=None, solid_mm3=None, elements=e, family="realb", spec=d, draw=t), ensure_ascii=False, indent=1), encoding="utf-8"); print(name, d, "要素", e, "引き", t, flush=True)
def solid_cone(p, F=3):
    """build_cases.solid_sf と同じ格子・同じ読み方で、0° と 15°(8 方位)の安全率を返す。"""
    g, cond, sp = p.prepared.space.grid, p.prepared.conditions, p.prepared.space; up = lambda a: a.repeat(F, 0).repeat(F, 1).repeat(F, 2); keep = np.zeros(g.shape, bool) if cond.keep_cells is None else cond.keep_cells
    fine = voxelize.Grid(origin=g.origin, spacing=g.spacing / F, shape=tuple(int(n) * F for n in g.shape)); mat = up(np.asarray(sp.mask) | keep) & ~occ(p.exclude_shapes or (), fine)
    tb = anchor.build_anchors(sp.soup, fine, allowed_nodes=acceptance.active_nodes(mat)); nodes = [anchor.face_node_ids(cond.table, x) for x in tuple(cond.fixed_faces) + tuple(cond.load_faces)]
    region = mat & ~up(stress.boundary_layer_cells(g.shape, np.concatenate(nodes))) & ~up(keep); rhs = np.stack([sum(tb.load_vector([x], cond.forces[i]) for i, x in enumerate(cond.load_faces)), *T.tilted_loads(tb, cond.load_faces, cond.forces)])
    m = fem.Model(*mat.shape, fixed_dofs=tb.fixed_dofs(cond.fixed_faces), load=rhs[0], extra_fixed_dofs=anchor.floating_dofs(mat), active_mask=mat); U, _ = T.solve3(m, mat, rhs, "auto")
    sc = stress.UnitScale(element_mm=float(fine.spacing), load_n=1.0, youngs_modulus_mpa=float(cond.youngs_modulus_mpa), solved_load=1.0, solved_youngs_modulus=float(m.E)); Tr, _ = T.exposed_face_tensors(m, U, mat, region, sc); n = T.top_count(fine.spacing)
    al = float(cond.allowable_mpa); return al / max(T.top_values(Tr, np.array([[1.0, 0, 0]]), n)), al / max(T.top_values(Tr, T.cone_weights(15.0)[0], n)), float(mat.sum() * fine.spacing**3)
def set_load(i):
    name = f"kb{i:02d}"; q = R / f"{name}.json"; d = json.loads(q.read_text(encoding="utf-8")); goal = json.loads((HERE / "cases4.json").read_text(encoding="utf-8"))["goal"]
    p = load(name); s0, s15, v = solid_cone(p); p.cleanup(); n0 = d["load"]; n = float(f"{s0 * n0 / goal:.1e}"); make(d["spec"]).save(name, n); d.update(load=n, solid_sf=s0 * n0 / n, solid_sf15=s15 * n0 / n, solid_mm3=v); q.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    for x in (T.LANE / "models", LAB / "lanes/coresdf/models", LAB / "lanes/lsnull/models", LAB / "ref/repo/models"): shutil.copy2(OUT / f"{name}.json", x / f"{name}.json")
    print(name, f"荷重 {n:g} N  全部埋めた安全率 0° {d['solid_sf']:.2f} / 15° {d['solid_sf15']:.2f}", flush=True)
def check(i): p = load(f"kb{i:02d}"); print(f"kb{i:02d}", nodes(p) or "節点あり(1/1〜1/5)", flush=True); p.cleanup()
if __name__ == "__main__":
    for i in range(int(sys.argv[2]), int(sys.argv[3])):
        try: (geo if sys.argv[1] == "geo" else set_load if sys.argv[1] == "load" else check)(i)
        except Exception: traceback.print_exc(limit=-3)

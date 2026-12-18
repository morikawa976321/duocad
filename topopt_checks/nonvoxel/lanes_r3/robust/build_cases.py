"""調整に使っていない4題材を作る。荷重は「置ける所を全部埋めた形の安全率」を既存3題材の幾何平均にそろえて決める(方式の結果を見る前に固定)。lanes/tilt の .venv。"""
import json, sys, shutil
from pathlib import Path
import numpy as np
HERE = Path(__file__).resolve().parent; LAB = HERE.parents[1]
sys.path.insert(0, str(LAB / "lanes/tilt/r3")); sys.path.insert(0, str(LAB / "lanes/tilt/topopt_checks")); sys.path.insert(0, str(LAB / "lanes/tilt/topopt_checks/idle_validation"))
import tiltlib as T
from build_compact_models import _box, _drill_through, _face_with_normal, _select, scratch_session, query
from duocad.topopt import anchor, acceptance, fem, final_check, finalize, stress, voxelize
OUT = HERE / "models"; OUT.mkdir(exist_ok=True)

def at(s, size, corner):
    b = _box(s, *size, corner=corner[:2])
    if corner[2]: _select(s, [{"body": b.id, "kind": "body"}]); s.move_body(0.0, 0.0, float(corner[2])); s.clear_selection()
    return s.document.get_body(b.id)
def cyl(s, r, c, z0, z1):
    k = s.sketch_create("XY")["sketch_id"]; s.add_circle(k, list(c), 2 * r); _select(s, [{"sketch": k, "index": 1}]); s.extrude(z1 - z0, mode="new", body_id=None); s.clear_selection(); b = s.document.bodies[-1]
    if z0: _select(s, [{"body": b.id, "kind": "body"}]); s.move_body(0.0, 0.0, float(z0)); s.clear_selection()
    return s.document.get_body(b.id)
def finish(s, name, keep, fixed, load, excl, n):
    body = lambda bs: [{"body": b.id, "kind": "body"} for b in bs]
    _select(s, body(keep)); s.set_preserve_bodies(); _select(s, [{"body": b.id, "kind": "face", "index": i} for b, i in fixed]); s.set_fixtures()
    _select(s, [{"body": load[0].id, "kind": "face", "index": load[1]}]); s.set_loads(n, [0.0, 0.0, -1.0]); _select(s, body(excl)); s.set_exclude_bodies(); s.clear_selection()
    (OUT / f"{name}.json").unlink(missing_ok=True); s.models_dir = OUT; s.save_document(f"{name}.json")
def shelf(n):      # 棚受け: 縦の壁の2か所で留め、離れた棚の先に下向き
    s = scratch_session(0.2); a = at(s, (8, 16, 12), (0, 0, 0)); b = at(s, (8, 16, 12), (0, 0, 44)); p = at(s, (10, 10, 10), (56, 3, 46)); w = at(s, (30, 80, 120), (-30, -32, -32))
    finish(s, "shelf4", [a, b, p], [(x, _face_with_normal(x, -1, 0, 0)) for x in (a, b)], (p, _face_with_normal(p, 0, 0, 1)), [w], n)
def hook(n):       # フック: 天井で留め、荷物をよけて下の受けで支える
    s = scratch_session(0.2); a = at(s, (16, 14, 10), (0, 0, 56)); p = at(s, (16, 14, 8), (26, 0, 0)); c = at(s, (110, 80, 30), (-32, -32, 66)); g = at(s, (40, 80, 34), (24, -33, 8))
    finish(s, "hook4", [a, p], [(a, _face_with_normal(a, 0, 0, 1))], (p, _face_with_normal(p, 0, 0, 1)), [c, g], n)
def stand(n):      # 四脚の台: 4つの足と、中央の受け
    s = scratch_session(0.2); ft = [at(s, (10, 10, 6), (x, y, 0)) for x in (0, 46) for y in (0, 46)]; p = at(s, (16, 16, 6), (20, 20, 34)); f = at(s, (140, 140, 30), (-42, -42, -30))
    finish(s, "stand4", [*ft, p], [(x, _face_with_normal(x, 0, 0, -1)) for x in ft], (p, _face_with_normal(p, 0, 0, 1)), [f], n)
def twist(n):      # ねじり腕: 2本のボルトで留めた台から、斜め横へ離れた先に下向き
    s = scratch_session(0.2); b = at(s, (18, 38, 10), (0, 0, 0)); C = [(9, 9), (9, 29)]
    for c in C: b = _drill_through(s, b, 3.0, c, 12.0)
    p = at(s, (10, 10, 10), (50, 42, 0)); ex = []
    for c in C: ex += [cyl(s, 3.0, c, -30, 40), cyl(s, 6.0, c, 10, 40), cyl(s, 6.0, c, -30, 0)]
    h = [int(f["index"]) for f in query.describe_faces(b.shape) if f["kind"] == "cylinder_full"]; assert len(h) == 2, h
    finish(s, "twist4", [b, p], [(b, i) for i in h], (p, _face_with_normal(p, 0, 0, 1)), ex, n)

def solid_sf(p, F=3):
    """置ける所を全部埋めた形の安全率(0.667 mm、採点と同じ読み方)。"""
    g, cond, sp = p.prepared.space.grid, p.prepared.conditions, p.prepared.space; up = lambda a: a.repeat(F, 0).repeat(F, 1).repeat(F, 2)
    keep = np.zeros(g.shape, bool) if cond.keep_cells is None else cond.keep_cells; mat = up(np.asarray(sp.mask) | keep)
    fine = voxelize.Grid(origin=g.origin, spacing=g.spacing / F, shape=tuple(int(n) * F for n in g.shape))
    for s in p.exclude_shapes or ():
        v, f = finalize.tessellate_body(s)[:2]; mat &= ~voxelize.occupancy(voxelize.TriangleSoup(positions=np.asarray(v, float), triangles=np.asarray(f), face_index=np.zeros(len(f), np.int64)), fine, allow_empty=True)[0]
    tb = anchor.build_anchors(sp.soup, fine, allowed_nodes=acceptance.active_nodes(mat)); nodes = [anchor.face_node_ids(cond.table, x) for x in tuple(cond.fixed_faces) + tuple(cond.load_faces)]
    layer = up(stress.boundary_layer_cells(g.shape, np.concatenate(nodes))); region = mat & ~layer & ~up(keep)
    f0 = sum(tb.load_vector([x], cond.forces[i]) for i, x in enumerate(cond.load_faces)); m = fem.Model(*mat.shape, fixed_dofs=tb.fixed_dofs(cond.fixed_faces), load=f0, extra_fixed_dofs=anchor.floating_dofs(mat), active_mask=mat)
    U, _ = T.solve3(m, mat, np.stack([f0, f0, f0]), "auto"); sc = stress.UnitScale(element_mm=float(fine.spacing), load_n=1.0, youngs_modulus_mpa=float(cond.youngs_modulus_mpa), solved_load=1.0, solved_youngs_modulus=float(m.E))
    Tr, _ = T.exposed_face_tensors(m, U, mat, region, sc); top = T.top_values(Tr, np.array([[1.0, 0, 0]]), T.top_count(fine.spacing))[0]
    return float(cond.allowable_mpa) / top, float(mat.sum() * fine.spacing**3), int(sp.element_count)

if __name__ == "__main__":
    import cases4  # noqa
    ref = {"dilution120": (12.11, 150812.0, 18872), "dilution300": (4.85, 150812.0, 18872), "path600": (5.16, 137392.0, 17174)}   # 下の行で測った値(1回5分かかるので写した)
    for c in ():
        p = T.load_case(c, "A"); ref[c] = solid_sf(p); p.cleanup(); print(c, "全部埋めた安全率 %.2f 体積 %.0f 要素 %d" % ref[c], flush=True)
    goal = float(np.exp(np.mean([np.log(v[0]) for v in ref.values()]))); print("目標", round(goal, 2)); reg = {}
    for fn, name in ((shelf, "shelf4"), (hook, "hook4"), (stand, "stand4"), (twist, "twist4")):
        fn(100.0); shutil.copy2(OUT / f"{name}.json", T.LANE / "models" / f"{name}.json"); kw = dict(element_size_mm=2.0, min_width_mm=4.0)
        p = T.load_problem(f"{name}.json", target_safety_factor=2.0, load_scale=1.0, **kw); sf, vol, n = solid_sf(p); p.cleanup()
        N = float(f"{100.0 * sf / goal:.1e}"); fn(N); reg[name] = dict(model=f"{name}.json", kw=dict(kw, load_scale=1.0), load=N, solid_sf=sf * 100 / N, solid_mm3=vol, elements=n); print(name, f"100 N で {sf:.2f} → 荷重 {N:g} N(安全率 {sf * 100 / N:.2f})体積 {vol:.0f} 要素 {n}", flush=True)
        for lane in ("tilt", "coresdf", "lsnull"): shutil.copy2(OUT / f"{name}.json", LAB / "lanes" / lane / "models" / f"{name}.json")
        shutil.copy2(OUT / f"{name}.json", LAB / "ref/repo/models" / f"{name}.json")
    (HERE / "cases4.json").write_text(json.dumps(dict(reference=ref, goal=goal, cases=reg), ensure_ascii=False, indent=1), encoding="utf-8")

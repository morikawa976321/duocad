"""実ワークフローに近く計算の軽い題材(12/20)。ねじ座を必要領域、壁・相手部品・ねじの通り道・ドライバーの通り道を除外領域にする。
ねじ座は実物のハンガーアタッチメントと同じ寸法(外径 17.2・穴 5.2・厚さ 5、ドライバーの通り道は径 8.7)。固定は実物と同じくねじ穴の内面。下向き = −z。lanes/tilt の .venv。
荷重は build_cases.py と同じ規則: 置ける所を全部埋めた形の安全率を cases4.json の goal(6.72)にそろえ、有効 2 桁に丸める(方式の結果を見る前に固定)。
    python gen_real.py <名前|all> 100 --sf   形を作って全部埋めた安全率を測る → real/<名前>.json
    python gen_real.py <名前|all> set        その値から荷重を決めて作り直し、各担当の models/ へ配る"""
import json, shutil, sys
from pathlib import Path
import numpy as np
from build_cases import _select, _face_with_normal, scratch_session, query, T, LAB, HERE, OUT, solid_sf
R = HERE / "real"; R.mkdir(exist_ok=True)
H, W = 2.5, 5.0                      # 要素の一辺と最小幅。ねじ座の肉(幅 6・厚さ 5)が最小幅を下回らない値
RO, RH, TH, RD = 8.6, 2.6, 5.0, 4.35
PLANE = {"x": "YZ", "y": "XZ", "z": "XY"}; SIGN = {"x": 1, "y": -1, "z": 1}; UV = {"x": (1, 2), "y": (0, 2), "z": (0, 1)}

class B:
    def __init__(s): s.s = scratch_session(0.2); s.keep, s.ex, s.fix, s.load = [], [], [], []
    def _ext(s, k, idx, d, mode="new", body=None):
        _select(s.s, [{"sketch": k, "index": idx}]); s.s.extrude(d, mode=mode, body_id=body); s.s.clear_selection()
        return s.s.document.get_body(body) if body else s.s.document.bodies[-1]
    def _move(s, b, ax, d):
        if d: _select(s.s, [{"body": b.id, "kind": "body"}]); s.s.move_body(*[float(d) if "xyz"[i] == ax else 0.0 for i in range(3)]); s.s.clear_selection()
        return s.s.document.get_body(b.id)
    def cyl(s, ax, c, r, a0, a1):
        """軸 ax に平行な円柱。c は残り2軸の座標(x<y<z の順)、a0〜a1 は軸方向の範囲。"""
        k = s.s.sketch_create(PLANE[ax])["sketch_id"]; s.s.add_circle(k, list(c), 2 * r); L = a1 - a0
        return s._move(s._ext(k, 1, L), ax, a0 if SIGN[ax] > 0 else a1)
    def box(s, lo, hi):
        k = s.s.sketch_create("XY")["sketch_id"]; s.s.add_rectangle(k, [lo[0], lo[1]], hi[0] - lo[0], hi[1] - lo[1]); return s._move(s._ext(k, 1, hi[2] - lo[2]), "z", lo[2])
    def ring(s, ax, c, a0, a1, ro=RO, rh=RH):
        """穴あきの座。同じスケッチに同心円を描き、輪の領域だけを押し出す。"""
        k = s.s.sketch_create(PLANE[ax])["sketch_id"]; s.s.add_circle(k, list(c), 2 * ro); s.s.add_circle(k, list(c), 2 * rh); L = a1 - a0
        want = np.pi * (ro**2 - rh**2) * L; n = len(s.s.state_meta()["sketches"][-1]["regions"])
        i = min(range(1, n + 1), key=lambda i: abs(s.s.state_meta()["sketches"][-1]["regions"][i - 1].get("area", 0) * L - want))
        b = s._move(s._ext(k, i, L), ax, a0 if SIGN[ax] > 0 else a1); assert abs(vol(b) - want) < .05 * want, (vol(b), want, s.s.state_meta()["sketches"][-1]["regions"]); return b
    def holeface(s, b, r=RH):
        F = [f for f in query.describe_faces(b.shape) if f["kind"] == "cylinder_full"]; return int(min(F, key=lambda f: f["area"])["index"])
    def screw(s, ax, c, seat, away, reach, fixed=True):
        """ねじ座1つ。seat = 取り付け面の座標、away = 部品のある側(±1)、reach = ドライバーの通り道の先の座標。"""
        a = seat + away * TH; b = s.ring(ax, c, min(seat, a), max(seat, a)); s.keep.append(b); s.ex += [s.cyl(ax, c, RH, min(seat, a), max(seat, a)), s.cyl(ax, c, RD, min(a, reach), max(a, reach))]
        if fixed: s.fix.append((b, s.holeface(b)))
        return b
    def save(s, name, n, vec=(0.0, 0.0, -1.0)):
        S = s.s; body = lambda bs: [{"body": b.id, "kind": "body"} for b in bs]; face = lambda fs: [{"body": b.id, "kind": "face", "index": i} for b, i in fs]
        _select(S, body(s.keep)); S.set_preserve_bodies(); _select(S, face(s.fix)); S.set_fixtures(); _select(S, face(s.load)); S.set_loads(n, list(vec)); _select(S, body(s.ex)); S.set_exclude_bodies(); S.clear_selection()
        (OUT / f"{name}.json").unlink(missing_ok=True); S.models_dir = OUT; S.save_document(f"{name}.json")
def vol(b):
    from duocad.topopt import finalize
    v, f = finalize.tessellate_body(b.shape)[:2]; t = np.asarray(v, float)[np.asarray(f)]; return abs(np.einsum("ij,ij->i", t[:, 0], np.cross(t[:, 1], t[:, 2])).sum() / 6) * 1.0

def k1(b):   # 小さいハンガー: 実物と同じ配置(壁ねじ3本、上の2本と同じ高さの離れた先に横棒)を、壁からの距離 200→55、ねじの横間隔 55→28、縦間隔 120→34 に縮めたもの
    for c in ((-14, 0), (14, 0), (0, -34)): b.screw("x", c, 0, 1, 90)
    p = b.ring("y", (55, 0), -8, 8, 12, 7); b.keep.append(p); b.load.append((p, b.holeface(p))); b.ex += [b.cyl("y", (55, 0), 7, -50, 50), b.box((-30, -60, -75), (0, 60, 40))]
def k2(b):   # 壁掛けフック: 縦に並んだねじ2本と、掛ける物(上から入れる)
    for z in (0, -42): b.screw("x", (0, z), 0, 1, 90)
    p = b.box((34, -11, -27), (52, 11, -21)); b.keep.append(p); b.load.append((p, _face_with_normal(p, 0, 0, 1))); b.ex += [b.box((32, -30, -21), (54, 30, 40)), b.box((-30, -60, -90), (0, 60, 50))]
def k3(b):   # 棚受け: 壁ねじ2本 + 棚板を下から留めるねじ1本。上は棚板
    for z in (-14, -54): b.screw("x", (0, z), 0, 1, 100)
    p = b.screw("z", (62, 0), 0, -1, -100, fixed=False); b.load.append((p, _face_with_normal(p, 0, 0, 1))); b.ex += [b.box((0, -60, 0), (110, 60, 18)), b.box((-30, -60, -100), (0, 60, 18))]
def k4(b):   # 天板裏の掛け具: 天板に下からねじ2本、横へずれた受け。ドライバーは真下から入る
    for y in (-16, 16): b.screw("z", (0, y), 0, -1, -110)
    p = b.box((34, -12, -50), (54, 12, -44)); b.keep.append(p); b.load.append((p, _face_with_normal(p, 0, 0, 1))); b.ex += [b.box((32, -30, -44), (56, 30, -14)), b.box((-50, -60, 0), (100, 60, 25))]
def k5(b):   # モータの取り付け板: 床にねじ2本、モータの正面をねじ2本で留める。後ろはモータ本体
    for y in (-28, 28): b.screw("z", (0, y), 0, 1, 90)
    for y in (-14, 14): p = b.screw("x", (y, 42), 22, -1, -60, fixed=False); b.load.append((p, b.holeface(p)))
    b.ex += [b.cyl("x", (0, 42), 23, 22, 75), b.box((-70, -70, -20), (90, 70, 0))]
def k6(b):   # パイプに付ける台: パイプを挟むねじ2本と、先端で機器を下から留めるねじ1本
    for z in (-24, 24): b.screw("x", (0, z), 0, 1, 100)
    p = b.screw("z", (62, 0), 6, -1, -70, fixed=False); b.load.append((p, b.holeface(p))); b.ex += [b.cyl("y", (0, 0), 13, -60, 60), b.box((-30, -60, -60), (0, 60, 60)), b.box((36, -35, 6), (95, 35, 50))]
CASES = dict(k1=k1, k2=k2, k3=k3, k4=k4, k5=k5, k6=k6); TITLE = dict(k1="小さいハンガー", k2="壁掛けフック", k3="棚受け", k4="天板裏の掛け具", k5="モータの取り付け板", k6="パイプに付ける台")
def build(name, n):
    b = B(); CASES[name](b); b.save(name, n); shutil.copy2(OUT / f"{name}.json", T.LANE / "models" / f"{name}.json")
    return T.load_problem(f"{name}.json", target_safety_factor=2.0, element_size_mm=H, min_width_mm=W)
def set_load(name):
    goal = json.loads((HERE / "cases4.json").read_text(encoding="utf-8"))["goal"]; q = R / f"{name}.json"; d = json.loads(q.read_text(encoding="utf-8")); per = d["solid_sf"] * d["load"]
    n = float(f"{per / goal:.1e}"); b = B(); CASES[name](b); b.save(name, n); d.update(load=n, solid_sf=per / n); q.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    for x in (LAB / "lanes/tilt/models", LAB / "lanes/coresdf/models", LAB / "lanes/lsnull/models", LAB / "ref/repo/models"): shutil.copy2(OUT / f"{name}.json", x / f"{name}.json")
    print(name, TITLE[name], f"荷重 {n:g} N  全部埋めた安全率 {per / n:.2f}", flush=True)
if __name__ == "__main__":
    for name in (CASES if sys.argv[1] == "all" else sys.argv[1].split(",")):
        if sys.argv[2:3] == ["set"]: set_load(name); continue
        n = float(sys.argv[2]) if len(sys.argv) > 2 else 100.0
        try:
            p = build(name, n); g = p.prepared.space.grid; e = int(p.prepared.space.element_count); print(name, TITLE[name], "要素", e, "格子", g.shape, "必要", len(p.keep_shapes), "除外", len(p.exclude_shapes), flush=True)
            if "--sf" in sys.argv: sf, v, _ = solid_sf(p); print("   全部埋めた安全率 %.2f (%g N) 体積 %.0f" % (sf, n, v), flush=True); (R / f"{name}.json").write_text(json.dumps(dict(model=f"{name}.json", kw=dict(element_size_mm=H, min_width_mm=W, load_scale=1.0), load=n, solid_sf=sf, solid_mm3=v, elements=e, family="real", title=TITLE[name]), ensure_ascii=False, indent=1), encoding="utf-8")
            p.cleanup()
        except Exception as ex: import traceback; print(name, "失敗", type(ex).__name__, str(ex)[:300]); traceback.print_exc(limit=-3)

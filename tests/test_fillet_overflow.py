"""はみ出しを吸収するフィレット(`kernel_overflow`)。OCCT の `MakeFillet` が断る・別の形を返す半径でも、Fusion 360 と同じ形になるか。

期待値は「障害物の無い形で OCCT が丸めてから、障害物を足す」で作った形(issue #208 の「後で結合」)の体積。支える面の縁を
越える丸めは、縁の辺に乗って転がる球で作った形(台座の高さが変わらず、縁でフィレットの厚みがゼロ)の厳密な体積。
"""
from __future__ import annotations

import math

import pytest
from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common, BRepAlgoAPI_Fuse
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakePolygon
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepFilletAPI import BRepFilletAPI_MakeFillet
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder, BRepPrimAPI_MakePrism
from OCP.Bnd import Bnd_Box
from OCP.GeomAbs import GeomAbs_Cylinder, GeomAbs_Plane
from OCP.TopoDS import TopoDS
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt, gp_Vec

from duocad import kernel, query
from duocad.document import Document
from duocad.region import region_ref
from duocad.sketch import add_circle, base_plane, sketch_create
from duocad.verbs import extrude, fillet
from document_support import assert_matches_replay

from duocad import (
    brep_geometry as _brep_geometry,
    brep_topology as _brep_topology,
)


def _cylinder(x: float, z: float, radius: float, height: float):
    return BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(x, 0.0, z), gp_Dir(0.0, 0.0, 1.0)), radius, height).Shape()


def _union(*shapes):
    return kernel.boolean_bodies(shapes[0], list(shapes[1:]), "union")["shape"]


def _boolean(builder, first, second):
    made = builder(first, second)
    made.Build()
    return made.Shape()


def _circle_edge(shape, radius: float, z: float, x: float = 0.0) -> int:
    for edge in query.describe_edges(shape):
        if edge["kind"] != "circle" or abs(edge["start"][2] - z) > 1e-6:
            continue
        circle = BRepAdaptor_Curve(TopoDS.Edge_s(_brep_topology.edge_of(shape, edge["index"]))).Circle()
        if abs(circle.Radius() - radius) < 1e-6 and abs(circle.Location().X() - x) < 1e-6:
            return edge["index"]
    raise AssertionError(f"no circle r={radius} at z={z}")


def _native(shape, index: int, radius: float):
    """OCCT の `MakeFillet` だけで丸めた形。断れば None。"""
    maker = BRepFilletAPI_MakeFillet(shape)
    maker.Add(radius, TopoDS.Edge_s(_brep_topology.edge_of(shape, index)))
    maker.Build()
    if not maker.IsDone() or not BRepCheck_Analyzer(maker.Shape()).IsValid():
        return None
    return maker.Shape()


def _bounds(shape):
    box = Bnd_Box()
    BRepBndLib.AddOptimal_s(shape, box, False, False)
    return box.Get()


def _post_on_disc(disc_radius: float):
    """半径 `disc_radius`・厚さ 8 の円板の中央に、半径 9・高さ 60 の柱。"""
    return _union(_cylinder(0.0, 0.0, disc_radius, 8.0), _cylinder(0.0, 8.0, 9.0, 60.0))


#: 縁に乗って転がる球で作った肉の体積と厳密解との差の許容(相対)。球をわずかに膨らませて掃くので、丸めの面が
#: 半径 × `kernel_overflow._ROLL_SWELLS` だけ角の側へずれ、肉が少し減る。
_ROLLED_REL = 1.0e-3


def _rolled_around_a_post(wall, base_z: float, rim: float, radius: float, steps: int = 100000) -> float:
    """回転体の柱の根元を丸めて足される肉の厳密な体積。`wall` は柱の側面の断面の2点 (z, 軸からの距離)、台座の上面は
    z=`base_z`、台座の縁は軸から `rim`。球は柱と上面に接し、中心が縁より外へ出るなら柱と縁の円に接して転がる。"""
    (za, xa), (zb, xb) = wall
    length = math.hypot(zb - za, xb - xa)
    up, out = (xa - xb) / length, (zb - za) / length  # 柱の側面の外向き法線の (z, 軸からの距離) 成分

    def wall_at(z):
        return xa + (xb - xa) * (z - za) / (zb - za)

    def across(height):  # 柱から radius 離れた線の上で、高さ height の点の軸からの距離
        return wall_at(height - radius * up) + radius * out

    height = base_z + radius
    if across(height) > rim:
        low, high = base_z, base_z + radius
        for _ in range(100):
            middle = 0.5 * (low + high)
            if math.hypot(across(middle) - rim, middle - base_z) < radius:
                low = middle
            else:
                high = middle
        height = 0.5 * (low + high)
    center, top = across(height), height - radius * up
    total = 0.0
    for i in range(steps):
        z = base_z + (top - base_z) * (i + 0.5) / steps
        inner = wall_at(z)
        outer = min(rim, center - math.sqrt(max(0.0, radius * radius - (z - height) ** 2)))
        if outer > inner:
            total += math.pi * (outer * outer - inner * inner)
    return total * (top - base_z) / steps


def _top_of_faces(shape, on) -> float:
    """`on(BRepAdaptor_Surface)` が真の面(台座の側面)の上端の z。"""
    tops = []
    for index in range(1, _brep_topology.face_count(shape) + 1):
        face = _brep_topology.face_of(shape, index)
        if on(BRepAdaptor_Surface(TopoDS.Face_s(face))):
            tops.append(_bounds(face)[5])
    assert tops, "台座の側面が見つからない"
    return max(tops)


def _cylinder_of_radius(radius: float):
    return lambda surface: surface.GetType() == GeomAbs_Cylinder and abs(surface.Cylinder().Radius() - radius) < 1e-9


@pytest.mark.parametrize("radius", [21.0, 21.25, 30.0])
def test_a_radius_wider_than_the_flange_rolls_over_the_rim(radius):
    """円板の縁(柱から 21)を越える半径で丸まり、縁の先では球が柱と縁の円に接して転がる(Fusion 360 と同じく、円板の
    高さは変わらず、縁でフィレットの厚みがゼロになる)。
    落ちたら、はみ出しの吸収が働いていない(OCCT は 21 以上で断る)か、縁に乗って転がる球の肉が変わった。"""
    shape = _post_on_disc(30.0)
    index = _circle_edge(shape, 9.0, 8.0)
    assert _native(shape, index, radius) is None, "前提: OCCT はこの半径を断る"

    rounded = kernel.fillet_edges(shape, {index: radius})

    added = rounded["volume_after"] - _brep_geometry.volume(shape)
    assert added == pytest.approx(_rolled_around_a_post(((8.0, 9.0), (68.0, 9.0)), 8.0, 30.0, radius), rel=_ROLLED_REL)
    assert BRepCheck_Analyzer(rounded["shape"]).IsValid()
    assert _bounds(rounded["shape"]) == pytest.approx(_bounds(shape), abs=1e-6), "肉が円板の外へはみ出した"
    assert _top_of_faces(rounded["shape"], _cylinder_of_radius(30.0)) == pytest.approx(8.0, abs=1e-6), "円板の側面が伸びた"


def _two_posts(gap: float):
    """issue #208 の形: 円板(半径 20・厚さ 3)の上に、柱 A(半径 5・中心 0)と柱 B(半径 4・A との隙間 `gap`)。"""
    disc, post_a = _cylinder(0.0, 0.0, 20.0, 3.0), _cylinder(0.0, 3.0, 5.0, 20.0)
    post_b = _cylinder(5.0 + gap + 4.0, 3.0, 4.0, 20.0)
    return _union(disc, post_a, post_b), _union(disc, post_a), post_b


@pytest.mark.parametrize(
    "gap, radius",
    [(2.0, 1.0), (2.0, 2.0), (2.0, 3.0), (2.0, 5.0), (2.0, 8.0), (0.5, 1.0), (0.5, 3.0), (0.5, 5.0), (0.5, 8.0), (0.5, 12.0)],
)
def test_a_fillet_that_reaches_another_post_passes_through_it(gap, radius):
    """柱 A の根元の丸めが柱 B に当たっても、B を貫通した形(A だけで丸めてから B を足した形)になる。
    OCCT は B に当たる半径で、断る(0.5/5・2/8)、壊れた形を返す(2/2)、B にも接する別の形を返す(2/3・2/5)のどれか。
    落ちたら、別の形を返したときに吸収へ回す判定(`kernel._blend_reaches_other_faces`)か、吸収そのものが変わった。"""
    shape, without_b, post_b = _two_posts(gap)
    index = _circle_edge(shape, 5.0, 3.0)

    rounded = kernel.fillet_edges(shape, {index: radius})

    alone = _native(without_b, _circle_edge(without_b, 5.0, 3.0), radius)
    expected = _brep_geometry.volume(_boolean(BRepAlgoAPI_Fuse, alone, post_b))
    assert rounded["volume_after"] == pytest.approx(expected, rel=1e-7)
    assert BRepCheck_Analyzer(rounded["shape"]).IsValid()


def test_a_fillet_that_reaches_nothing_else_is_occt_s_own():
    """障害物にもはみ出しにも当たらない半径は OCCT の `MakeFillet` の形のまま(面の数まで同じ)。"""
    shape, _, _ = _two_posts(2.0)
    index = _circle_edge(shape, 5.0, 3.0)

    rounded = kernel.fillet_edges(shape, {index: 1.0})["shape"]

    native = _native(shape, index, 1.0)
    assert _brep_geometry.volume(rounded) == pytest.approx(_brep_geometry.volume(native), rel=1e-12)
    assert _brep_topology.face_count(rounded) == _brep_topology.face_count(native)


def _l_bracket():
    """床 40×30×5 と壁 5×30×25 の L 字。内側の凹の辺は x=5・z=5 で、床の残りの幅 35・壁の残りの高さ 20。"""
    floor = BRepPrimAPI_MakeBox(gp_Pnt(0, 0, 0), gp_Pnt(40, 30, 5)).Shape()
    wall = BRepPrimAPI_MakeBox(gp_Pnt(0, 0, 0), gp_Pnt(5, 30, 25)).Shape()
    return _union(floor, wall)


def _line_edge_at(shape, x: float, z: float) -> int:
    (found,) = [
        edge["index"] for edge in query.describe_edges(shape)
        if edge["kind"] == "line" and all(abs(p[0] - x) < 1e-6 and abs(p[2] - z) < 1e-6 for p in (edge["start"], edge["end"]))
    ]
    return found


def test_a_straight_fillet_taller_than_the_wall_rolls_over_the_wall_top():
    """L 字の内側の辺を、壁の残りの高さ(20)を越える半径 22 で丸めると、球は床と壁の上の縁に接して転がり、肉は壁の上の
    縁で厚みゼロになる(壁は高くならない)。辺の両端は側面で切れる。"""
    shape = _l_bracket()
    index = _line_edge_at(shape, 5.0, 5.0)
    assert _native(shape, index, 22.0) is None, "前提: OCCT はこの半径を断る"

    rounded = kernel.fillet_edges(shape, {index: 22.0})

    # 断面: 球の中心は床から 22(z=27)・壁の上の縁 (5, 25) から 22。肉は壁(x=5)と床(z=5)と球の間で、z=5..25
    r, height = 22.0, 27.0
    center = 5.0 + math.sqrt(r * r - (height - 25.0) ** 2)

    def under(t):  # ∫ sqrt(r² - t²) dt
        return (t * math.sqrt(r * r - t * t) + r * r * math.asin(t / r)) / 2.0

    area = (center - 5.0) * 20.0 - (under(r) - under(height - 25.0))
    added = rounded["volume_after"] - _brep_geometry.volume(shape)
    assert added == pytest.approx(30.0 * area, rel=_ROLLED_REL)
    assert _bounds(rounded["shape"]) == pytest.approx(_bounds(shape), abs=1e-6), "壁が高くなった・肉が側面の外へ出た"


def test_a_convex_fillet_wider_than_the_plate_is_cut_at_the_bottom():
    """厚さ 3 の板の上の角を半径 5 で丸めると、丸めが板の下面より下へ出る分は捨てられ、板は小さくなるだけ。"""
    plate = BRepPrimAPI_MakeBox(gp_Pnt(-20, -20, 0), gp_Pnt(20, 20, 3)).Shape()
    index = _line_edge_at(plate, 20.0, 3.0)
    assert _native(plate, index, 5.0) is None, "前提: OCCT はこの半径を断る"

    rounded = kernel.fillet_edges(plate, {index: 5.0})

    import math

    # 断面: 角(20,3)から 5 角の正方形 − 四分円(中心 (15, -2))のうち z>=0 の部分を、長さ 40 だけ削る
    r, depth = 5.0, 3.0
    y0 = -2.0
    # z∈[0,3] の範囲で、x が円の外側(x > 15 + sqrt(r²-(z-y0)²))の幅を積分
    def width(z):
        return 5.0 - math.sqrt(r * r - (z - y0) ** 2)
    steps = 20000
    removed = sum(width((i + 0.5) * depth / steps) for i in range(steps)) * depth / steps
    assert rounded["volume_after"] == pytest.approx(_brep_geometry.volume(plate) - 40.0 * removed, rel=1e-6)
    assert rounded["volume_after"] < _brep_geometry.volume(plate)


def test_absorbed_fillet_is_logged_undone_and_replayed():
    """吸収で丸めた操作も、ログ・undo・redo・JSON からの再生で同じ形になる(verb の契約は変わらない)。"""
    doc = Document()
    sketch_id = sketch_create(doc, base_plane("XY"))
    add_circle(doc, sketch_id, (0.0, 0.0), 60.0)
    body_id = extrude(doc, [region_ref(sketch_id, 1)], 8.0, mode="join").args["body_id"]
    post = sketch_create(doc, base_plane("XY"))
    add_circle(doc, post, (0.0, 0.0), 18.0)
    extrude(doc, [region_ref(post, 1)], 68.0, mode="join", body_id=body_id)
    shape = doc.get_body(body_id).shape
    before = query.volume(shape)
    index = _circle_edge(shape, 9.0, 8.0)

    fillet(doc, [index], 21.25, body_id=body_id)
    after = query.volume(doc.get_body(body_id).shape)
    assert after > before

    doc.log.undo(doc)
    assert query.volume(doc.get_body(body_id).shape) == pytest.approx(before)
    doc.log.redo(doc)
    assert query.volume(doc.get_body(body_id).shape) == pytest.approx(after)
    assert_matches_replay(doc)


def test_rounding_every_edge_of_a_cube_past_its_limit_is_still_refused():
    """角で連なりが出会う選び方は吸収しない(辺ごとの肉の和では Fusion の角にならない)。OCCT の失敗の理由をそのまま返す。"""
    cube = BRepPrimAPI_MakeBox(20.0, 20.0, 20.0).Shape()
    every = {edge["index"]: 30.0 for edge in query.describe_edges(cube)}

    with pytest.raises(ValueError, match="IsDone is false.*meet at a corner"):
        kernel.fillet_edges(cube, every)


def _box(x0, y0, z0, x1, y1, z1):
    return BRepPrimAPI_MakeBox(gp_Pnt(x0, y0, z0), gp_Pnt(x1, y1, z1)).Shape()


def test_overflow_cut_off_at_the_edge_end_is_dropped_even_if_it_touches_another_bump():
    """L 字の辺の端の先へ伸びた肉が、床の上の別の突起に一部重なっても捨てられる(重なりで残すと、外接箱を大きく越えた
    形になった。Codex レビューの再現)。"""
    shape = _union(_box(0, 0, 0, 40, 35, 5), _box(0, 0, 0, 5, 30, 25), _box(10, 32, 5, 12, 35, 8))
    index = _line_edge_at(shape, 5.0, 5.0)

    rounded = kernel.fillet_edges(shape, {index: 22.0})

    assert _bounds(rounded["shape"]) == pytest.approx(_bounds(shape), abs=1e-6)


def test_another_selected_edge_does_not_hide_a_fillet_that_hits_a_post():
    """柱 A の根元(半径 3、柱 B に当たる)と柱 B の上縁(半径 1)を同時に丸めても、A の丸めは B を貫通する。
    B の側面は B の上縁の頂点に触れるので、選んだ辺全部の頂点でまとめて見ると当たりを見逃した(Codex レビューの再現)。"""
    shape, without_b, post_b = _two_posts(2.0)
    root = _circle_edge(shape, 5.0, 3.0)
    top_b = _circle_edge(shape, 4.0, 23.0, x=11.0)

    rounded = kernel.fillet_edges(shape, {root: 3.0, top_b: 1.0})

    alone = _native(without_b, _circle_edge(without_b, 5.0, 3.0), 3.0)
    b_rounded = _native(post_b, _circle_edge(post_b, 4.0, 23.0, x=11.0), 1.0)
    expected = _brep_geometry.volume(_boolean(BRepAlgoAPI_Fuse, alone, b_rounded))
    assert rounded["volume_after"] == pytest.approx(expected, rel=1e-7)


def test_independent_edges_between_the_same_two_faces_keep_their_own_radii():
    """同じ2面の間にある別々の辺(半円柱の2本の縦辺)は、それぞれの半径で丸まる(最初の辺の半径で両方を丸めていた。
    Codex レビューの再現)。吸収へ入れるため、別の柱の根元をはみ出す半径で一緒に丸める。"""
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Common as _Common

    half = _boolean(_Common, _cylinder(0.0, 3.0, 10.0, 30.0), _box(-20, 0, 3, 20, 20, 40))
    shape = _union(_box(-20, -20, 0, 130, 20, 3), half, _cylinder(60.0, 3.0, 9.0, 60.0))
    verticals = sorted(
        (edge for edge in query.describe_edges(shape)
         if edge["kind"] == "line" and abs(edge["start"][0]) > 9.9 and abs(edge["start"][0]) < 10.1
         and abs(edge["start"][2] - edge["end"][2]) > 1.0),
        key=lambda edge: edge["start"][0],
    )
    assert len(verticals) == 2
    root = _circle_edge(shape, 9.0, 3.0, x=60.0)

    volumes = [
        kernel.fillet_edges(shape, {verticals[0]["index"]: 3.0, verticals[1]["index"]: second, root: 22.0})["volume_after"]
        for second in (3.0, 4.0)
    ]

    assert volumes[0] != pytest.approx(volumes[1], rel=1e-9)


def test_concave_and_convex_rounds_that_cancel_out_in_volume_are_accepted():
    """凹の辺に足す肉と凸の辺から引く肉の体積が打ち消し合っても、形は変わっているので確定できる(体積が同じなのを
    「何も変わらない」と見なして断っていた。Codex レビューの再現)。"""
    shape = _union(_box(0, 0, 0, 20, 30, 3), _box(0, 0, 0, 3, 30, 6))
    inner, outer = _line_edge_at(shape, 3.0, 3.0), _line_edge_at(shape, 20.0, 3.0)

    rounded = kernel.fillet_edges(shape, {inner: 5.0, outer: 5.0})

    assert BRepCheck_Analyzer(rounded["shape"]).IsValid()


def test_a_radius_wider_than_a_thin_pin_is_refused_before_building_any_material():
    """細いピン(半径 1)の上縁を半径 3 で丸めると、球がピンの中に入らないので吸収も断る(理由つきのエラー)。
    PC ケースの部品で同じ組(半径 0.56 のピンに半径 12)を吸収させると、見当違いの肉を統合するところで仮想メモリを
    使い尽くし PC ごと落ちた。落ちたら、断る前に肉を作ろうとしている。"""
    shape = _union(_box(-10, -10, 0, 10, 10, 3), _cylinder(0.0, 3.0, 1.0, 10.0))
    top = _circle_edge(shape, 1.0, 13.0)

    with pytest.raises(ValueError, match="does not fit inside a curved face of radius 1"):
        kernel.fillet_edges(shape, {top: 3.0})


def test_rounding_a_convex_edge_next_to_a_curved_face_removes_all_of_the_material():
    """半円柱(半径 10)の縦辺を半径 4 で丸める肉は、曲面の側の接点まで(平面から 6.67)届く。吸収で作っても OCCT と
    同じ体積になる(柱の厚みを接点までの距離で絞ったときは 6.18 mm³ 残った。Codex レビューの反例)。"""
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Common as _Common

    half = _boolean(_Common, _cylinder(0.0, 3.0, 10.0, 30.0), _box(-20, 0, 3, 20, 20, 40))
    shape = _union(_box(-20, -20, 0, 20, 20, 3), half)
    verticals = [
        edge["index"] for edge in query.describe_edges(shape)
        if edge["kind"] == "line" and 9.9 < abs(edge["start"][0]) < 10.1 and abs(edge["start"][2] - edge["end"][2]) > 1.0
    ]
    radii = dict(zip(verticals, (3.0, 4.0)))

    from duocad import kernel_overflow

    absorbed = kernel_overflow.absorb(shape, _brep_topology._edge_map(shape), radii)

    maker = BRepFilletAPI_MakeFillet(shape)
    for index, radius in radii.items():
        maker.Add(radius, TopoDS.Edge_s(_brep_topology.edge_of(shape, index)))
    maker.Build()
    assert _brep_geometry.volume(absorbed.shape) == pytest.approx(_brep_geometry.volume(maker.Shape()), rel=1e-7)


def test_a_through_hole_next_to_the_post_stays_open():
    """柱の根元の丸めが脇の貫通穴にかかっても、穴は塞がらない(支える面の内側の輪を全部塞いだときは、穴の上に肉が
    残った。Codex レビューの反例)。球は穴の縁に乗って穴へ転がり込むので、穴の上では肉が下がり、穴の無い円板で
    丸めてから穴をあけた形より肉は少ない。"""
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut

    disc_and_post = _union(_cylinder(0.0, 0.0, 20.0, 3.0), _cylinder(0.0, 3.0, 5.0, 20.0))
    hole = _cylinder(11.0, -1.0, 2.0, 30.0)
    shape = kernel.boolean_bodies(disc_and_post, [hole], "cut")["shape"]
    index = _circle_edge(shape, 5.0, 3.0)

    rounded = kernel.fillet_edges(shape, {index: 6.0})

    alone = _native(disc_and_post, _circle_edge(disc_and_post, 5.0, 3.0), 6.0)
    drilled = _brep_geometry.volume(_boolean(BRepAlgoAPI_Cut, alone, hole))
    assert _brep_geometry.volume(shape) < rounded["volume_after"] < drilled
    assert BRepCheck_Analyzer(rounded["shape"]).IsValid()
    assert _brep_geometry.volume(_boolean(BRepAlgoAPI_Common, rounded["shape"], hole)) == pytest.approx(0.0, abs=1e-9), "穴が塞がった"


def test_many_far_away_selections_do_not_hide_a_fillet_that_hits_a_post():
    """柱 A・B(隙間 2)の当たりを、離れた 11 本の柱の上縁を一緒に選んでも見逃さない(連なりの数で検査を打ち切ったときは
    13 本で見逃した。Codex レビューの反例)。"""
    disc, post_a = _cylinder(0.0, 0.0, 60.0, 3.0), _cylinder(0.0, 3.0, 5.0, 20.0)
    post_b = _cylinder(11.0, 3.0, 4.0, 20.0)
    far = [BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(-35.0 + 7.0 * i, -35.0, 3.0), gp_Dir(0, 0, 1)), 2.0, 10.0).Shape() for i in range(11)]
    shape = _union(disc, post_a, post_b, *far)
    radii = {_circle_edge(shape, 5.0, 3.0): 3.0, _circle_edge(shape, 4.0, 23.0, x=11.0): 1.0}
    for i in range(11):
        radii[_circle_edge(shape, 2.0, 13.0, x=-35.0 + 7.0 * i)] = 0.25

    rounded = kernel.fillet_edges(shape, radii)

    without_b = _union(disc, post_a, *far)
    pieces = BRepFilletAPI_MakeFillet(without_b)
    pieces.Add(3.0, TopoDS.Edge_s(_brep_topology.edge_of(without_b, _circle_edge(without_b, 5.0, 3.0))))
    for i in range(11):
        pieces.Add(0.25, TopoDS.Edge_s(_brep_topology.edge_of(without_b, _circle_edge(without_b, 2.0, 13.0, x=-35.0 + 7.0 * i))))
    pieces.Build()
    b_rounded = _native(post_b, _circle_edge(post_b, 4.0, 23.0, x=11.0), 1.0)
    expected = _brep_geometry.volume(_boolean(BRepAlgoAPI_Fuse, pieces.Shape(), b_rounded))
    assert rounded["volume_after"] == pytest.approx(expected, rel=1e-7)


def test_a_frustum_top_edge_wider_than_its_top_radius_is_still_rounded():
    """上面半径 5・下面半径 15 の円錐台の上縁を半径 6 で丸めるのは OCCT が通す形で、球の大きさの検査で断らない
    (辺での円錐の半径を上限にして断っていた。Codex レビューの反例)。吸収を直接呼んでも OCCT と同じ体積になる。"""
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeCone
    from duocad import kernel_overflow

    frustum = BRepPrimAPI_MakeCone(gp_Ax2(gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1)), 15.0, 5.0, 10.0).Shape()
    top = _circle_edge(frustum, 5.0, 10.0)

    absorbed = kernel_overflow.absorb(frustum, _brep_topology._edge_map(frustum), {top: 6.0})

    assert _brep_geometry.volume(absorbed.shape) == pytest.approx(_brep_geometry.volume(_native(frustum, top, 6.0)), rel=1e-7)


def _box_with_split_top():
    """20×30×20 の箱の上面だけを、x=2 の線で同じ平面の2面に割った形(OCCT はこの継ぎ目を越えて丸められる)。"""
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge
    from OCP.BRepFeat import BRepFeat_SplitShape

    box = _box(0, 0, 0, 20, 30, 20)
    top = _brep_topology.face_of(box, [f["index"] for f in query.describe_faces(box) if f["normal"][2] > 0.9][0])
    split = BRepFeat_SplitShape(box)
    split.Add(BRepBuilderAPI_MakeEdge(gp_Pnt(2, 0, 20), gp_Pnt(2, 30, 20)).Edge(), TopoDS.Face_s(top))
    split.Build()
    return split.Shape()


def _split_box():
    """20×30×20 の箱を x=2 で割った2つの箱を、統合せずに合わせた形(上面と前後の面が割れていて、OCCT は継ぎ目を越えて
    丸められない)。"""
    made = BRepAlgoAPI_Fuse(_box(0, 0, 0, 2, 30, 20), _box(2, 0, 0, 20, 30, 20))
    made.Build()
    return made.Shape()


def test_a_fillet_spilling_across_a_coplanar_seam_stays_occt_s_own():
    """同じ平面を割った継ぎ目を越えて丸めが続くのは、別の形に当たったのではない(OCCT の形のまま)。
    当たりと見なして吸収へ回し、継ぎ目を崖として肉を切って削り残していた(Codex レビューの反例)。"""
    shape = _box_with_split_top()
    index = _line_edge_at(shape, 0.0, 20.0)
    native = _native(shape, index, 3.0)
    assert native is not None, "前提: OCCT はこの継ぎ目を越えて丸められる"

    rounded = kernel.fillet_edges(shape, {index: 3.0})

    assert rounded["volume_after"] == pytest.approx(_brep_geometry.volume(native), rel=1e-9)


def test_absorbing_across_a_coplanar_seam_does_not_cut_at_the_seam():
    """OCCT が継ぎ目を越えられない割れ方でも、吸収は継ぎ目の先の肉を捨てず、割れていない箱を丸めた形と同じになる。"""
    shape = _split_box()
    index = _line_edge_at(shape, 0.0, 20.0)
    assert _native(shape, index, 3.0) is None, "前提: OCCT はこの割れ方では断る"

    rounded = kernel.fillet_edges(shape, {index: 3.0})

    whole = _box(0, 0, 0, 20, 30, 20)
    expected = _native(whole, _line_edge_at(whole, 0.0, 20.0), 3.0)
    assert rounded["volume_after"] == pytest.approx(_brep_geometry.volume(expected), rel=1e-7)


def test_an_existing_fillet_does_not_hide_a_hit_on_the_post_behind_it():
    """柱 B の根元と上縁を先に丸めておいても、柱 A の根元の大きな丸めが B に当たるのを見逃さない(B は残る)。
    継ぎ目の先を接線連続でたどったときは、B の根元の丸めを通って B の側面まで「支える面の続き」と見なし、B を消す
    OCCT の形をそのまま返した(Codex レビューの反例)。"""
    from OCP.BRepClass3d import BRepClass3d_SolidClassifier
    from OCP.TopAbs import TopAbs_IN

    disc, post_a, post_b = _cylinder(0.0, 0.0, 20.0, 3.0), _cylinder(0.0, 3.0, 5.0, 20.0), _cylinder(9.5, 3.0, 4.0, 20.0)
    with_b = _union(disc, post_b)
    b_root, b_top = _circle_edge(with_b, 4.0, 3.0, x=9.5), _circle_edge(with_b, 4.0, 23.0, x=9.5)
    b_rounded = kernel.fillet_edges(with_b, {b_root: 0.05, b_top: 0.5})["shape"]
    shape = _union(b_rounded, post_a)
    root_a = _circle_edge(shape, 5.0, 3.0)

    rounded = kernel.fillet_edges(shape, {root_a: 10.0})

    a_alone = _union(disc, post_a)
    expected = _boolean(BRepAlgoAPI_Fuse, _native(a_alone, _circle_edge(a_alone, 5.0, 3.0), 10.0), b_rounded)
    assert rounded["volume_after"] == pytest.approx(_brep_geometry.volume(expected), rel=1e-7)
    inside_b = BRepClass3d_SolidClassifier(rounded["shape"], gp_Pnt(9.5, 0.0, 20.0), 1e-7)
    assert inside_b.State() == TopAbs_IN


def test_two_separate_walls_in_one_plane_are_rounded_separately():
    """同じ高さに立つ離れた2枚の壁の根元を一緒に丸めても、それぞれ1本だけ丸めたときと同じ肉になる
    (同じ平面というだけで1組にまとめると、柱が最初の壁しか覆わず、もう一方の肉が残って断った。Codex レビューの反例)。"""
    shape = _union(_box(0, 0, 0, 40, 70, 3), _box(0, 0, 3, 3, 20, 23), _box(0, 40, 3, 3, 60, 23))
    roots = sorted(
        (edge for edge in query.describe_edges(shape)
         if edge["kind"] == "line" and all(abs(p[0] - 3) < 1e-6 and abs(p[2] - 3) < 1e-6 for p in (edge["start"], edge["end"]))),
        key=lambda edge: edge["start"][1],
    )
    assert len(roots) == 2
    before = _brep_geometry.volume(shape)

    both = kernel.fillet_edges(shape, {roots[0]["index"]: 22.0, roots[1]["index"]: 22.0})

    added = [kernel.fillet_edges(shape, {edge["index"]: 22.0})["volume_after"] - before for edge in roots]
    assert both["volume_after"] == pytest.approx(before + sum(added), rel=1e-7)


def test_a_footprint_whose_surface_curls_under_the_plate_is_still_a_footprint():
    """板から立ち上がって板の裏へ回り込むトーラスの足元も足元(穴でない)。柱の根元の丸めはトーラスを貫通し、
    「板と柱だけを丸めてからトーラスを結合」と同じ形になる(トーラスの面全体の重心で決めたときは穴と見なし、
    肉を欠いた。Codex レビューの反例)。"""
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeTorus

    plate, post = _box(0, -30, 0, 45, 30, 3), _cylinder(18.0, 3.0, 3.0, 20.0)
    torus = BRepPrimAPI_MakeTorus(gp_Ax2(gp_Pnt(0, 0, -4), gp_Dir(0, 1, 0), gp_Dir(1, 0, 0)), 10.0, 2.0).Shape()
    shape = _union(plate, post, torus)
    root = _circle_edge(shape, 3.0, 3.0, x=18.0)

    rounded = kernel.fillet_edges(shape, {root: 10.0})

    alone = _union(plate, post)
    expected = _boolean(BRepAlgoAPI_Fuse, _native(alone, _circle_edge(alone, 3.0, 3.0, x=18.0), 10.0), torus)
    assert rounded["volume_after"] == pytest.approx(_brep_geometry.volume(expected), rel=1e-7)


def test_a_tapered_post_overflowing_the_disc_rolls_over_the_rim():
    """円板(半径 25)の上の先細りの柱(根元 9 → 上 4)の根元を半径 20 で丸めると、球は傾いた柱と縁の円に接して転がる。
    傾いた柱の柱(支える面を法線へ押し出した立体)は辺から斜めに出るので、辺に沿う薄い層を2面の柱の共通部分から外し、
    肉が丸ごと捨てられたことがある。"""
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeCone

    cone = BRepPrimAPI_MakeCone(gp_Ax2(gp_Pnt(0, 0, 8), gp_Dir(0, 0, 1)), 9.0, 4.0, 40.0).Shape()
    shape = _union(_cylinder(0.0, 0.0, 25.0, 8.0), cone)
    root = _circle_edge(shape, 9.0, 8.0)

    rounded = kernel.fillet_edges(shape, {root: 20.0})

    added = rounded["volume_after"] - _brep_geometry.volume(shape)
    assert added == pytest.approx(_rolled_around_a_post(((8.0, 9.0), (48.0, 4.0)), 8.0, 25.0, 20.0), rel=_ROLLED_REL)
    assert _bounds(rounded["shape"]) == pytest.approx(_bounds(shape), abs=1e-6)
    assert _top_of_faces(rounded["shape"], _cylinder_of_radius(25.0)) == pytest.approx(8.0, abs=1e-6), "円板の側面が伸びた"


def _plane_at(distance: float):
    """原点から `distance` 離れた、法線が水平な平面(正方形の板の側面)。"""
    def on(surface):
        if surface.GetType() != GeomAbs_Plane:
            return False
        plane = surface.Plane()
        return abs(plane.Axis().Direction().Z()) < 1e-9 and abs(plane.Distance(gp_Pnt(0, 0, 0)) - distance) < 1e-9
    return on


def test_a_post_on_a_square_plate_rolls_over_the_straight_rims():
    """正方形の板(40×40×6)の中央の柱(半径 9)の根元を半径 14 で丸めると、球は辺の中ほどで板の縁を越え(9+14 > 20)、
    角の方では越えない(< 20√2)。板の側面は高くならず、肉は内接円の円板と外接円の円板で転がした肉の間に収まる
    (支える面が広いほど球は高く押し上げられ、肉は増える)。"""
    shape = _union(_box(-20, -20, 0, 20, 20, 6), _cylinder(0.0, 6.0, 9.0, 50.0))
    root = _circle_edge(shape, 9.0, 6.0)

    rounded = kernel.fillet_edges(shape, {root: 14.0})

    added = rounded["volume_after"] - _brep_geometry.volume(shape)
    wall = ((6.0, 9.0), (56.0, 9.0))
    inscribed, circumscribed = (_rolled_around_a_post(wall, 6.0, rim, 14.0) for rim in (20.0, 20.0 * math.sqrt(2.0)))
    assert inscribed * (1.0 - _ROLLED_REL) < added < circumscribed
    assert BRepCheck_Analyzer(rounded["shape"]).IsValid()
    assert _bounds(rounded["shape"]) == pytest.approx(_bounds(shape), abs=1e-6)
    assert _top_of_faces(rounded["shape"], _plane_at(20.0)) == pytest.approx(6.0, abs=1e-6), "板の側面が伸びた"


def test_a_ball_rolling_past_a_plate_corner_keeps_the_plate_height():
    """細長い板(y=±20、端 x=130)の端近くの柱(x=110・半径 9)の根元を半径 22 で丸めると、球は板の長い2辺と端の辺と
    角を越えて転がる。板は高くならず、肉は板の外へ出ない。"""
    shape = _union(_box(-20, -20, 0, 130, 20, 3), _cylinder(110.0, 3.0, 9.0, 60.0))
    root = _circle_edge(shape, 9.0, 3.0, x=110.0)

    rounded = kernel.fillet_edges(shape, {root: 22.0})

    assert rounded["volume_after"] > _brep_geometry.volume(shape)
    assert BRepCheck_Analyzer(rounded["shape"]).IsValid()
    assert _bounds(rounded["shape"]) == pytest.approx(_bounds(shape), abs=1e-6)
    sides = lambda surface: surface.GetType() == GeomAbs_Plane and abs(surface.Plane().Axis().Direction().Z()) < 1e-9
    assert _top_of_faces(rounded["shape"], sides) == pytest.approx(3.0, abs=1e-6), "板の側面が伸びた"


def test_a_wall_leaning_out_past_the_rim_keeps_the_material_under_it():
    """床(x=-20..20)の根元から 45° で床の縁の外へ張り出す壁の根元を半径 20 で丸めると、球は壁と床の縁 (20, 3) に接し、
    肉は縁の真上より外(壁の下)まで続く。床の柱の外を捨てたときは、縁の真上に縦の面が残って肉が 0.8% 欠けた
    (Codex レビューの反例)。"""
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakePolygon
    from OCP.BRepClass3d import BRepClass3d_SolidClassifier
    from OCP.BRepPrimAPI import BRepPrimAPI_MakePrism
    from OCP.TopAbs import TopAbs_IN
    from OCP.gp import gp_Vec

    outline = BRepBuilderAPI_MakePolygon()
    for x, z in ((-5, 3), (0, 3), (60, 63), (55, 63)):
        outline.Add(gp_Pnt(x, 0, z))
    outline.Close()
    wall = BRepPrimAPI_MakePrism(BRepBuilderAPI_MakeFace(outline.Wire()).Face(), gp_Vec(0, 30, 0)).Shape()
    shape = _union(_box(-20, 0, 0, 20, 30, 3), wall)
    root = _line_edge_at(shape, 0.0, 3.0)

    rounded = kernel.fillet_edges(shape, {root: 20.0})

    # 断面(x, z): 球の中心は壁 z = x + 3 から 20、縁の点 (20, 3) から 20。肉は「辺の点・縁の点・壁の接点」の三角形から、
    # 縁の点と壁の接点を結ぶ弦と球の弧の間(弓形)を除いたもの
    r, gap = 20.0, 20.0 * math.sqrt(2.0) - 3.0  # 中心は cx − cz = gap の線の上
    cx = ((20.0 + 3.0 + gap) + math.sqrt((20.0 + 3.0 + gap) ** 2 - 2.0 * (400.0 + (3.0 + gap) ** 2 - r * r))) / 2.0
    cz = cx - gap
    tx, tz = cx - r / math.sqrt(2.0), cz + r / math.sqrt(2.0)  # 壁の接点
    triangle = abs((20.0 - 0.0) * (tz - 3.0) - (tx - 0.0) * (3.0 - 3.0)) / 2.0
    chord = math.hypot(tx - 20.0, tz - 3.0)
    angle = 2.0 * math.asin(chord / (2.0 * r))
    exact = 30.0 * (triangle - r * r / 2.0 * (angle - math.sin(angle)))
    added = rounded["volume_after"] - _brep_geometry.volume(shape)
    assert added == pytest.approx(exact, rel=_ROLLED_REL)
    assert BRepClass3d_SolidClassifier(rounded["shape"], gp_Pnt(22.1, 15.0, 25.0), 1e-7).State() == TopAbs_IN
    rim_side = lambda surface: surface.GetType() == GeomAbs_Plane and abs(surface.Plane().Location().X() - 20.0) < 1e-9 \
        and abs(abs(surface.Plane().Axis().Direction().X()) - 1.0) < 1e-9
    assert _top_of_faces(rounded["shape"], rim_side) == pytest.approx(3.0, abs=1e-6), "床の側面が伸びた"


def test_a_post_straddling_the_plate_edge_does_not_turn_the_air_beyond_the_rim_into_material():
    """板(x,y=±20)の縁 x=20 にまたがって立つ柱(中心 (18, 0)・半径 5)の根元の円弧を半径 20 で丸めても、板の縁の外の空気
    (板にも柱にも入らない点 (22, -10, 4))は肉にならない。張り出した壁のために縁の外を角へ戻す範囲を、相手の面の接点が
    縁の外にある所に絞る前は、ここを肉にした(Codex レビューの反例)。"""
    from OCP.BRepClass3d import BRepClass3d_SolidClassifier
    from OCP.TopAbs import TopAbs_OUT

    shape = _union(_box(-20, -20, 0, 20, 20, 3), _cylinder(18.0, 3.0, 5.0, 60.0))
    def middle_x(index):
        curve = BRepAdaptor_Curve(TopoDS.Edge_s(_brep_topology.edge_of(shape, index)))
        return curve.Value(0.5 * (curve.FirstParameter() + curve.LastParameter())).X()

    roots = [  # 板の上に立つ根元の円弧(縁の外へ張り出した柱の底の円弧は除く)
        edge["index"] for edge in query.describe_edges(shape)
        if edge["kind"] == "circle" and abs(edge["start"][2] - 3.0) < 1e-6 and middle_x(edge["index"]) < 20.0
    ]
    assert roots

    rounded = kernel.fillet_edges(shape, {index: 20.0 for index in roots})

    assert BRepCheck_Analyzer(rounded["shape"]).IsValid()
    assert BRepClass3d_SolidClassifier(rounded["shape"], gp_Pnt(22.0, -10.0, 4.0), 1e-7).State() == TopAbs_OUT


def test_a_hole_narrower_than_the_sample_spacing_is_still_rolled_into():
    """柱の根元の丸めの足が、半径 0.5 の小さな穴をかすめる(64 点の標本どうしの間に収まる)ときも、球は穴の縁に乗って
    転がり、穴の壁は高くならない。標本だけを見ていたときは縁を越えない形として扱い、穴の壁が 0.02mm 伸びた
    (Codex レビューの反例)。"""
    theta = math.pi / 64
    disc_and_post = _union(_cylinder(0.0, 0.0, 20.0, 3.0), _cylinder(0.0, 3.0, 5.0, 60.0))
    hole = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(11 * math.cos(theta), 11 * math.sin(theta), -1), gp_Dir(0, 0, 1)), 0.5, 10.0).Shape()
    shape = kernel.boolean_bodies(disc_and_post, [hole], "cut")["shape"]
    root = _circle_edge(shape, 5.0, 3.0)

    rounded = kernel.fillet_edges(shape, {root: 6.0})

    assert BRepCheck_Analyzer(rounded["shape"]).IsValid()
    assert _top_of_faces(rounded["shape"], _cylinder_of_radius(0.5)) == pytest.approx(3.0, abs=1e-6), "穴の壁が伸びた"


_LYING_CYLINDER_CHILD = """
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt
from duocad import brep_geometry, kernel, query

big = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(0, -15, 0), gp_Dir(0, 1, 0)), 20.0, 30.0).Shape()
post = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(0, 7, 10), gp_Dir(0, 0, 1)), 5.0, 40.0).Shape()
shape = kernel.boolean_bodies(big, [post], "union")["shape"]
root = [edge["index"] for edge in query.describe_edges(shape) if edge["kind"] == "other"][0]
out = kernel.fillet_edges(shape, {root: 12.0})
print(out["volume_after"] > brep_geometry.volume(shape), BRepCheck_Analyzer(out["shape"]).IsValid())
print("survived")
"""


def test_rounding_a_post_on_a_lying_cylinder_past_its_end_does_not_kill_the_process():
    """横倒しの円柱(半径 20・長さ 30)に立つ柱の根元(交線が3本の辺に分かれる)を、円柱の端の縁を越える半径 12 で丸めても
    プロセスが落ちない(辺ごとの管を1回の引き算にまとめて渡したときは、アクセス違反で落ちた。Codex レビューの反例。
    別プロセスで試す)。"""
    import subprocess
    import sys

    from duocad.paths import REPO_ROOT

    done = subprocess.run(
        [sys.executable, "-X", "faulthandler", "-c", _LYING_CYLINDER_CHILD],
        cwd=REPO_ROOT, capture_output=True, text=True, timeout=300,
    )
    assert done.returncode == 0, (done.returncode, done.stderr[-800:])
    assert done.stdout.splitlines() == ["True True", "survived"], done.stdout


def test_a_hole_on_the_feet_track_of_an_elliptic_post_is_noticed():
    """楕円柱(半軸 20・2)の根元を半径 10 で丸めるとき、足の軌跡の上の小さな穴(半径 0.5)で球が縁に乗ることを見つける
    (足の軌跡の媒介変数を辺の媒介変数へ比例配分で戻したときは、足の進む速さが変わるので足した標本が穴の外に置かれ、
    見落とした。Codex レビューの反例)。この形は楕円の両端の管を引いた結果が検査を通らず、丸めそのものはふつうの肉に戻る。"""
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakeWire
    from OCP.BRepPrimAPI import BRepPrimAPI_MakePrism
    from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE
    from OCP.TopExp import TopExp
    from OCP.TopTools import TopTools_IndexedDataMapOfShapeListOfShape
    from OCP.gp import gp_Elips, gp_Vec
    from duocad import kernel_overflow

    outline = BRepBuilderAPI_MakeWire(BRepBuilderAPI_MakeEdge(gp_Elips(gp_Ax2(gp_Pnt(0, 0, 3), gp_Dir(0, 0, 1)), 20.0, 2.0)).Edge()).Wire()
    post = BRepPrimAPI_MakePrism(BRepBuilderAPI_MakeFace(outline).Face(), gp_Vec(0, 0, 40)).Shape()
    hole = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(28.95130879, -4.50746646, -1), gp_Dir(0, 0, 1)), 0.5, 10.0).Shape()
    shape = kernel.boolean_bodies(_union(_box(-50, -50, 0, 50, 50, 3), post), [hole], "cut")["shape"]
    (root,) = [
        edge["index"] for edge in query.describe_edges(shape)
        if edge["kind"] != "line" and abs(edge["start"][2] - 3.0) < 1e-6 and abs(edge["start"][0]) <= 20.01
    ]
    edge = _brep_topology.edge_of(shape, root)
    edge_faces = TopTools_IndexedDataMapOfShapeListOfShape()
    TopExp.MapShapesAndAncestors_s(shape, TopAbs_EDGE, TopAbs_FACE, edge_faces)
    columns = kernel_overflow._Columns(shape, edge_faces)
    supports = [kernel_overflow._Support(face, [edge], columns) for face in edge_faces.FindFromKey(edge)]
    (wire,) = kernel_overflow._smooth_wires([edge])

    path = kernel_overflow._RollingPath(wire, supports, 10.0)

    assert path.states - {0}, "球が穴の縁に乗るのを見落とした"


def test_a_trimming_cut_that_does_not_partition_the_material_is_refused(monkeypatch):
    """落ちたら: 柱で切った「外」と「中」の体積が肉と合わない分割(issue #209 の壊れた cut)を、吸収が断らずに通している。"""
    from OCP.BRep import BRep_Builder
    from OCP.TopoDS import TopoDS_Compound

    from duocad import kernel_overflow

    plate = BRepPrimAPI_MakeBox(gp_Pnt(-20, -20, 0), gp_Pnt(20, 20, 3)).Shape()
    index = _line_edge_at(plate, 20.0, 3.0)
    real = kernel_overflow._boolean

    class _Nothing:
        def Shape(self):
            compound = TopoDS_Compound()
            BRep_Builder().MakeCompound(compound)
            return compound

    def broken(kind, first, second, fuzzy=0.0):
        return _Nothing() if kind == "common" else real(kind, first, second, fuzzy)

    monkeypatch.setattr(kernel_overflow, "_boolean", broken)
    with pytest.raises(kernel_overflow.Unsupported, match="did not partition"):
        kernel_overflow.absorb(plate, _brep_topology._edge_map(plate), {index: 5.0})


# 楕円のカップ3本の歯ブラシ立て(本人の実物の寸法。板は丸い外形の代わりに十分大きい長方形)。外壁どうしの隙間は
# A-B 2.52・A-C 2.44・B-C 2.10、壁の厚さ 2.4〜2.5、カップの底は板の上面と同じ高さ。
_PLATE_TOP = 2.4
_CUPS = {  # 中心, 外の全幅×全高, 内の全幅×全高
    "A": ((12.0, 10.4), (17.8, 14.8), (13.0, 10.0)),
    "B": ((0.0, -7.4), (26.8, 20.8), (22.0, 16.0)),
    "C": ((-10.3, 11.5), (22.0, 16.0), (17.0, 11.0)),
}


def _elliptic_prism(center, size, z0: float, z1: float):
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakeWire
    from OCP.BRepPrimAPI import BRepPrimAPI_MakePrism
    from OCP.gp import gp_Elips, gp_Vec

    (cx, cy), (width, height) = center, size
    axis = gp_Ax2(gp_Pnt(cx, cy, z0), gp_Dir(0, 0, 1), gp_Dir(1, 0, 0) if width >= height else gp_Dir(0, 1, 0))
    edge = BRepBuilderAPI_MakeEdge(gp_Elips(axis, max(width, height) / 2, min(width, height) / 2)).Edge()
    face = BRepBuilderAPI_MakeFace(BRepBuilderAPI_MakeWire(edge).Wire()).Face()
    return BRepPrimAPI_MakePrism(face, gp_Vec(0, 0, z1 - z0)).Shape()


def _cup_stand():
    body = _union(_box(-30, -25, 0, 30, 28, _PLATE_TOP), *[_elliptic_prism(c, outer, 0.0, 40.0) for c, outer, _ in _CUPS.values()])
    inners = [_elliptic_prism(c, inner, _PLATE_TOP, 41.0) for c, _, inner in _CUPS.values()]
    return kernel.boolean_bodies(body, inners, "cut")["shape"]


def _cup_root(shape, key: str) -> int:
    """カップの外壁と平面の間の辺の1本(前の丸めで根元が割れていても、残りは連なりで丸まる)。"""
    from OCP.GeomAbs import GeomAbs_SurfaceOfExtrusion
    from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE
    from OCP.TopExp import TopExp
    from OCP.TopTools import TopTools_IndexedDataMapOfShapeListOfShape

    (cx, cy), (width, height), _ = _CUPS[key]
    edge_faces = TopTools_IndexedDataMapOfShapeListOfShape()
    TopExp.MapShapesAndAncestors_s(shape, TopAbs_EDGE, TopAbs_FACE, edge_faces)

    def kind(face):
        return BRepAdaptor_Surface(TopoDS.Face_s(face)).GetType()

    def outer_wall(face):
        if kind(face) != GeomAbs_SurfaceOfExtrusion:
            return False
        ellipse = BRepAdaptor_Surface(TopoDS.Face_s(face)).BasisCurve().Ellipse()
        centre = ellipse.Location()
        return abs(centre.X() - cx) < 1e-6 and abs(centre.Y() - cy) < 1e-6 and abs(2 * ellipse.MajorRadius() - max(width, height)) < 1e-6

    edge_map = _brep_topology._edge_map(shape)
    for index in range(1, edge_map.Extent() + 1):
        faces = _brep_topology.listed(edge_faces.FindFromKey(edge_map.FindKey(index)))
        if any(outer_wall(face) for face in faces) and any(kind(face) == GeomAbs_Plane for face in faces):
            return index
    raise AssertionError(f"no root edge of cup {key}")


def _filled_cavities(shape) -> dict:
    """各カップの内側(底の上 1e-4 から縁まで、内壁から 0.01 内側)にある本体の体積。空なら 0。"""
    return {
        key: _brep_geometry.volume(_boolean(
            BRepAlgoAPI_Common, shape, _elliptic_prism(c, (inner[0] - 0.02, inner[1] - 0.02), _PLATE_TOP + 1e-4, 40.0)
        ))
        for key, (c, _, inner) in _CUPS.items()
    }


def _local_volumes(shape) -> list:
    """板のまわりを 4×4 の箱に割った、箱ごとの本体の体積(形の比較。箱の面は本体の面と重ならない位置に置く)。"""
    xs, ys = (-31.0, -15.3, 0.3, 15.7, 31.0), (-26.0, -11.9, 1.3, 15.1, 29.0)
    return [
        _brep_geometry.volume(_boolean(BRepAlgoAPI_Common, shape, _box(x0, y0, -1.0, x1, y1, 12.0)))
        for x0, x1 in zip(xs, xs[1:]) for y0, y1 in zip(ys, ys[1:])
    ]


def _fused(shapes):
    result = shapes[0]
    for other in shapes[1:]:
        result = _boolean(BRepAlgoAPI_Fuse, result, other)
    return result


@pytest.mark.parametrize("radius", [1.9, 7.0])
def test_rounding_cup_roots_together_matches_rounding_each_alone_and_keeps_the_cups_empty(radius):
    """落ちたら: 一度に丸めた形が1本ずつ丸めた形の和集合と違う(重なる丸め同士で肉が欠ける・離れる。1.9 は B-C で重なる)か、
    肉が隣のカップの壁を突き抜けて内側の底に盛り上がった(半径 7)。"""
    shape = _cup_stand()
    roots = {key: _cup_root(shape, key) for key in _CUPS}

    together = kernel.fillet_edges(shape, {index: radius for index in roots.values()})["shape"]

    alone = [kernel.fillet_edges(shape, {index: radius})["shape"] for index in roots.values()]
    assert BRepCheck_Analyzer(together).IsValid()
    assert len(_brep_topology.split_solids(together)) == 1
    for rounded in (together, *alone):
        assert _filled_cavities(rounded) == pytest.approx({key: 0.0 for key in _CUPS}, abs=1e-6)
    added = _brep_geometry.volume(together) - _brep_geometry.volume(shape)
    assert _local_volumes(together) == pytest.approx(_local_volumes(_fused(alone)), abs=1e-5 * added)


def test_rounding_the_next_cup_over_the_first_rounding_matches_both_rounded_alone():
    """落ちたら: 1本目の丸めがかぶさった2本目の根元を、丸めの面に接する辺で断るか、その面を支えにした別の肉にした
    (元の形で1本ずつ丸めた形の和集合にならない)。"""
    shape = _cup_stand()
    first = kernel.fillet_edges(shape, {_cup_root(shape, "A"): 4.0})["shape"]

    second = kernel.fillet_edges(first, {_cup_root(first, "B"): 4.0})["shape"]

    alone = [kernel.fillet_edges(shape, {_cup_root(shape, key): 4.0})["shape"] for key in ("A", "B")]
    assert BRepCheck_Analyzer(second).IsValid()
    assert _filled_cavities(second) == pytest.approx({key: 0.0 for key in _CUPS}, abs=1e-6)
    added = _brep_geometry.volume(second) - _brep_geometry.volume(shape)
    assert _local_volumes(second) == pytest.approx(_local_volumes(_fused(alone)), abs=1e-5 * added)


def test_the_floor_edge_inside_a_cup_is_not_cut_away_by_the_cup_itself():
    """落ちたら: カップの内側の底の辺の肉を、そのカップ自身の内側として引いて消した。"""
    from duocad import kernel_overflow

    plate, cup = _box(-20, -20, 0, 20, 20, 3), _cylinder(0.0, 0.0, 10.0, 25.0)
    shape = kernel.boolean_bodies(_union(plate, cup), [_cylinder(0.0, 3.0, 8.0, 30.0)], "cut")["shape"]
    floor = _circle_edge(shape, 8.0, 3.0)

    absorbed = kernel_overflow.absorb(shape, _brep_topology._edge_map(shape), {floor: 2.0}).shape

    assert _brep_geometry.volume(absorbed) == pytest.approx(_brep_geometry.volume(_native(shape, floor, 2.0)), rel=1e-6)


def test_a_carving_cut_that_keeps_the_rounded_wedge_is_redone_with_a_fuzzy_value(monkeypatch):
    """落ちたら: くさびから丸めたくさびを引く cut が壊れた回(丸めたくさびが丸ごと肉に残る)を見分けず、ファジー値で引き直さない。"""
    from duocad import kernel_overflow

    plate = _box(-20, -20, 0, 20, 20, 3)
    index = _line_edge_at(plate, 20.0, 3.0)
    honest = kernel_overflow.absorb(plate, _brep_topology._edge_map(plate), {index: 5.0}).shape
    real = kernel_overflow._boolean
    calls = []

    class _Both:
        def __init__(self, *shapes):
            self._shape = _brep_topology.compound(list(shapes))

        def Shape(self):
            return self._shape

    def broken(kind, first, second, fuzzy=0.0):
        made = real(kind, first, second, fuzzy)
        calls.append((kind, fuzzy))
        if len(calls) == 1 and kind == "cut" and fuzzy == 0.0:
            return _Both(made.Shape(), second)
        return made

    monkeypatch.setattr(kernel_overflow, "_boolean", broken)
    absorbed = kernel_overflow.absorb(plate, _brep_topology._edge_map(plate), {index: 5.0}).shape

    assert calls[1] == ("cut", kernel_overflow._TRIM_FUZZY)
    assert _brep_geometry.volume(absorbed) == pytest.approx(_brep_geometry.volume(honest), rel=1e-6)


def _root_edges(shape, is_wall, below: float) -> list:
    """`is_wall` の面と平面の間の辺のうち、中点の高さが `below` 未満のもの。"""
    from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE
    from OCP.TopExp import TopExp
    from OCP.TopTools import TopTools_IndexedDataMapOfShapeListOfShape

    edge_map = _brep_topology._edge_map(shape)
    edge_faces = TopTools_IndexedDataMapOfShapeListOfShape()
    TopExp.MapShapesAndAncestors_s(shape, TopAbs_EDGE, TopAbs_FACE, edge_faces)
    found = []
    for index in range(1, edge_map.Extent() + 1):
        edge = edge_map.FindKey(index)
        surfaces = [BRepAdaptor_Surface(TopoDS.Face_s(face)) for face in _brep_topology.listed(edge_faces.FindFromKey(edge))]
        curve = BRepAdaptor_Curve(TopoDS.Edge_s(edge))
        middle = curve.Value(0.5 * (curve.FirstParameter() + curve.LastParameter()))
        if any(map(is_wall, surfaces)) and any(s.GetType() == GeomAbs_Plane for s in surfaces) and middle.Z() < below:
            found.append(index)
    return found


def test_a_column_on_a_shallow_crease_of_the_plate_is_not_taken_for_a_previous_rounding():
    """落ちたら: 板の上面が 3° 折れる所に立つ柱の根元で、平面どうしの浅い折れ目を前の丸めと取り違え、丸めが失敗する。"""
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakePolygon
    from OCP.BRepPrimAPI import BRepPrimAPI_MakePrism
    from OCP.gp import gp_Vec

    rise = 20.0 * math.tan(math.radians(3.0))
    outline = BRepBuilderAPI_MakePolygon()
    for x, z in ((-20, 0), (-20, 3), (0, 3), (20, 3 + rise), (20, 0)):
        outline.Add(gp_Pnt(x, -20, z))
    outline.Close()
    plate = BRepPrimAPI_MakePrism(BRepBuilderAPI_MakeFace(outline.Wire()).Face(), gp_Vec(0, 40, 0)).Shape()
    body = _union(plate, BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1)), 5, 35).Shape())
    roots = _root_edges(body, _cylinder_of_radius(5.0), 10.0)

    rounded = kernel.fillet_edges(body, {index: 25.0 for index in roots})["shape"]

    assert _brep_geometry.volume(rounded) > _brep_geometry.volume(body)


def test_the_rim_of_a_tilted_cup_is_measured_on_its_wall_not_on_its_bounding_box():
    """落ちたら: 傾いた底の空きの縁の高さを壁の外接箱の隅で測り、縁より上の肉まで引く(同じ形を回すと体積が変わる)。"""
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
    from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
    from OCP.gp import gp_Ax1, gp_Trsf

    cup = _boolean(BRepAlgoAPI_Cut, _cylinder(0.0, 0.0, 5.0, 5.0), _cylinder(0.0, 3.0, 4.0, 3.0))
    body = _union(_box(-30, -20, 0, 30, 20, 3), _cylinder(-12.0, 0.0, 4.0, 25.0), cup)
    volumes = []
    for degrees in (0.0, 45.0):
        turn = gp_Trsf()
        turn.SetRotation(gp_Ax1(gp_Pnt(0, 0, 0), gp_Dir(0, 1, 0)), math.radians(degrees))
        turned = BRepBuilderAPI_Transform(body, turn, True).Shape()
        upright, edges = turn.Inverted(), query.describe_edges(turned)
        column = lambda s: s.GetType() == GeomAbs_Cylinder and abs(s.Cylinder().Radius() - 4.0) < 1e-9  # noqa: E731
        roots = [index for index in _root_edges(turned, column, math.inf)
                 if gp_Pnt(*edges[index - 1]["start"]).Transformed(upright).Z() < 3.5
                 and gp_Pnt(*edges[index - 1]["start"]).Transformed(upright).X() < -6.0]
        assert len(roots) == 1
        volumes.append(_brep_geometry.volume(kernel.fillet_edges(turned, {roots[0]: 12.0})["shape"]))

    assert volumes[1] == pytest.approx(volumes[0], abs=1e-4)


def test_a_cup_floor_split_into_two_faces_is_still_kept_empty():
    """落ちたら: 同じ平面の2面に割れたカップの床を空きの底と見なさず、隣のカップの丸めの肉が内側に残る。"""
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge
    from OCP.BRepFeat import BRepFeat_SplitShape

    stand = _cup_stand()
    floor = next(
        _brep_topology.face_of(stand, face["index"]) for face in query.describe_faces(stand)
        if face["normal"][2] > 0.9 and abs(face["center"][2] - _PLATE_TOP) < 1e-6
        and abs(face["center"][0]) < 0.5 and abs(face["center"][1] + 7.4) < 0.5
    )
    splitter = BRepFeat_SplitShape(stand)
    splitter.Add(BRepBuilderAPI_MakeEdge(gp_Pnt(0, -15.4, _PLATE_TOP), gp_Pnt(0, 0.6, _PLATE_TOP)).Edge(), TopoDS.Face_s(floor))
    splitter.Build()
    split = splitter.Shape()

    rounded = kernel.fillet_edges(split, {_cup_root(split, "A"): 7.0})["shape"]

    assert _filled_cavities(rounded)["B"] == pytest.approx(0.0, abs=1e-6)


def _split_face(shape, face, edges):
    from OCP.BRepFeat import BRepFeat_SplitShape

    splitter = BRepFeat_SplitShape(shape)
    for edge in edges:
        splitter.Add(edge, TopoDS.Face_s(face))
    splitter.Build()
    return splitter.Shape()


def _floor_near(shape, x: float, y: float, z: float):
    return _brep_topology.face_of(shape, min(
        (face for face in query.describe_faces(shape) if face["normal"][2] > 0.9 and abs(face["center"][2] - z) < 1e-6),
        key=lambda face: math.hypot(face["center"][0] - x, face["center"][1] - y),
    )["index"])


def test_rounding_the_floor_edge_of_a_cup_whose_floor_is_split_keeps_the_whole_rounding():
    """落ちたら: 割れた床の面ごとに内側を作り、底の辺を含まない切れ端の内側で丸めの肉を削る(割らない床と体積が変わる)。"""
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge
    from OCP.gp import gp_Circ

    cup = _boolean(BRepAlgoAPI_Cut, _cylinder(0.0, 0.0, 5.0, 5.0), _cylinder(0.0, 3.0, 4.0, 3.0))
    seam = BRepBuilderAPI_MakeEdge(gp_Circ(gp_Ax2(gp_Pnt(0, 0, 3), gp_Dir(0, 0, 1)), 2.0)).Edge()
    volumes = []
    for shape in (cup, _split_face(cup, _floor_near(cup, 0.0, 0.0, 3.0), [seam])):
        floor_edge = next(edge["index"] for edge in query.describe_edges(shape)
                          if abs(edge["start"][2] - 3.0) < 1e-6 and abs(math.hypot(*edge["start"][:2]) - 4.0) < 1e-6)
        volumes.append(_brep_geometry.volume(kernel.fillet_edges(shape, {floor_edge: 3.0})["shape"]))

    assert volumes[1] == pytest.approx(volumes[0], abs=1e-6)


def test_a_cup_floor_with_a_hole_split_into_two_faces_is_still_kept_empty():
    """落ちたら: 穴の縁が割れた床の面の外側の輪に入り、下がる穴の壁で空きを見落として、隣のカップの丸めの肉が内側に残る。"""
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge

    holed = _boolean(BRepAlgoAPI_Cut, _cup_stand(), BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(0, -7.4, -1), gp_Dir(0, 0, 1)), 1.0, 10.0).Shape())
    z = _PLATE_TOP
    split = _split_face(holed, _floor_near(holed, 0.0, -7.4, z), [
        BRepBuilderAPI_MakeEdge(gp_Pnt(0, -15.4, z), gp_Pnt(0, -8.4, z)).Edge(),
        BRepBuilderAPI_MakeEdge(gp_Pnt(0, -6.4, z), gp_Pnt(0, 0.6, z)).Edge(),
    ])

    rounded = kernel.fillet_edges(split, {_cup_root(split, "A"): 7.0})["shape"]

    assert _filled_cavities(rounded)["B"] == pytest.approx(0.0, abs=1e-6)


# --------------------------------------------------------------------------------------
# 丸める辺の端の面が、辺に直角でない(docs/FILLET_OVERFLOW.md「辺の端の面が斜めのとき」)
# --------------------------------------------------------------------------------------
def _prism(points, along):
    polygon = BRepBuilderAPI_MakePolygon()
    for point in points:
        polygon.Add(gp_Pnt(*point))
    polygon.Close()
    return BRepPrimAPI_MakePrism(BRepBuilderAPI_MakeFace(polygon.Wire(), True).Face(), gp_Vec(*along)).Shape()


def _edge_between(shape, start, end) -> int:
    (found,) = [
        edge["index"] for edge in query.describe_edges(shape)
        if edge["kind"] == "line"
        and all(any(math.dist(point, other) < 1e-6 for other in (edge["start"], edge["end"])) for point in (start, end))
    ]
    return found


def _leaning_wall(degrees: float):
    """水平な天板の端に、Y 軸まわりに傾いた厚さ 4 の壁。丸める辺は壁の外面と y=15 の面の間(天面にも底面にも直角でない)。"""
    k = math.tan(math.radians(degrees))
    shift, under = 4.0 / math.cos(math.radians(degrees)), 17.6
    profile = [(0, 0, 0), (20 * k, 0, 20), (30, 0, 20), (30, 0, under), (under * k + shift, 0, under), (shift, 0, 0)]
    shape = _prism(profile, (0, 15, 0))
    return shape, _edge_between(shape, (0, 15, 0), (20 * k, 15, 20))


def _corner_cut_off(shape, degrees: float, radius: float):
    """`_leaning_wall` の辺に沿う断面「角の正方形 − 四分円」の長い柱を引いた形(端の外と壁の裏は空気なので、これが丸めた形)。"""
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakeWire
    from OCP.GC import GC_MakeArcOfCircle

    along = gp_Vec(math.sin(math.radians(degrees)), 0.0, math.cos(math.radians(degrees)))
    into_end = gp_Vec(along.Z(), 0.0, -along.X())  # 壁の厚みの向き
    into_side = gp_Vec(0.0, -1.0, 0.0)
    corner = gp_Pnt(0.0, 15.0, 0.0).Translated(along.Multiplied(-10.0))
    one, two = corner.Translated(into_end.Multiplied(radius)), corner.Translated(into_side.Multiplied(radius))
    centre = one.Translated(into_side.Multiplied(radius))
    middle = centre.Translated((into_end + into_side).Multiplied(-radius / math.sqrt(2.0)))
    wire = BRepBuilderAPI_MakeWire(
        BRepBuilderAPI_MakeEdge(corner, one).Edge(),
        BRepBuilderAPI_MakeEdge(GC_MakeArcOfCircle(one, middle, two).Value()).Edge(),
        BRepBuilderAPI_MakeEdge(two, corner).Edge(),
    ).Wire()
    tool = BRepPrimAPI_MakePrism(BRepBuilderAPI_MakeFace(wire, True).Face(), along.Multiplied(40.0)).Shape()
    if _brep_geometry.volume(tool) < 0:
        tool.Reverse()
    return _boolean(BRepAlgoAPI_Cut, shape, tool)


@pytest.mark.parametrize("radius", [4.0, 4.5])
def test_a_wall_leaning_under_a_flat_top_leaves_no_sheet_at_the_end(radius):
    """落ちたら: 半径が面の幅(4)以上のとき、丸めの肉が端の面まで届かず、天面の下に厚さ 0〜R·tan(傾き) のくさび形の板が残る。"""
    shape, index = _leaning_wall(1.5)

    rounded = kernel.fillet_edges(shape, {index: radius})["shape"]

    expected = _corner_cut_off(shape, 1.5, radius)
    assert _brep_geometry.volume(rounded) == pytest.approx(_brep_geometry.volume(expected), abs=1e-4)
    assert _brep_topology.face_count(rounded) == _brep_topology.face_count(expected)
    assert BRepCheck_Analyzer(rounded).IsValid()


def _bracket_with_leaning_ends(degrees: float):
    """L 字の凹の辺(Y 方向。床の上面 z=3・壁の内面 x=3)の両端を、X 軸まわりに傾いた平面で切った形。"""
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Common

    body = _prism([(0, -30, 0), (20, -30, 0), (20, -30, 3), (3, -30, 3), (3, -30, 15), (0, -30, 15)], (0, 60, 0))
    k = math.tan(math.radians(degrees))
    low, high = 10.0 + 4.0 * k, 10.0 - 13.0 * k  # z=-1 と z=16 での端の |y|(z=3 で 10)
    clip = _prism([(-1, -low, -1), (-1, low, -1), (-1, high, 16), (-1, -high, 16)], (22, 0, 0))
    shape = _boolean(BRepAlgoAPI_Common, body, clip)
    return shape, _line_edge_at(shape, 3.0, 3.0)


def _steep_block(degrees: float):
    """縦の辺の上端の面が大きく倒れた箱(肉が辺の外接箱よりずっと上まである)。"""
    shape = _prism([(0, 0, 0), (20, 0, 0), (20, 0, 20 + 20 * math.tan(math.radians(degrees))), (0, 0, 20)], (0, 20, 0))
    return shape, _edge_between(shape, (0, 0, 0), (0, 0, 20))


def _wall_with_split_top():
    """端の面(天面)が丸めの幅の中で2面に割れた傾いた壁。"""
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge

    shape, _ = _leaning_wall(5.0)
    top = _floor_near(shape, 15.0, 7.5, 20.0)
    start = 20 * math.tan(math.radians(5.0))
    split = _split_face(shape, top, [BRepBuilderAPI_MakeEdge(gp_Pnt(start, 14, 20), gp_Pnt(30, 14, 20)).Edge()])
    return split, _edge_between(split, (0, 15, 0), (start, 15, 20))


@pytest.mark.parametrize("build", [
    lambda: _leaning_wall(-20.0),  # 端の面が支える面の外へ/内へ倒れる(両端で逆向き)
    lambda: _steep_block(74.0),
    lambda: _bracket_with_leaning_ends(30.0),  # 凹の辺。端の辺が丸める辺と鋭角(球の足が端の辺を越える)
    lambda: _bracket_with_leaning_ends(-30.0),
], ids=["leaning-wall", "steep-end", "concave-receding", "concave-widening"])
def test_absorbing_up_to_a_leaning_end_face_matches_occt(build):
    """落ちたら: 吸収の肉が斜めの端の面の手前で切れるか越える(OCCT が丸められる半径で、OCCT の形とずれる)。"""
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut

    from duocad import kernel_overflow

    shape, index = build()
    native = _native(shape, index, 2.0)
    assert native is not None, "前提: OCCT はこの半径を丸める"

    absorbed = kernel_overflow.absorb(shape, _brep_topology._edge_map(shape), {index: 2.0}).shape

    apart = _brep_geometry.volume(_boolean(BRepAlgoAPI_Cut, absorbed, native)) + _brep_geometry.volume(
        _boolean(BRepAlgoAPI_Cut, native, absorbed)
    )
    assert apart == pytest.approx(0.0, abs=1e-3)


@pytest.mark.parametrize("length, radius", [(0.05, 2.0), (5.0, 12.0)])
def test_the_two_leaning_ends_of_a_short_edge_do_not_undo_each_other(length, radius):
    """落ちたら: 片方の端で足す三角柱が、反対の端で切った分を埋め戻し、端の面の外へ肉が出る。"""
    from duocad import kernel_overflow

    section = [(0, 0), (20, 0), (20, 3), (3, 3), (3, 15), (0, 15)]  # 面積 96。両端の面は平行なので、体積は断面積 × length
    shape = _prism([(x, 2.0 * (x + z - 6), z) for x, z in section], (0, length, 0))
    index = _line_edge_at(shape, 3.0, 3.0)

    absorbed = kernel_overflow.absorb(shape, _brep_topology._edge_map(shape), {index: radius}).shape

    area = 96.0 + radius * radius * (1.0 - math.pi / 4.0)
    assert _brep_geometry.volume(absorbed) == pytest.approx(area * length, abs=1e-4)
    assert BRepCheck_Analyzer(absorbed).IsValid()


def test_the_two_edges_an_oblique_slot_splits_are_rounded_like_the_whole_edge():
    """落ちたら: 切り欠きの片側の端で引く分が、向かいの端で足した分を削り、丸めの肉が欠ける(端を処理する順で結果が変わる)。"""
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut

    from duocad import kernel_overflow

    section = [(0, 0), (20, 0), (20, 3), (3, 3), (3, 15), (0, 15)]
    plain = _prism([(x, -15.0, z) for x, z in section], (0, 30, 0))
    slot = _prism([(x, x + z - 6.05, z) for x, z in [(-1, -1), (6, -1), (6, 6), (-1, 6)]], (0, 0.1, 0))  # 辺を斜めに横切る厚さ 0.1
    if _brep_geometry.volume(slot) < 0.0:
        slot.Reverse()
    expected = _boolean(BRepAlgoAPI_Cut, _native(plain, _line_edge_at(plain, 3.0, 3.0), 1.5), slot)
    shape = _boolean(BRepAlgoAPI_Cut, plain, slot)
    halves = [
        edge["index"] for edge in query.describe_edges(shape)
        if edge["kind"] == "line" and all(abs(p[0] - 3.0) < 1e-6 and abs(p[2] - 3.0) < 1e-6 for p in (edge["start"], edge["end"]))
    ]
    assert len(halves) == 2

    absorbed = kernel_overflow.absorb(shape, _brep_topology._edge_map(shape), {index: 1.5 for index in halves}).shape

    apart = _brep_geometry.volume(_boolean(BRepAlgoAPI_Cut, absorbed, expected)) + _brep_geometry.volume(
        _boolean(BRepAlgoAPI_Cut, expected, absorbed)
    )
    assert apart == pytest.approx(0.0, abs=1e-4)


def _end_lines_of(shape, index: int) -> list:
    """辺 `index` の両側の支える面の、端の辺。"""
    from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE
    from OCP.TopExp import TopExp
    from OCP.TopTools import TopTools_IndexedDataMapOfShapeListOfShape

    from duocad import kernel_overflow_ends

    edge_faces = TopTools_IndexedDataMapOfShapeListOfShape()
    TopExp.MapShapesAndAncestors_s(shape, TopAbs_EDGE, TopAbs_FACE, edge_faces)
    edge_map = _brep_topology._edge_map(shape)
    supports = _brep_topology.listed(edge_faces.FindFromKey(edge_map.FindKey(index)))
    ends = kernel_overflow_ends.chain_ends(shape, edge_map, [index])
    return [line for face in supports for line in kernel_overflow_ends.end_lines(face, supports, ends, edge_faces)]


def _skewed_bracket(slope: float):
    """L 字の凹の辺(Y 方向)の両端を、平面 y = ±… + slope·(x+z−6) で切った形。slope が大きいほど端の面が辺と平行に近い。"""
    section = [(0, 0), (20, 0), (20, 3), (3, 3), (3, 15), (0, 15)]
    shape = _prism([(x, 10 + slope * (x + z - 6), z) for x, z in section], (0, -40 - 20 * slope, 0))
    return shape, _line_edge_at(shape, 3.0, 3.0)


def test_an_end_face_nearly_along_the_edge_is_left_alone_instead_of_refused():
    """落ちたら: 端の面の倒れを縁の直角方向で測り、肉が辺の先へ長く出る端で、返せていた形を「遠くまで出た」と断る。"""
    from duocad import kernel_overflow

    shape, index = _skewed_bracket(10.0)

    absorbed = kernel_overflow.absorb(shape, _brep_topology._edge_map(shape), {index: 1.0}).shape

    assert BRepCheck_Analyzer(absorbed).IsValid()
    assert _end_lines_of(shape, index) == []
    assert _end_lines_of(*_skewed_bracket(1.0)), "前提: 倒れの小さい端は合わせる"


def test_an_end_is_not_fitted_when_one_support_is_curved():
    """落ちたら: 片方の支えが曲面の端で平面の側の柱だけを合わせ、曲面の支えの形が変わる。"""
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Common

    half = _boolean(
        BRepAlgoAPI_Common, BRepPrimAPI_MakeCylinder(5, 30).Shape(), BRepPrimAPI_MakeBox(gp_Pnt(0, -6, -1), 6, 12, 32).Shape()
    )
    k = math.tan(math.radians(30.0))
    shape = _boolean(BRepAlgoAPI_Common, half, _prism([(-1, -6, 0), (6, -6, 0), (6, -6, 20 + 6 * k), (-1, -6, 20 - k)], (0, 12, 0)))
    index = _edge_between(shape, (0, 5, 0), (0, 5, 20))

    assert _end_lines_of(shape, index) == []


def test_a_split_end_face_is_followed_along_its_whole_boundary():
    """落ちたら: 端の面が割れていると、割れ目の先の端の辺を合わせず、そこに板が残る。"""
    from duocad import kernel_overflow

    shape, index = _wall_with_split_top()

    absorbed = kernel_overflow.absorb(shape, _brep_topology._edge_map(shape), {index: 2.0}).shape

    expected = _corner_cut_off(shape, 5.0, 2.0)
    assert _brep_geometry.volume(absorbed) == pytest.approx(_brep_geometry.volume(expected), abs=1e-4)



def _rounded_end_prism(x0, y0, z0, x1, y1, z1, corner: float):
    """y=y1 側の縦の2辺だけを半径 `corner` で丸めた角柱。"""
    box = _box(x0, y0, z0, x1, y1, z1)
    maker = BRepFilletAPI_MakeFillet(box)
    for x in (x0, x1):
        maker.Add(corner, TopoDS.Edge_s(_brep_topology.edge_of(box, _edge_between(box, (x, y1, z0), (x, y1, z1)))))
    maker.Build()
    return maker.Shape()


@pytest.mark.parametrize("kind", ["notch", "boss"])
def test_two_rounded_corners_of_an_outline_are_not_taken_for_previous_roundings(kind):
    """落ちたら: 角丸が2つある縁(切り欠き・出っ張り)の角を前の丸めと取り違え、支える面を相手の角に入れ替える。"""
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut

    from duocad import kernel_overflow

    plate = _box(0, 0, 0, 40, 40, 5)
    if kind == "notch":
        shape = _boolean(BRepAlgoAPI_Cut, plate, _rounded_end_prism(10, -5, -1, 30, 30, 6, 6.0))
        index = _edge_between(shape, (10, 0, 5), (10, 24, 5))
    else:
        shape = _union(plate, _rounded_end_prism(10, 5, 5, 30, 30, 15, 6.0))
        index = _edge_between(shape, (10, 5, 5), (10, 24, 5))

    absorbed = kernel_overflow.absorb(shape, _brep_topology._edge_map(shape), {index: 1.0}).shape

    assert BRepCheck_Analyzer(absorbed).IsValid()
    assert _brep_geometry.volume(absorbed) == pytest.approx(_brep_geometry.volume(_native(shape, index, 1.0)), abs=1e-3)


def _corner_material(radius: float, length: float, bends=()) -> float:
    """直角の辺を丸めて増減する体積の厳密値。直線の長さの合計 `length` と、肉の重心が軸から `bend ∓ 重心` の弧
    `(半径, 角度, ±1)`(+1 は面の外へ膨らむ角、-1 は窪む角)。"""
    area = (1.0 - math.pi / 4.0) * radius * radius
    centroid = radius * (10.0 - 3.0 * math.pi) / (12.0 - 3.0 * math.pi)  # 角の2面から肉の重心まで
    return area * (length + sum(angle * (bend - sign * centroid) for bend, angle, sign in bends))


@pytest.mark.parametrize("radius", [0.5, 1.0])
def test_a_second_arc_of_an_opening_is_not_taken_for_the_face_a_rounded_corner_cut(radius):
    """落ちたら: 開口の輪郭の R の弧を、直線で隔てた別の弧が切られた前の丸めと読み、「2面が接する」で断る。"""
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakeWire
    from OCP.GC import GC_MakeArcOfCircle

    from duocad import kernel_overflow

    def at(y, z):
        return gp_Pnt(-1.0, y, z)

    def line(start, end):
        return BRepBuilderAPI_MakeEdge(at(*start), at(*end)).Edge()

    def arc(start, middle, end):
        return BRepBuilderAPI_MakeEdge(GC_MakeArcOfCircle(at(*start), at(*middle), at(*end)).Value()).Edge()

    s = math.sqrt(0.5)
    outline = BRepBuilderAPI_MakeWire()  # 板の y=50 の端へ抜ける開口。中心が直線の向きにずれた R4 と R8 の弧
    for edge in (
        line((60, 60), (14, 60)),
        arc((14, 60), (14 - 4 * s, 56 + 4 * s), (10, 56)),
        line((10, 56), (10, 18)),
        arc((10, 18), (18 - 8 * s, 18 - 8 * s), (18, 10)),
        line((18, 10), (60, 10)),
        line((60, 10), (60, 60)),
    ):
        outline.Add(edge)
    tool = BRepPrimAPI_MakePrism(BRepBuilderAPI_MakeFace(outline.Wire()).Face(), gp_Vec(6, 0, 0)).Shape()
    shape = _boolean(BRepAlgoAPI_Cut, _box(0, 0, 0, 4, 50, 70), tool)
    index = _edge_between(shape, (0, 10, 18), (0, 10, 56))

    absorbed = kernel_overflow.absorb(shape, _brep_topology._edge_map(shape), {index: radius}).shape

    straight = 36.0 + 38.0 + 32.0
    removed = _corner_material(radius, straight, [(4.0, math.pi / 2, -1), (8.0, math.pi / 2, -1)])
    assert BRepCheck_Analyzer(absorbed).IsValid()
    assert _brep_geometry.volume(shape) - _brep_geometry.volume(absorbed) == pytest.approx(removed, abs=1e-4)


@pytest.mark.parametrize("radius", [0.5, 2.0])
def test_a_rim_stopping_partway_round_a_rounded_corner_is_not_moved_onto_the_flat_side(radius):
    """落ちたら: 角丸を回る途中で終わる縁の角の面を前の丸めと読み、手前の平面を支える面にして「肉が辺から離れた」で断る。"""
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut

    from duocad import kernel_overflow

    # 角丸(軸は x=16, y=16)の 45° の位置で切り落とす。上の縁の連なりは x=20 の直線と、途中で終わる弧
    beyond = _prism([(16, 16, -1), (30, 30, -1), (-5, 30, -1), (-5, 16, -1)], (0, 0, 7))
    shape = _boolean(BRepAlgoAPI_Cut, _rounded_end_prism(0, 0, 0, 20, 20, 5, 4.0), beyond)
    index = _edge_between(shape, (20, 0, 5), (20, 16, 5))

    absorbed = kernel_overflow.absorb(shape, _brep_topology._edge_map(shape), {index: radius}).shape

    removed = _corner_material(radius, 16.0, [(4.0, math.pi / 4, 1)])
    assert BRepCheck_Analyzer(absorbed).IsValid()
    assert _brep_geometry.volume(shape) - _brep_geometry.volume(absorbed) == pytest.approx(removed, abs=1e-4)


def test_an_occt_exception_while_adding_the_wedge_edge_is_a_refusal(monkeypatch):
    """落ちたら: くさびの辺を足す所の OCCT の例外が、断りの理由ではなく生の例外のまま利用者に出る。"""
    from duocad import kernel_overflow

    class Refusing:
        def __init__(self, shape):
            pass

        def Add(self, radius, edge):
            raise RuntimeError("ChFi3d_Builder:only 2 faces")

    monkeypatch.setattr(kernel_overflow, "BRepFilletAPI_MakeFillet", Refusing)
    shape = _box(0, 0, 0, 20, 20, 5)
    index = _edge_between(shape, (0, 0, 5), (0, 20, 5))

    with pytest.raises(kernel_overflow.Unsupported, match="could not be rounded"):
        kernel_overflow.absorb(shape, _brep_topology._edge_map(shape), {index: 1.0})


def test_a_bulging_side_of_a_boss_is_not_taken_for_a_previous_rounding():
    """落ちたら: 直接つながる R10 と R5 の側面の片方だけを元の面に置き換え、根元が丸め足りないまま断らずに返る。"""
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakeWire
    from OCP.GC import GC_MakeArcOfCircle

    def at(x, y):
        return gp_Pnt(x, y, 5.0)

    def arc(start, middle, end):
        return BRepBuilderAPI_MakeEdge(GC_MakeArcOfCircle(start, middle, end).Value()).Edge()

    s = math.sqrt(0.5)
    outline = BRepBuilderAPI_MakeWire()
    for edge in (
        BRepBuilderAPI_MakeEdge(at(-10, -10), at(0, -10)).Edge(),
        arc(at(0, -10), at(10 * s, -10 * s), at(10, 0)),
        arc(at(10, 0), at(5 + 5 * s, 5 * s), at(5, 5)),
        BRepBuilderAPI_MakeEdge(at(5, 5), at(-10, 5)).Edge(),
        BRepBuilderAPI_MakeEdge(at(-10, 5), at(-10, -10)).Edge(),
    ):
        outline.Add(edge)
    boss = BRepPrimAPI_MakePrism(BRepBuilderAPI_MakeFace(outline.Wire()).Face(), gp_Vec(0, 0, 10)).Shape()
    shape = _union(_box(-30, -30, 0, 30, 30, 5), boss)
    root = _edge_between(shape, (-10, -10, 5), (0, -10, 5))
    far = _edge_between(shape, (-30, -30, 5), (-30, 30, 5))  # 板厚を越える半径で、丸め全体が吸収へ回る

    together = kernel.fillet_edges(shape, {root: 1.0, far: 7.0})

    root_alone = kernel.fillet_edges(shape, {root: 1.0})
    far_alone = kernel.fillet_edges(shape, {far: 7.0})
    expected = root_alone["volume_after"] + far_alone["volume_after"] - _brep_geometry.volume(shape)
    assert together["volume_after"] == pytest.approx(expected, abs=1e-2)


def test_a_substitution_that_leaves_no_edge_between_the_two_supports_is_not_made(monkeypatch):
    """落ちたら: 角の面どうしが互いを元の面と読んだとき、両面の間の辺が無い組ができる。"""
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut

    from duocad import kernel_overflow
    from duocad.kernel_chains import BlendChains

    shape = _boolean(BRepAlgoAPI_Cut, _box(0, 0, 0, 40, 40, 5), _rounded_end_prism(10, -5, -1, 30, 30, 6, 6.0))
    index = _edge_between(shape, (10, 0, 5), (10, 24, 5))
    edge_map = _brep_topology._edge_map(shape)
    edge_faces = _brep_topology._face_edit_edge_faces(shape)
    chains = BlendChains(shape).of([index])

    def swap_the_corners(cut_by, kept, along, siblings, faces):
        if BRepAdaptor_Surface(TopoDS.Face_s(cut_by)).GetType() != GeomAbs_Cylinder:
            return None
        return next(
            face for _, first, second in siblings for face in (first, second)
            if BRepAdaptor_Surface(TopoDS.Face_s(face)).GetType() == GeomAbs_Cylinder and not face.IsSame(cut_by)
        )

    monkeypatch.setattr(kernel_overflow, "original_face", swap_the_corners)
    groups = kernel_overflow._face_pairs(edge_map, edge_faces, {member: 1.0 for member in chains[index]}, chains)

    for first, second, _, members in groups:
        faces = list(_brep_topology.listed(edge_faces.FindFromKey(edge_map.FindKey(members[0]))))
        assert all(any(face.IsSame(other) for other in faces) for face in (first, second))


def _mirrored(shape):
    """`mirror_body` と同じ鏡映(YZ 平面)。平面の面はすべて左手系の平面になる。"""
    return kernel.mirror_shape(shape, (0.0, 0.0, 0.0), (1.0, 0.0, 0.0))


def _faces_of(shape) -> list:
    from OCP.TopAbs import TopAbs_FACE

    faces = _brep_topology.indexed_map(shape, TopAbs_FACE)
    return [faces.FindKey(number) for number in range(1, faces.Extent() + 1)]


def _bracket_with_a_pin_on_the_wall():
    pin = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(5.0, 15.0, 9.0), gp_Dir(1.0, 0.0, 0.0)), 1.0, 5.0).Shape()
    return _union(_l_bracket(), pin)


@pytest.mark.parametrize(
    "make, x, z, radius",
    [
        (_l_bracket, 5.0, 5.0, 22.0),  # OCCT が断る凹の辺
        (lambda: _box(-20, -20, 0, 20, 20, 3), 20.0, 3.0, 5.0),  # OCCT が断る凸の辺
        (_bracket_with_a_pin_on_the_wall, 5.0, 5.0, 6.0),  # OCCT はピンに当たる別の形を返す
    ],
    ids=["concave", "convex", "reaches_a_pin"],
)
def test_a_mirrored_shape_is_rounded_to_the_mirror_image(make, x, z, radius):
    """落ちたら: 鏡映した形の端のある辺の丸めを断るか、吸収を諦めて黙って OCCT の形を返した。"""
    shape = make()
    flipped = _mirrored(shape)

    rounded = kernel.fillet_edges(shape, {_line_edge_at(shape, x, z): radius})
    mirror_rounded = kernel.fillet_edges(flipped, {_line_edge_at(flipped, -x, z): radius})

    assert mirror_rounded["volume_after"] == pytest.approx(rounded["volume_after"], rel=1e-7)
    assert BRepCheck_Analyzer(mirror_rounded["shape"]).IsValid()


def test_the_outward_side_of_a_mirrored_plane_is_the_face_s_own():
    """落ちたら: 左手系の平面で、軸の向きを面の外向きとして使った。"""
    from duocad.kernel_overflow_faces import outward_plane

    for face in _faces_of(_mirrored(_l_bracket())):
        true = _brep_geometry.outward_normal(face, _brep_geometry._tight_a_point_on(face))
        assert outward_plane(face)[0].Dot(true) == pytest.approx(1.0)


def test_a_mirrored_face_and_a_plain_face_in_one_plane_are_one_support():
    """落ちたら: 鏡映したボディと和にした形で、1つの平面に続く面を向き違いの別の面として扱った。"""
    from duocad.kernel_overflow_faces import coplanar

    shape = _boolean(BRepAlgoAPI_Fuse, _box(0, 0, 0, 10, 10, 5), _mirrored(_box(0, 0, 0, 10, 10, 5)))
    tops = [face for face in _faces_of(shape) if abs(_bounds(face)[2] - 5.0) < 1e-3]

    assert len(tops) == 2 and coplanar(*tops)


def test_a_mirrored_cup_still_has_its_inside():
    """落ちたら: 鏡映した形でカップの内側(肉を引く空き)を見つけられない。"""
    from duocad.kernel_overflow_faces import pockets

    def insides(shape):
        found = pockets(shape, _brep_topology._face_edit_edge_faces(shape))
        return sorted(_brep_geometry.volume(pocket.hull) for pocket in found)

    shape = _cup_stand()

    assert insides(shape)
    assert insides(_mirrored(shape)) == pytest.approx(insides(shape))

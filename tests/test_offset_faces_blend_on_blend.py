"""面のオフセットで、動かす面に付いた丸めの上に別の丸めが乗る形(丸めの上の丸め。docs/FACE_EDIT.md「丸めの上の丸め」)。

題材は2つ。
- 板: x -30〜10・Y 0〜40・Z 0〜5 の箱の端面 x=-30 の縦の2辺を R4、端面の輪郭の辺を R0.5(接線でつながる縁の全周)で丸めた形。R0.5 の一部は R4 の面の上に乗る。
- 溝形材: 底板(Z -1.6〜0・Y -2.4〜123)・前板(Y -2.4〜0・Z -1.6〜77.7)・天板(Z 75.3〜77.7・Y 0〜74.4)の断面を X へ押し出し、
  前板と天板の継ぎ目に X 軸方向の R4(外側・内側)、底板と天板の遠い角に縦の R4、端面 x=-73 の輪郭に R0.5。
期待する形は、端面の位置を変えて最初から作り直した同じ形(動かした後の形の独立した答え)。
"""
from __future__ import annotations

import math

import pytest
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common, BRepAlgoAPI_Cut
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakePolygon
from OCP.BRepFilletAPI import BRepFilletAPI_MakeFillet
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCone, BRepPrimAPI_MakePrism
from OCP.BRep import BRep_Tool
from OCP.TopAbs import TopAbs_ShapeEnum
from OCP.TopExp import TopExp
from OCP.TopoDS import TopoDS
from OCP.gp import gp_Pnt, gp_Vec

import duocad.verbs as verbs
from duocad import brep_checks, kernel_face_edit, query
from duocad.document import Document
from duocad.verbs.add_solid import add_solid_body
from document_support import replay_through_json

from duocad import (
    brep_topology as _brep_topology,
)


def _close(a: float, b: float) -> bool:
    return abs(a - b) < 1e-6


def _edges_where(shape, keep):
    """両端の頂点 (x, y, z) が `keep(a, b)` を満たす辺。"""
    edges = _brep_topology.indexed_map(shape, TopAbs_ShapeEnum.TopAbs_EDGE)
    found = []
    for i in range(1, edges.Extent() + 1):
        edge = TopoDS.Edge_s(edges.FindKey(i))
        a, b = (BRep_Tool.Pnt_s(v) for v in (TopExp.FirstVertex_s(edge), TopExp.LastVertex_s(edge)))
        if keep((a.X(), a.Y(), a.Z()), (b.X(), b.Y(), b.Z())):
            found.append(edge)
    return found


def _filleted(shape, edges, radius: float):
    maker = BRepFilletAPI_MakeFillet(shape)
    for edge in edges:
        maker.Add(radius, edge)
    maker.Build()
    assert maker.IsDone()
    return maker.Shape()


def _end_face(shape, x: float) -> int:
    """平面で法線が -X、位置が x の面(端面)の添字。"""
    (index,) = [
        f["index"]
        for f in query.describe_faces(shape)
        if f["kind"] == "plane" and abs(f["normal"][0] + 1.0) < 1e-9 and abs(f["center"][0] - x) < 1e-6
    ]
    return index


def _rimmed(shape, x: float, radius: float):
    """端面 x の輪郭のうち折れている辺を `radius` で丸める(接線でつながる辺へは丸めが続く)。"""
    face = _brep_topology._face_at(_brep_topology._face_map(shape), _end_face(shape, x))
    edge_faces = _brep_topology._face_edit_edge_faces(shape)
    edges = [
        edge
        for edge in _brep_topology._face_edit_edges(face)
        if not kernel_face_edit._tangent(edge, face, kernel_face_edit._other_face(edge_faces, edge, face))
    ]
    return _filleted(shape, edges, radius)


def _plate(x0: float):
    """端面 x0 の縦の2辺を R4、端面の輪郭を R0.5 で丸めた板(x0〜10、Y 0〜40、Z 0〜5)。R0.5 の一部は R4 の面に乗る。"""
    box = BRepPrimAPI_MakeBox(gp_Pnt(x0, 0, 0), gp_Pnt(10.0, 40.0, 5.0)).Shape()
    corners = _edges_where(box, lambda a, b: _close(a[0], x0) and _close(b[0], x0) and abs(a[2] - b[2]) > 1.0)
    assert len(corners) == 2
    return _rimmed(_filleted(box, corners, 4.0), x0, 0.5)


def _channel(x0: float):
    """溝形材(x0〜73)。前板と天板の継ぎ目(外側・内側)に X 軸方向の R4、底板・天板の遠い角に縦の R4、端面 x0 の輪郭に R0.5。"""
    section = [(-2.4, -1.6), (123.0, -1.6), (123.0, 0.0), (0.0, 0.0), (0.0, 75.3), (74.4, 75.3), (74.4, 77.7), (-2.4, 77.7)]
    polygon = BRepBuilderAPI_MakePolygon()
    for y, z in section:
        polygon.Add(gp_Pnt(x0, y, z))
    polygon.Close()
    prism = BRepPrimAPI_MakePrism(BRepBuilderAPI_MakeFace(polygon.Wire()).Face(), gp_Vec(73.0 - x0, 0, 0)).Shape()
    seams = _edges_where(
        prism,
        lambda a, b: abs(a[0] - b[0]) > 100
        and _close(a[1], b[1])
        and _close(a[2], b[2])
        and ((_close(a[1], -2.4) and _close(a[2], 77.7)) or (_close(a[1], 0.0) and _close(a[2], 75.3))),
    )
    rounded = _filleted(prism, seams, 4.0)
    corners = _edges_where(
        rounded,
        lambda a, b: _close(a[0], b[0])
        and _close(a[1], b[1])
        and not _close(a[2], b[2])
        and (_close(a[0], x0) or _close(a[0], 73.0))
        and (_close(a[1], 123.0) or _close(a[1], 74.4)),
    )
    assert len(corners) == 4
    return _rimmed(_filleted(rounded, corners, 4.0), x0, 0.5)


def _section_area(shape, x: float) -> float:
    """x での断面積。x の前後 0.5 の板を切り出した体積(その範囲が柱状なら断面積 × 1)。"""
    slab = BRepPrimAPI_MakeBox(gp_Pnt(x - 0.5, -10, -10), gp_Pnt(x + 0.5, 200, 200)).Shape()
    return query.volume(BRepAlgoAPI_Common(shape, slab).Shape())


def _same_shape(a, b) -> None:
    assert query.volume(a) == pytest.approx(query.volume(b), rel=1e-9)
    assert query.volume(BRepAlgoAPI_Cut(a, b).Shape()) == pytest.approx(0.0, abs=1e-4)
    assert query.volume(BRepAlgoAPI_Cut(b, a).Shape()) == pytest.approx(0.0, abs=1e-4)


# ---------------------------------------------------------------- 丸めの上の丸めを付いてこさせる(D)
@pytest.mark.parametrize("distance", [0.5, -0.5])
def test_a_rim_blend_resting_on_a_corner_blend_follows_the_moved_face(distance):
    """落ちたら、動かす面に接する R4 の面の上に乗った R0.5 を、外す・丸め直すの順(上の小さい丸めから外し、下の大きい丸めから戻す)で
    扱えず断るか、丸め直した形が端面の位置を変えて作り直した形と違う。"""
    shape = _plate(-30.0)
    result = kernel_face_edit.offset_faces(shape, [_end_face(shape, -30.0)], distance)

    moved = result["shape"]
    assert not result["provenance"].get("stretch")
    assert brep_checks.is_valid(moved)
    assert _brep_topology.face_count(moved) == _brep_topology.face_count(shape)
    _same_shape(moved, _plate(-30.0 - distance))
    assert query.volume(moved) - query.volume(shape) == pytest.approx(distance * _section_area(shape, 0.0), abs=1e-9)
    assert sorted(result["provenance"]["deleted"]) == sorted(set(result["provenance"]["deleted"]))


def test_the_blends_of_a_corner_are_split_into_levels_by_what_they_rest_on():
    """落ちたら、段の分け方(上に乗っていない丸めが段0・下の丸めが次の段)が崩れ、外す順・丸め直す順が決まらない。"""
    shape = _plate(-30.0)
    face = _brep_topology._face_at(_brep_topology._face_map(shape), _end_face(shape, -30.0))
    blends, supports = kernel_face_edit._structural_blends(shape, [face])
    levels = kernel_face_edit._blend_levels(shape, blends, supports)

    assert len(levels) == 2
    below = {round(radius, 3) for radius, *_ in levels[1][1]}
    assert below == {4.0}
    assert all(radius < 1.0 for radius, *_ in levels[0][1])
    assert sum(len(group) for group, _ in levels) == len(blends)


# ---------------------------------------------------------------- 外せない形は、端に付いた形だけなら端ごと引き伸ばす
@pytest.mark.parametrize("distance", [0.5, -0.5])
def test_the_end_face_of_a_channel_moves_and_its_blends_are_rebuilt_on_the_new_outline(distance):
    """落ちたら、丸めを外せない形(R0.5 の輪が縦の R4・継ぎ目の R4 の上に乗る溝形材)の端面を動かせず断るか、動かした形が端面の位置を
    変えて作り直した形と違う(R4 が X 方向へ延びない、R0.5 が新しい輪郭にならない、面の数・体積・断面が合わない)。"""
    shape = _channel(-73.0)
    end = _end_face(shape, -73.0)
    result = kernel_face_edit.offset_faces(shape, [end], distance)

    moved = result["shape"]
    assert result["provenance"]["stretch"] is True
    assert brep_checks.is_valid(moved)
    assert _brep_topology.face_count(moved) == _brep_topology.face_count(shape)
    assert query.describe_shape(moved)["faces_by_type"] == query.describe_shape(shape)["faces_by_type"]
    assert query.volume(moved) - query.volume(shape) == pytest.approx(distance * _section_area(shape, 0.0), rel=1e-9)
    _same_shape(moved, _channel(-73.0 - distance))
    new_end = _end_face(moved, -73.0 - distance)
    assert query.describe_faces(moved)[new_end - 1]["area"] == pytest.approx(query.describe_faces(shape)[end - 1]["area"], rel=1e-9)


def test_the_channel_end_face_goes_through_the_verb_and_replays_the_same_way():
    """落ちたら、引き伸ばしに振り分けた操作がログの args に残らず、再生・undo で形が変わる。"""
    doc = Document()
    shape = _channel(-73.0)
    body_id = add_solid_body(doc, shape, "channel")

    operation = verbs.offset_faces(doc, [_end_face(shape, -73.0)], 0.5, body_id=body_id)

    assert operation.args["stretch"] is True
    moved = doc.get_body(body_id).shape
    _same_shape(moved, _channel(-73.5))
    _same_shape(replay_through_json(doc).get_body(body_id).shape, moved)
    doc.log.undo(doc)
    _same_shape(doc.get_body(body_id).shape, shape)


def test_a_face_with_another_feature_beyond_the_cut_is_not_stretched_in_place_of_the_blends():
    """落ちたら、先に別の穴がある形の端面を、穴ごと動いてしまう引き伸ばしに振り分ける(端面とその丸めだけが先にあるときに限る)。"""
    from duocad import kernel_face_stretch

    shape = _channel(-73.0)
    assert kernel_face_stretch.capped(shape, [_end_face(shape, -73.0)]) is not None
    drilled = BRepAlgoAPI_Cut(shape, BRepPrimAPI_MakeBox(gp_Pnt(-70.5, 20, -5), gp_Pnt(-65.5, 30, 5)).Shape()).Shape()
    assert kernel_face_stretch.capped(drilled, [_end_face(drilled, -73.0)]) is None


def test_a_hole_that_only_touches_the_end_blends_is_not_moved_with_the_end():
    """落ちたら、端の丸めの面に鋭い辺で接する穴(端面とは辺を共有しない)まで、端ごと引き伸ばして一緒に動かす。"""
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder
    from OCP.gp import gp_Ax2, gp_Dir

    from duocad import kernel_face_stretch

    shape = _channel(-73.0)
    pinhole = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(-72.8, 30.0, -5.0), gp_Dir(0, 0, 1)), 0.1, 10.0).Shape()
    drilled = BRepAlgoAPI_Cut(shape, pinhole).Shape()
    end = _end_face(drilled, -73.0)
    assert kernel_face_stretch.capped(drilled, [end]) is None
    with pytest.raises(ValueError, match="丸めの上に別の丸めが乗る"):
        kernel_face_edit.offset_faces(drilled, [end], 0.5)


# ---------------------------------------------------------------- 断り文は理由ごとに違う
def test_refusal_reasons_for_a_tangent_neighbour_are_told_apart():
    """落ちたら、丸めと認められない接線の隣の断り文が、理由によらず同じ定型文になる(円錐・可変半径・挟む面が2枚でない)。"""
    cone = BRepPrimAPI_MakeCone(10.0, 5.0, 10.0).Shape()
    (side,) = [TopoDS.Face_s(f) for f in _brep_topology.subshapes(cone, TopAbs_ShapeEnum.TopAbs_FACE) if kernel_face_edit._surface_type(TopoDS.Face_s(f)) == "cone"]
    edge_faces = _brep_topology._face_edit_edge_faces(cone)
    cause, hint = kernel_face_edit._tangent_refusal(side, "cone", edge_faces)
    assert hint == kernel_face_edit._HINT_TANGENT
    assert "円錐" in hint

    plate = _plate(-30.0)
    round_faces = [
        TopoDS.Face_s(f)
        for f in _brep_topology.subshapes(plate, TopAbs_ShapeEnum.TopAbs_FACE)
        if kernel_face_edit._surface_type(TopoDS.Face_s(f)) == "cylinder"
    ]
    cause, hint = kernel_face_edit._tangent_refusal(round_faces[0], "cylinder", _brep_topology._face_edit_edge_faces(plate))
    assert hint == kernel_face_edit._HINT_NOT_TWO_SUPPORTS
    assert "2枚" in hint

    assert len({kernel_face_edit._HINT_TANGENT, kernel_face_edit._HINT_VARIABLE, kernel_face_edit._HINT_NOT_TWO_SUPPORTS, kernel_face_edit._HINT_CORNER}) == 4


def test_a_variable_radius_blend_is_refused_as_variable_not_with_the_generic_hint():
    """落ちたら、可変半径の丸めを断る言い換えが、丸めでない面と同じ文になる。"""
    from OCP.TColgp import TColgp_Array1OfPnt2d
    from OCP.gp import gp_Pnt2d

    box = BRepPrimAPI_MakeBox(40.0, 30.0, 20.0).Shape()
    law = [(0.0, 2.2), (0.01, 2.2), (0.02, 2.2), (0.03, 2.0), (0.04, 2.0), (0.05, 2.0), (0.06, 2.0), (0.08, 2.0), (0.1, 2.0), (0.2, 2.0), (0.3, 2.0), (0.5, 2.0), (0.7, 2.0), (1.0, 2.0)]
    radii = TColgp_Array1OfPnt2d(1, len(law))
    for i, (u, r) in enumerate(law, 1):
        radii.SetValue(i, gp_Pnt2d(u, r))
    (edge,) = _edges_where(box, lambda a, b: _close(a[1], 0.0) and _close(b[1], 0.0) and _close(a[2], 20.0) and _close(b[2], 20.0))
    maker = BRepFilletAPI_MakeFillet(box)
    maker.Add(radii, edge)
    maker.Build()
    shape = maker.Shape()
    (top,) = [f["index"] for f in query.describe_faces(shape) if f["kind"] == "plane" and f["normal"] == [0.0, 0.0, 1.0]]

    with pytest.raises(ValueError, match="可変半径"):
        kernel_face_edit.offset_faces(shape, [top], 1.0)

"""OCCT の面分割の段階制御と、境界交差の検出・共有辺の再分割(`duocad/kernel_meshing.py`)。

落ちたら、フィレット付き保持穴と除外円柱の間の細い領域(docs/TOPOPT_GAP_CAUSALITY.md)で
面が欠ける・非多様体になる不具合が戻っているか、正常な形状の分割が標準と食い違っている。
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
from OCP.BRep import BRep_Builder, BRep_Tool
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
from OCP.BRepBuilderAPI import (BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakePolygon,
                                BRepBuilderAPI_MakeVertex, BRepBuilderAPI_MakeWire)
from OCP.Geom import Geom_BezierCurve
from OCP.TColgp import TColgp_Array1OfPnt
from OCP.BRepMesh import BRepMesh_IncrementalMesh
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCone, BRepPrimAPI_MakeCylinder, BRepPrimAPI_MakeSphere
from OCP.BRepTools import BRepTools
from OCP.TopAbs import TopAbs_ShapeEnum
from OCP.TopExp import TopExp, TopExp_Explorer
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS, TopoDS_Shape
from OCP.TopTools import TopTools_IndexedMapOfShape
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt

from duocad import kernel, kernel_meshing
from duocad.mesh_geometry import TOPOLOGY_DEFECTS, topology, weld_exact

from duocad import (
    brep_topology as _brep_topology,
)

FIXTURES = Path(__file__).resolve().parent / 'fixtures'
CONNECTIVITY = TOPOLOGY_DEFECTS


def load(name):
    shape = TopoDS_Shape()
    BRepTools.Read_s(shape, str(FIXTURES / name), BRep_Builder())
    assert not shape.IsNull()
    return shape


def welded(shape):
    """形状に付いた三角形を座標一致で溶接して (vertices, faces) にする。"""
    face_map = _brep_topology._face_map(shape)
    chunks = []
    for index in range(1, face_map.Extent() + 1):
        positions, indices = kernel._face_triangles(TopoDS.Face_s(face_map.FindKey(index)))
        if indices:
            chunks.append(np.asarray(positions).reshape(-1, 3)[np.asarray(indices).reshape(-1, 3)])
    return weld_exact(np.concatenate(chunks))


def connectivity(shape):
    stats, _ = topology(*welded(shape))
    return {key: stats[key] for key in CONNECTIVITY}


def standard_mesh(shape, deviation, angle=0.35):
    BRepTools.Clean_s(shape)
    assert BRepMesh_IncrementalMesh(shape, deviation, False, angle, True).IsDone()


def per_face_triangles(shape):
    face_map = _brep_topology._face_map(shape)
    return [kernel._face_triangles(TopoDS.Face_s(face_map.FindKey(i))) for i in range(1, face_map.Extent() + 1)]


# ------------------------------------------------------------------ 最小再現
@pytest.mark.parametrize('name, deviation', [
    ('gap_minimal_solid.brep', 0.2),
    ('gap_minimal_solid.brep', 0.05),
    ('gap_local_shift_minus0.01_radius2.6.brep', 0.2),
    ('gap_local_shift0_radius2.599.brep', 0.2),
    ('gap_local_shift0_radius2.599.brep', 0.01),
])
def test_gap_reproductions_are_detected_and_repaired(name, deviation):
    """標準の分割では境界辺・非多様体頂点が出る形状(docs/TOPOPT_GAP_CAUSALITY.md の表)が、
    交差の検出と共有辺の再分割だけで接続6項目ゼロになる。形状は変えない。"""
    shape = load(name)
    standard_mesh(shape, deviation)
    assert any(connectivity(shape).values()), '標準の分割が壊れていない(再現条件が変わった)'
    diagnostics = kernel_meshing.mesh_shape(shape, deviation, 0.35)
    assert diagnostics['termination'] == 'resolved'
    assert diagnostics['unresolved'] == []
    assert diagnostics['rounds'] >= 1 and diagnostics['amplified_edges'] >= 2
    assert diagnostics['rounds_log'][0]['issues'] >= 1
    assert diagnostics['points_final'] > diagnostics['points_initial']
    assert all(v == 0 for v in connectivity(shape).values()), connectivity(shape)


def test_control_shape_needs_no_repair_and_matches_the_standard_mesher():
    """隙間を広げた対照例は交差が無く、段階制御の結果は一括の BRepMesh_IncrementalMesh と三角形まで同じ。"""
    shape = load('gap_local_shift0_radius2.59_control.brep')
    standard_mesh(shape, 0.2)
    reference = per_face_triangles(shape)
    diagnostics = kernel_meshing.mesh_shape(shape, 0.2, 0.35)
    assert diagnostics['rounds'] == 0 and diagnostics['amplified_edges'] == 0
    assert diagnostics['termination'] == 'resolved'
    assert per_face_triangles(shape) == reference


# ------------------------------------------------------------------ CAD 表現
def holed_box():
    box = BRepPrimAPI_MakeBox(40.0, 30.0, 10.0).Shape()
    hole = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(20.0, 15.0, -1.0), gp_Dir(0.0, 0.0, 1.0)), 6.0, 12.0).Shape()
    return BRepAlgoAPI_Cut(box, hole).Shape()


@pytest.mark.parametrize('label, make', [
    ('box', lambda: BRepPrimAPI_MakeBox(20.0, 30.0, 10.0).Shape()),
    ('cylinder_seam_and_two_edge_caps', lambda: BRepPrimAPI_MakeCylinder(5.0, 10.0).Shape()),
    ('sphere_poles', lambda: BRepPrimAPI_MakeSphere(4.0).Shape()),
    ('cone_seam', lambda: BRepPrimAPI_MakeCone(5.0, 2.0, 10.0).Shape()),
    ('face_with_hole', holed_box),
    ('open_single_face', lambda: _brep_topology.face_of(BRepPrimAPI_MakeBox(20.0, 30.0, 10.0).Shape(), 1)),
])
def test_ordinary_shapes_are_unchanged_and_identical_to_the_standard_mesher(label, make):
    """seam・極・穴・2辺 wire・開いた面で誤報せず、三角形が一括メッシャーと一致する。"""
    shape = make()
    for deviation in (0.2, 0.05):
        standard_mesh(shape, deviation)
        reference = per_face_triangles(shape)
        diagnostics = kernel_meshing.mesh_shape(shape, deviation, 0.35)
        assert diagnostics['termination'] == 'resolved' and diagnostics['rounds'] == 0, (label, diagnostics['unresolved'])
        assert per_face_triangles(shape) == reference, label


# ------------------------------------------------------------------ 再分割
def test_amplified_edge_updates_every_pcurve_and_the_committed_polygons_agree():
    """再分割した共有辺は両側の面の pcurve が同じ点数になり、面分割後の折れ線もその点数を持つ。"""
    shape = load('gap_minimal_solid.brep')
    diagnostics = kernel_meshing.mesh_shape(shape, 0.2, 0.35)
    assert diagnostics['amplified_edge_ids']
    edge_map = TopTools_IndexedMapOfShape()
    TopExp.MapShapes_s(shape, TopAbs_ShapeEnum.TopAbs_EDGE, edge_map)
    face_map = _brep_topology._face_map(shape)
    for edge_id in diagnostics['amplified_edge_ids']:
        edge = TopoDS.Edge_s(edge_map.FindKey(edge_id))
        counts = []
        for index in range(1, face_map.Extent() + 1):
            face = TopoDS.Face_s(face_map.FindKey(index))
            explorer = TopExp_Explorer(face, TopAbs_ShapeEnum.TopAbs_EDGE)
            uses_edge = False
            while explorer.More():
                uses_edge = uses_edge or explorer.Current().IsSame(edge)
                explorer.Next()
            if not uses_edge:
                continue
            location = TopLoc_Location()
            triangulation = BRep_Tool.Triangulation_s(face, location)
            polygon = BRep_Tool.PolygonOnTriangulation_s(edge, triangulation, location)
            counts.append(polygon.NbNodes())
        assert len(counts) == 2 and counts[0] == counts[1], counts
        assert counts[0] > 2
    assert diagnostics['count_mismatch'] == []


def bowtie_face():
    polygon = BRepBuilderAPI_MakePolygon()
    for point in ((0, 0, 0), (1, 1, 0), (1, 0, 0), (0, 1, 0)):
        polygon.Add(gp_Pnt(*point))
    polygon.Close()
    return BRepBuilderAPI_MakeFace(polygon.Wire(), True).Face()


def test_a_truly_self_intersecting_boundary_fails_bounded_with_diagnostics():
    """直線の辺は再分割しても点列が変わらないので `no_change` で止まり、面は分割されずに報告される。"""
    shape = bowtie_face()
    diagnostics = kernel_meshing.mesh_shape(shape, 0.2, 0.35)
    assert diagnostics['termination'] == 'no_change'
    assert diagnostics['rounds'] == 1
    assert [entry['face'] for entry in diagnostics['unresolved']] == [1]
    assert diagnostics['unresolved'][0]['issues'][0]['kind'] == 'cross'
    assert per_face_triangles(shape) == [([], [])]
    # 1面だけの形状は「1面も取れない」の既存例外になるので、正常な箱と組にして製品経路を通す
    compound = kernel.make_compound([bowtie_face(), BRepPrimAPI_MakeBox(5.0, 5.0, 5.0).Shape()])
    payload = kernel.tessellate(compound, 0.2)
    assert payload['untriangulated'] == [1]
    assert payload['boundary']['termination'] == 'no_change'
    assert payload['boundary']['unresolved'][0]['face'] == 1
    assert len(payload['faces']) == 7 and all(f['indices'] for f in payload['faces'][1:])


def _set_edge_tolerance(shape, edge_ids, tolerance):
    edge_map = TopTools_IndexedMapOfShape()
    TopExp.MapShapes_s(shape, TopAbs_ShapeEnum.TopAbs_EDGE, edge_map)
    for edge_id in edge_ids:
        BRep_Builder().UpdateEdge(TopoDS.Edge_s(edge_map.FindKey(edge_id)), tolerance)


def test_edges_already_finer_than_their_tolerance_are_not_refined():
    """落ちたら、許容値より細かい辺を再分割し続け、点数が増えるほど隣の B-spline 面の分割が遅くなる
    (umbrella-down.stp の面43: 12巡で8分を超えてもサーバが固まったまま)暴走が戻っている。"""
    shape = load('gap_minimal_solid.brep')
    _set_edge_tolerance(shape, kernel_meshing.mesh_shape(shape, 0.2, 0.35)['amplified_edge_ids'], 0.4)
    diagnostics = kernel_meshing.mesh_shape(shape, 0.2, 0.35)
    assert diagnostics['termination'] == 'tolerance'
    assert diagnostics['rounds'] == 0 and diagnostics['amplified_edges'] == 0
    assert [entry['face'] for entry in diagnostics['unresolved']] == [1]


def test_refinement_stops_at_the_edge_tolerance_but_still_repairs_above_it():
    """許容値が偏差の半分なら1/3まで下げられないが、下限までの再分割で直る。落ちたら下限が修復を妨げている。"""
    shape = load('gap_minimal_solid.brep')
    _set_edge_tolerance(shape, kernel_meshing.mesh_shape(shape, 0.2, 0.35)['amplified_edge_ids'], 0.1)
    diagnostics = kernel_meshing.mesh_shape(shape, 0.2, 0.35)
    assert diagnostics['termination'] == 'resolved' and diagnostics['unresolved'] == []
    assert diagnostics['amplified_edges'] >= 2


def test_edges_of_an_unrepaired_face_go_back_to_their_first_discretization():
    """直せなかった面に接する再分割した辺は元の点列へ戻り、隣の面は再分割しなかったときと同じ三角形になる。
    落ちたら、直せなかった再分割の点列が隣の面の分割へ渡っている。"""
    reference_shape = load('gap_minimal_solid.brep')
    kernel_meshing.mesh_shape(reference_shape, 0.05, 0.35, max_rounds=0)
    shape = load('gap_minimal_solid.brep')
    diagnostics = kernel_meshing.mesh_shape(shape, 0.05, 0.35, max_rounds=1)
    assert diagnostics['termination'] == 'max_rounds'
    assert [entry['face'] for entry in diagnostics['unresolved']] == [1]
    assert diagnostics['amplified_edge_ids'] and diagnostics['restored_edge_ids'] == diagnostics['amplified_edge_ids']
    assert diagnostics['count_mismatch'] == []
    assert per_face_triangles(shape) == per_face_triangles(reference_shape)
    assert all(indices for _positions, indices in per_face_triangles(shape)[1:])


def _bezier(points):
    poles = TColgp_Array1OfPnt(1, len(points))
    for i, point in enumerate(points, 1):
        poles.SetValue(i, gp_Pnt(*point, 0.0))
    return Geom_BezierCurve(poles)


def _wedge_face(start, dip, vertex_tolerance):
    """直線 (-10,0)→V と、start から dip を制御点にして V=(0,0) に入る2次曲線が、V の手前で交わる平面の面。"""
    vertex = BRepBuilderAPI_MakeVertex(gp_Pnt(0.0, 0.0, 0.0)).Vertex()
    line_start = BRepBuilderAPI_MakeVertex(gp_Pnt(-10.0, 0.0, 0.0)).Vertex()
    curve_start = BRepBuilderAPI_MakeVertex(gp_Pnt(*start, 0.0)).Vertex()
    line = BRepBuilderAPI_MakeEdge(line_start, vertex).Edge()
    curve = BRepBuilderAPI_MakeEdge(_bezier([start, dip, (0.0, 0.0)]), curve_start, vertex).Edge()
    closing = BRepBuilderAPI_MakeEdge(curve_start, line_start).Edge()
    wire = BRepBuilderAPI_MakeWire(line, TopoDS.Edge_s(curve.Reversed()), closing).Wire()
    face = BRepBuilderAPI_MakeFace(wire, True).Face()
    BRep_Builder().UpdateVertex(vertex, vertex_tolerance)
    return face


_CROSSING_0_07_FROM_THE_VERTEX = ((-0.2, 0.05), (-0.02, -0.03))
_CROSSING_0_28_FROM_THE_VERTEX = ((-0.8, 0.2), (-0.08, -0.12))


def test_a_crossing_inside_the_shared_vertex_tolerance_is_not_refined_and_keeps_the_face():
    """落ちたら、CAD が1点とみなす頂点の許容値の内側の交差で面を落とすか、消えない交差を再分割し続けている
    (umbrella-down.stp の面43が画面にも STL にも出なかった)。"""
    diagnostics = kernel_meshing.mesh_shape(_wedge_face(*_CROSSING_0_07_FROM_THE_VERTEX, 0.1), 0.01, 0.35)
    assert diagnostics['termination'] == 'resolved' and diagnostics['unresolved'] == []
    assert diagnostics['rounds'] == 0 and diagnostics['amplified_edges'] == 0
    [entry] = diagnostics['near_vertex']
    assert entry['face'] == 1 and entry['tolerance'] == pytest.approx(0.1)
    assert 0.05 < entry['distance'] < 0.1


def test_a_crossing_outside_the_vertex_tolerance_still_fails_the_face():
    """落ちたら、頂点の許容値の外の交差まで通している。"""
    diagnostics = kernel_meshing.mesh_shape(_wedge_face(*_CROSSING_0_07_FROM_THE_VERTEX, 1e-7), 0.01, 0.35)
    assert [entry['face'] for entry in diagnostics['unresolved']] == [1]
    assert diagnostics['near_vertex'] == []


def test_the_vertex_tolerance_is_capped(monkeypatch):
    """落ちたら、許容値が極端に大きい頂点で、上限より遠い交差まで通している。"""
    diagnostics = kernel_meshing.mesh_shape(_wedge_face(*_CROSSING_0_28_FROM_THE_VERTEX, 0.5), 0.01, 0.35)
    assert [entry['face'] for entry in diagnostics['unresolved']] == [1] and diagnostics['near_vertex'] == []
    monkeypatch.setattr(kernel_meshing, 'NEAR_VERTEX_TOLERANCE_CAP', 1.0)
    diagnostics = kernel_meshing.mesh_shape(_wedge_face(*_CROSSING_0_28_FROM_THE_VERTEX, 0.5), 0.01, 0.35)
    assert diagnostics['unresolved'] == [] and len(diagnostics['near_vertex']) == 1


def test_a_passed_face_that_occt_cannot_mesh_is_still_reported_untriangulated():
    """この題材は OCCT 標準でも三角形にならない。通した面が三角形にならなければ、未分割の面として報告される
    (STL はそれで断る)。落ちたら、欠けた面が黙って通っている。"""
    compound = kernel.make_compound([_wedge_face(*_CROSSING_0_07_FROM_THE_VERTEX, 0.1),
                                     BRepPrimAPI_MakeBox(5.0, 5.0, 5.0).Shape()])
    payload = kernel.tessellate(compound, 0.01)
    assert payload['untriangulated'] == [1]
    assert payload['collapsed'] == [], '幅のある面を潰れた面と見誤ると、STL が欠けた面のまま書く'
    assert payload['boundary']['unresolved'] == [] and [e['face'] for e in payload['boundary']['near_vertex']] == [1]


def test_round_limit_is_respected():
    shape = load('gap_minimal_solid.brep')
    diagnostics = kernel_meshing.mesh_shape(shape, 0.2, 0.35, max_rounds=0)
    assert diagnostics['termination'] == 'max_rounds' and diagnostics['rounds'] == 0
    assert [entry['face'] for entry in diagnostics['unresolved']] == [1]
    assert per_face_triangles(shape)[0] == ([], [])


# ------------------------------------------------------------------ 製品経路
def test_tessellate_payload_carries_boundary_diagnostics_and_repaired_faces():
    shape = load('gap_minimal_solid.brep')
    payload = kernel.tessellate(shape, 0.2)
    assert payload['untriangulated'] == []
    assert payload['boundary']['termination'] == 'resolved'
    assert payload['boundary']['amplified_edges'] >= 2
    stats, _ = topology(*weld_exact(np.concatenate([
        np.asarray(f['positions']).reshape(-1, 3)[np.asarray(f['indices']).reshape(-1, 3)] for f in payload['faces']])))
    assert all(stats[key] == 0 for key in CONNECTIVITY)


def test_face_groups_report_both_passes():
    shape = holed_box()
    total = _brep_topology.face_count(shape)
    fine = {1, 2}
    payload = kernel.tessellate_faces(shape, {(0.5, 0.7): sorted(set(range(1, total + 1)) - fine), (0.05, 0.35): sorted(fine)})
    assert set(payload['faces']) == set(range(1, total + 1)) and total > 2
    assert len(payload['boundary']['passes']) == 2
    assert payload['boundary']['termination'] == 'resolved'
    assert payload['untriangulated'] == []


def _disc_face_with_a_line_ending_inside():
    """円板の面で、円の中で終わる線が内側の辺(INTERNAL の wire)として残っているもの。
    平面を線と円の辺で `BRepAlgoAPI_Splitter` に割って作る(スケッチの領域は行き止まりの線を面から外すので、ここでは経由しない)。"""
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Splitter
    from OCP.TopTools import TopTools_ListOfShape
    from OCP.gp import gp_Circ, gp_Pln

    from duocad import brep_geometry, brep_topology
    plane = BRepBuilderAPI_MakeFace(gp_Pln(gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1)), -50.0, 50.0, -50.0, 50.0).Face()
    line = BRepBuilderAPI_MakeEdge(gp_Pnt(0.0, 0.0, 0.0), gp_Pnt(10.0, 0.0, 0.0)).Edge()
    circle = BRepBuilderAPI_MakeEdge(gp_Circ(gp_Ax2(gp_Pnt(10.0, 0.0, 0.0), gp_Dir(0, 0, 1)), 4.0)).Edge()
    arguments, tools = TopTools_ListOfShape(), TopTools_ListOfShape()
    arguments.Append(plane)
    tools.Append(line)
    tools.Append(circle)
    splitter = BRepAlgoAPI_Splitter()
    splitter.SetArguments(arguments)
    splitter.SetTools(tools)
    splitter.Build()
    assert splitter.IsDone()
    faces = brep_topology.subshapes(splitter.Shape(), TopAbs_ShapeEnum.TopAbs_FACE)
    discs = [TopoDS.Face_s(face) for face in faces if brep_geometry._face_props(face)[0] < 1000.0]
    assert len(discs) == 1
    return discs[0]


def test_a_face_with_a_line_ending_inside_a_circle_meshes_like_the_standard_mesher():
    """円の中で終わる線を内側の辺に持つ面は、内側の辺が外周の頂点に 2.4e-16 ずれて着く(healer は揃えない)。
    CAD 頂点の共有で正当な接続と判定し、標準メッシャーと同じ三角形になる(以前は 12 巡回って面が消えた)。"""
    face = _disc_face_with_a_line_ending_inside()
    wires = brep_topology_wires(face)
    assert any(wires), '材料が内側の辺(INTERNAL の wire)を持たない'
    standard_mesh(face, 0.2)
    reference = per_face_triangles(face)
    diagnostics = kernel_meshing.mesh_shape(face, 0.2, 0.35)
    assert diagnostics['termination'] == 'resolved' and diagnostics['rounds'] == 0
    assert diagnostics['endpoint']['mismatches'] >= 1
    assert per_face_triangles(face) == reference


def test_sketch_regions_with_a_line_ending_inside_a_circle_all_get_triangles():
    """落ちたら、円の中で終わる線のあるスケッチの領域が、三角形のない領域として一覧に残る。"""
    from duocad import region
    from duocad.server import Session
    session = Session(0.2)
    sketch_id = session.sketch_create('XY')['sketch_id']
    session.add_line(sketch_id, [0.0, 0.0], [10.0, 0.0])
    session.add_circle(sketch_id, [10.0, 0.0], 4.0)
    found = region.regions_with_geometry(session.document, sketch_id, 0.2)
    assert len(found) == 1 and found[0]['indices']


def brep_topology_wires(face):
    """面の wire ごとの「辺がすべて INTERNAL か」。"""
    from OCP.TopAbs import TopAbs_Orientation
    from duocad import brep_topology
    return [
        all(edge.Orientation() == TopAbs_Orientation.TopAbs_INTERNAL
            for edge in brep_topology.subshapes(wire, TopAbs_ShapeEnum.TopAbs_EDGE))
        for wire in brep_topology.subshapes(face, TopAbs_ShapeEnum.TopAbs_WIRE)
    ]


def _lines(*segments):
    return [{'kind': 'line', 'params': {'x0': a[0], 'y0': a[1], 'x1': b[0], 'y1': b[1]}} for a, b in segments]


_RECTANGLE_20_10 = {'kind': 'rectangle', 'params': {'x': 0.0, 'y': 0.0, 'width': 20.0, 'height': 10.0, 'angle': 0.0}}

#: 長方形(または円)の内側に置いた孤立線のスケッチ。以前は偽の touch / cross で領域が三角形にならなかった。
_ISOLATED_LINES = {
    'L': [_RECTANGLE_20_10, *_lines(((2, 5), (10, 5)), ((10, 5), (10, 2)))],
    'Y': [_RECTANGLE_20_10, *_lines(((10, 5), (5, 5)), ((10, 5), (15, 5)), ((10, 5), (10, 2)))],
    'X': [_RECTANGLE_20_10, *_lines(((5, 3), (15, 7)), ((5, 7), (15, 3)))],
    'circle_cross': [{'kind': 'circle', 'params': {'cx': 10.0, 'cy': 10.0, 'diameter': 16.0}},
                     *_lines(((5, 10), (15, 10)), ((10, 5), (10, 15)))],
    'two_sides_of_a_triangle': [_RECTANGLE_20_10, *_lines(((3, 3), (8, 3)), ((8, 3), (5, 7)))],
    'integer_slant_to_the_top_edge': [_RECTANGLE_20_10, *_lines(((3, 4), (13, 10)))],
    'shallow_slant': [{'kind': 'rectangle', 'params': {'x': 0.0, 'y': 0.0, 'width': 20.0, 'height': 7.3, 'angle': 0.0}},
                      *_lines(((1.1785053404777324, 4.978862320621157), (9.86522085500276, 7.3)))],
}


@pytest.mark.parametrize('name', _ISOLATED_LINES)
def test_a_sketch_region_with_isolated_lines_meshes_like_the_standard_mesher(name):
    """孤立線を含む領域は標準メッシャーが正常に分割する。落ちたら段階制御が偽の touch / cross で面を落とし、
    スケッチの領域が一覧から消える(`kernel_sketch.sketch_regions` の面を `kernel.tessellate` に渡す)。"""
    from duocad import kernel_sketch
    found = kernel_sketch.sketch_regions({'kind': 'base', 'name': 'XY'}, _ISOLATED_LINES[name])
    assert found
    for item in found:
        face = item['face']
        standard_mesh(face, 0.2)
        reference = per_face_triangles(face)
        assert reference, 'この題材は標準メッシャーでも分割できていない(題材の誤り)'
        diagnostics = kernel_meshing.mesh_shape(face, 0.2, 0.35)
        assert diagnostics['termination'] == 'resolved' and diagnostics['unresolved'] == [], diagnostics['unresolved']
        assert per_face_triangles(face) == reference
        assert kernel.tessellate(face, 0.2)['faces'][0]['indices']

"""はみ出しの吸収(`kernel_overflow`)の、丸める辺の端: 平面の支える面の縁のうち、端で出会う平面(端の面)との境の直線。

端の辺は崖ではない: 丸めはそこを越えて続き、端の面で切れる。丸める辺が端の面に直角でないと、柱の端と縁に乗って転がる球が
そこを取り違える(docs/FILLET_OVERFLOW.md「辺の端の面が斜めのとき」)。引き受けるのは、支える面が2面とも平面で、端の頂点の
まわりの支える面以外の面が1つの平面に載るときだけ(ほかの端はそのまま)。
"""
from __future__ import annotations

import math
from typing import List, NamedTuple, Optional

from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Curve
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakePolygon
from OCP.BRepClass import BRepClass_FaceClassifier
from OCP.BRepPrimAPI import BRepPrimAPI_MakeHalfSpace, BRepPrimAPI_MakePrism
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_IN, TopAbs_VERTEX
from OCP.TopExp import TopExp
from OCP.TopoDS import TopoDS, TopoDS_Shape
from OCP.TopTools import TopTools_IndexedDataMapOfShapeListOfShape
from OCP.gp import gp_Dir, gp_Pln, gp_Pnt, gp_Vec

from .kernel_overflow_faces import coplanar, coplanar_region, joined, outward_plane

from . import (
    brep_geometry as _brep_geometry,
    brep_operations as _brep_operations,
    brep_topology as _brep_topology,
)

#: 端の面が、丸める辺に直角な面からこの角度より倒れている端は引き受けない(辺の端より先へ出る長さが肉の幅の何倍にもなる)。
_STEEPEST = math.tan(math.radians(75.0))
#: これより小さい傾き(tan・cos)は直角とする。
_SQUARE = 1.0e-9


class ChainEnd(NamedTuple):
    """選んだ辺の連なりの端。`edge` はそこで終わる辺、`faces` は頂点のまわりの面。"""

    vertex: TopoDS_Shape
    edge: TopoDS_Shape
    faces: list


class EndLine(NamedTuple):
    """支える面の縁のうち、端の面に載る直線(割れていれば続きの辺も)。

    `start` は丸める辺の端の頂点、`along` はそこから縁に沿う単位ベクトル、`length` は直線の長さ、`outward` は面の中で
    縁を越える向き、`normal` は支える面の外向き法線。`lean` は端の面が `normal` へ進むごとに `outward` へ倒れる量、
    `slant` は端の面が丸める辺に直角な面から倒れる角の tan、`edges` は直線をなす辺、`acute` は丸める辺と鋭角
    (面が端へ向けて後退する)か。
    """

    start: gp_Pnt
    along: gp_Vec
    length: float
    outward: gp_Vec
    normal: gp_Vec
    lean: float
    slant: float
    edges: list
    acute: bool

    def passes(self, point: gp_Pnt, limit: float) -> bool:
        """面の上の点が、この縁を `limit` 以内で越えた所か。"""
        offset = gp_Vec(self.start, point)
        return 0.0 < offset.Dot(self.outward) <= limit and offset.Dot(self.along) <= self.length


class EndLimit(NamedTuple):
    """丸める辺の端の区切り: 端の頂点と、そこを通る2つの平面の外向き(辺の無い側)の単位法線。
    `beyond` は端の面(引き受けない端は辺に直角な面)、`square` は辺に直角な面。"""

    point: gp_Pnt
    beyond: gp_Vec
    square: gp_Vec


def chain_ends(shape: TopoDS_Shape, edge_map, indices) -> List[ChainEnd]:
    """`indices`(丸める辺すべて)の端: 選んだ辺が1本だけ集まる頂点。閉じた連なりには端が無い。"""
    vertex_map = _brep_topology.indexed_map(shape, TopAbs_VERTEX)
    gathered: dict = {}
    for index in indices:
        edge = TopoDS.Edge_s(edge_map.FindKey(index))
        for vertex in (TopExp.FirstVertex_s(edge), TopExp.LastVertex_s(edge)):
            gathered.setdefault(vertex_map.FindIndex(vertex), []).append((vertex, edge))
    vertex_faces = TopTools_IndexedDataMapOfShapeListOfShape()
    TopExp.MapShapesAndAncestors_s(shape, TopAbs_VERTEX, TopAbs_FACE, vertex_faces)
    ends = []
    for found in gathered.values():
        if len(found) != 1:
            continue
        vertex, edge = found[0]
        faces: list = []
        for face in _brep_topology.listed(vertex_faces.FindFromKey(vertex)):
            if not any(face.IsSame(known) for known in faces):
                faces.append(face)
        ends.append(ChainEnd(vertex, edge, faces))
    return ends


def end_lines(face: TopoDS_Shape, supports, ends: List[ChainEnd], edge_faces) -> List[EndLine]:
    """支える面 `face` の、各端の `EndLine`。支える面のどちらかが曲面なら無し(片側の柱だけ合わせない)。"""
    if any(outward_plane(support) is None for support in supports):
        return []
    region = coplanar_region(face, edge_faces)
    found = []
    for end in ends:
        end_face = _end_face(end, supports, edge_faces)
        if end_face is None:
            continue
        line = _end_line(end, region, end_face, edge_faces)
        if line is not None:
            found.append(line)
    return found


def end_limits(supports, ends: List[ChainEnd], edge_faces) -> List[EndLimit]:
    """各端の `EndLimit`。"""
    found = []
    for end in ends:
        into = _into_edge(end)
        square = into.Reversed()
        beyond = square
        end_face = _end_face(end, supports, edge_faces)
        if end_face is not None:
            normal = outward_plane(end_face)[0]
            if _slant(into.Dot(normal)) <= _STEEPEST:
                beyond = normal.Reversed() if into.Dot(normal) > 0.0 else normal
        found.append(EndLimit(BRep_Tool.Pnt_s(TopoDS.Vertex_s(end.vertex)), beyond, square))
    return found


def overreach(lines: list, depth: float) -> float:
    """辺から `depth` までの肉が、端の面の倒れで辺の端より先へ出る長さの上限(`lines` は面ごとの `EndLine` の列)。"""
    return depth * max((line.slant for found in lines for line in found), default=0.0)


def fit_to_ends(
    column: TopoDS_Shape, lines: List[EndLine], limits: List[EndLimit], height: float, concave: bool
) -> TopoDS_Shape:
    """支える面の柱 `column`(厚み `height`)の端の側面を、端の面に合わせた立体。

    端の面と柱の側面の間の三角柱を、端の面が外へ倒れていれば足し、内へ倒れていれば引く。三角柱は、もう一方の端を越えない:
    足す分はその端の面まで(越えると、引いた分を埋め戻すか端の外へ足す)。引く分は、その端の面と頂点を通る辺に直角な面の
    両方を越えた所に掛けない(越えると、切り欠きの先にある同じ直線の別の辺の柱を削る。片方の面だけで切ると、もう一方の端が
    外へ倒れる側か、2つの端の面が交わる先に削り残しが出る)。
    """
    wedges = []
    for line in lines:
        depth = line.normal if concave else line.normal.Reversed()
        lean = line.lean if concave else -line.lean
        if abs(lean) < _SQUARE:
            continue
        # 丸める辺の側へ `height` 伸ばす: 辺は端の辺に直角と限らず、肉はくさび(反対の面の延長)の中にしか無いので害は無い。
        base = line.start.Translated(line.along.Multiplied(-height))
        low = base.Translated(depth.Multiplied(height))
        polygon = BRepBuilderAPI_MakePolygon(base, low, low.Translated(line.outward.Multiplied(height * lean)), True)
        triangle = BRepBuilderAPI_MakeFace(polygon.Wire(), True).Face()
        wedge = BRepPrimAPI_MakePrism(triangle, line.along.Multiplied(height + line.length)).Shape()
        if _brep_geometry._overflow_volume(wedge) < 0.0:
            wedge.Reverse()
        adds = lean > 0.0
        for limit in limits:
            if gp_Vec(limit.point, line.start).Dot(limit.square) >= -_SQUARE:  # もう一方の端の手前にない
                continue
            kept = _combined("cut", wedge, _half_space(limit.point, limit.beyond))
            if not adds:
                kept = _combined("fuse", kept, _combined("cut", wedge, _half_space(limit.point, limit.square)))
            wedge = kept
        wedges.append((adds, wedge))
    # 引き終えてから足す: 混ざると、後の端で引く分が、切り欠きの向かいの端で足した分を削る。
    for adds, wedge in sorted(wedges, key=lambda item: item[0]):
        column = _combined("fuse" if adds else "cut", column, wedge)
    return column


def _combined(operation: str, first: TopoDS_Shape, second: TopoDS_Shape) -> TopoDS_Shape:
    builder = _brep_operations.build_boolean(operation, first, second)
    if not builder.IsDone():
        raise ValueError("could not fit a supporting face to the face at the end of the edge")
    return builder.Shape()


def _half_space(point: gp_Pnt, normal: gp_Vec) -> TopoDS_Shape:
    """`point` を通り法線 `normal` の平面の、`normal` の側すべて。"""
    face = BRepBuilderAPI_MakeFace(gp_Pln(point, gp_Dir(normal))).Face()
    return BRepPrimAPI_MakeHalfSpace(face, point.Translated(normal)).Solid()


def _slant(cosine: float) -> float:
    """単位ベクトルの内積が `cosine` の2方向がなす鋭角の tan。"""
    cosine = min(1.0, abs(cosine))
    return math.inf if cosine == 0.0 else math.sqrt(1.0 - cosine * cosine) / cosine


def _end_face(end: ChainEnd, supports, edge_faces) -> Optional[TopoDS_Shape]:
    """端の頂点のまわりで、支える面(同じ平面の続きを含む)以外の面が1つの平面に載っていれば、その1枚。"""
    others = [face for face in end.faces if not any(joined(face, support, edge_faces) for support in supports)]
    if not others or outward_plane(others[0]) is None:
        return None
    if not all(coplanar(others[0], face) for face in others[1:]):
        return None
    return others[0]


def _end_line(end: ChainEnd, region: list, end_face: TopoDS_Shape, edge_faces) -> Optional[EndLine]:
    """面の集まり `region` の縁のうち、端の頂点から端の面に載ったまま辿れる直線。無ければ None。

    丸める辺が面の内側ではなく縁の外へ向かう(面が回り込む)端も None。
    """
    candidates = []
    for member in region:
        edges = _brep_topology.indexed_map(member, TopAbs_EDGE)
        for number in range(1, edges.Extent() + 1):
            edge = TopoDS.Edge_s(edges.FindKey(number))
            if BRep_Tool.Degenerated_s(edge) or not edge_faces.Contains(edge):
                continue
            neighbours = [other for other in _brep_topology.listed(edge_faces.FindFromKey(edge)) if not other.IsSame(member)]
            if neighbours and coplanar(neighbours[0], end_face):
                candidates.append(edge)
    reached = [end.vertex]
    run: list = []
    grown = True
    while grown:
        grown = False
        for edge in candidates:
            if any(edge.IsSame(known) for known in run):
                continue
            vertices = (TopExp.FirstVertex_s(edge), TopExp.LastVertex_s(edge))
            if any(vertex.IsSame(known) for vertex in vertices for known in reached):
                run.append(edge)
                reached.extend(vertices)
                grown = True
    if not run:
        return None
    start = BRep_Tool.Pnt_s(TopoDS.Vertex_s(end.vertex))
    first = run[0]
    corners = [BRep_Tool.Pnt_s(vertex) for vertex in (TopExp.FirstVertex_s(first), TopExp.LastVertex_s(first))]
    along = gp_Vec(start, max(corners, key=start.Distance))
    if along.Magnitude() < 1.0e-9:
        return None
    along.Normalize()
    length = max(gp_Vec(start, BRep_Tool.Pnt_s(TopoDS.Vertex_s(vertex))).Dot(along) for vertex in reached)
    normal = outward_plane(region[0])[0]
    outward = along.Crossed(normal).Normalized()
    inside = _side_inside(region, first, outward)
    if inside is None:
        return None
    if inside > 0:
        outward.Reverse()
    into = _into_edge(end)
    if into.Dot(outward) >= 0.0:
        return None
    end_normal = outward_plane(end_face)[0]
    # 倒れは丸める辺に対して測る: 縁(`along`)が辺と平行に近いと、縁の直角方向の `lean` が小さくても肉は辺の先へ長く出る。
    slant = _slant(into.Dot(end_normal))
    if slant > _STEEPEST:
        return None
    # 端の面の中で縁に直角な向き。支える面の法線の側へ取る。
    trace = along.Crossed(end_normal)
    if trace.Dot(normal) < 0.0:
        trace.Reverse()
    lean = trace.Dot(outward) / trace.Dot(normal)
    return EndLine(start, along, length, outward, normal, lean, slant, run, into.Dot(along) > _SQUARE)


def _side_inside(region: list, edge, across: gp_Vec) -> Optional[int]:
    """縁の辺の中点から `across` の向き(+1)と逆(-1)のうち、面の内側がある側。両側か、どちらでもなければ None。"""
    curve = BRepAdaptor_Curve(edge)
    middle = curve.Value(0.5 * (curve.FirstParameter() + curve.LastParameter()))
    step = 1.0e-3 * min(1.0, _brep_geometry._overflow_edge_length(edge))
    sides = [
        sign for sign in (1, -1)
        if any(_covers(member, middle.Translated(across.Multiplied(sign * step))) for member in region)
    ]
    return sides[0] if len(sides) == 1 else None


def _covers(face: TopoDS_Shape, point: gp_Pnt) -> bool:
    return BRepClass_FaceClassifier(TopoDS.Face_s(face), point, 1.0e-7).State() == TopAbs_IN


def _into_edge(end: ChainEnd) -> gp_Vec:
    """端の頂点から、丸める辺の中へ向かう単位ベクトル。"""
    edge = TopoDS.Edge_s(end.edge)
    curve = BRepAdaptor_Curve(edge)
    at = BRep_Tool.Parameter_s(TopoDS.Vertex_s(end.vertex), edge)
    point, tangent = gp_Pnt(), gp_Vec()
    curve.D1(at, point, tangent)
    if abs(at - curve.LastParameter()) < abs(at - curve.FirstParameter()):
        tangent.Reverse()
    return tangent.Normalized()

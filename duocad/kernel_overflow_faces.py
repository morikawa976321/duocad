"""はみ出しの吸収(`kernel_overflow`)が見る、本体の面どうしの関係: 同じ平面の続き、立ち上がる隣の面、別の形の中の空き(カップの
内側)、前の丸めが切った元の面、丸めの届く距離より狭い支える面。どれも本体を読むだけで、肉は作らない。"""
from __future__ import annotations

import math
from typing import List, NamedTuple, Optional

from OCP.BRep import BRep_Builder, BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Curve2d, BRepAdaptor_Surface
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy, BRepBuilderAPI_MakeFace
from OCP.BRepClass import BRepClass_FaceClassifier
from OCP.BRepLProp import BRepLProp_SLProps
from OCP.BRepPrimAPI import BRepPrimAPI_MakePrism
from OCP.BRepTools import BRepTools
from OCP.Bnd import Bnd_Box
from OCP.ChFi3d import ChFi3d
from OCP.ChFiDS import ChFiDS_TypeOfConcavity
from OCP.GeomAbs import GeomAbs_CurveType, GeomAbs_SurfaceType
from OCP.GeomAPI import GeomAPI_ProjectPointOnSurf
from OCP.ShapeAnalysis import ShapeAnalysis_FreeBounds
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_IN, TopAbs_REVERSED, TopAbs_VERTEX, TopAbs_WIRE
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS, TopoDS_Shape
from OCP.TopLoc import TopLoc_Location
from OCP.TopTools import TopTools_HSequenceOfShape
from OCP.gp import gp_Dir, gp_Pln, gp_Pnt, gp_Pnt2d, gp_Quaternion, gp_Trsf, gp_Vec, gp_Vec2d

from . import (
    brep_geometry as _brep_geometry,
    brep_topology as _brep_topology,
)

#: 同じ平面と見なす距離[mm]。
COPLANAR_TOLERANCE = 1.0e-7

#: 延長できる曲面(はみ出しの吸収が支える面として引き受ける種類)。
EXTENDABLE = frozenset({
    GeomAbs_SurfaceType.GeomAbs_Plane,
    GeomAbs_SurfaceType.GeomAbs_Cylinder,
    GeomAbs_SurfaceType.GeomAbs_Cone,
    GeomAbs_SurfaceType.GeomAbs_Sphere,
    GeomAbs_SurfaceType.GeomAbs_Torus,
    GeomAbs_SurfaceType.GeomAbs_SurfaceOfExtrusion,
})


def coplanar(one: TopoDS_Shape, other: TopoDS_Shape) -> bool:
    """同じ面か、同じ平面に載り外向きが揃った面か(つながっているかは見ない)。"""
    if one.IsSame(other):
        return True
    first, second = outward_plane(one), outward_plane(other)
    if first is None or second is None:
        return False
    (normal_a, offset_a), (normal_b, offset_b) = first, second
    return normal_a.IsParallel(normal_b, 1.0e-9) and normal_a.Dot(normal_b) > 0 and abs(offset_a - offset_b) <= COPLANAR_TOLERANCE


def outward_plane(face: TopoDS_Shape):
    """平面の面の外向き単位法線と、原点からの符号つき距離。平面でなければ None。"""
    surface = BRepAdaptor_Surface(TopoDS.Face_s(face))
    if surface.GetType() != GeomAbs_SurfaceType.GeomAbs_Plane:
        return None
    plane = surface.Plane()
    normal = gp_Vec(plane.Axis().Direction())
    # 外部の罠: 鏡映した形(`mirror_body`)の平面は左手系になり、`Axis()` は曲面の法線(du×dv)と逆を向く。
    if not plane.Direct():
        normal.Reverse()
    if face.Orientation() == TopAbs_REVERSED:
        normal.Reverse()
    return normal, gp_Vec(plane.Location().XYZ()).Dot(normal)


def coplanar_region(face: TopoDS_Shape, edge_faces) -> list:
    """`face` と、辺を共有して同じ平面に載る面をたどって集めた面(平面でなければ `face` だけ)。
    割れた平面の継ぎ目を崖として肉を切らないため(箱の上面を x=2 で割り、x=0 の辺を半径 3 で丸めると、継ぎ目の先の肉が
    捨てられて削り残した。Codex レビューの反例)。"""
    if outward_plane(face) is None:
        return [face]
    region, queue = [face], [face]
    while queue:
        current = queue.pop()
        edges = _brep_topology.indexed_map(current, TopAbs_EDGE)
        for number in range(1, edges.Extent() + 1):
            edge = edges.FindKey(number)
            if not edge_faces.Contains(edge):
                continue
            for other in _brep_topology.listed(edge_faces.FindFromKey(edge)):
                if any(other.IsSame(known) for known in region) or not coplanar(face, other):
                    continue
                region.append(other)
                queue.append(other)
    return region


def joined(one: TopoDS_Shape, other: TopoDS_Shape, edge_faces) -> bool:
    """同じ面か、同じ平面に載り、同じ平面の面だけをたどってつながっている面か(1つの支える面として扱える)。
    同じ平面でも離れた面(同じ高さに立つ別々の壁の側面)はつながっていない: まとめると、柱は最初の面からつながる範囲しか
    覆わず、もう一方の辺の肉が残った(Codex レビューの反例)。"""
    if one.IsSame(other):
        return True
    return coplanar(one, other) and any(other.IsSame(member) for member in coplanar_region(one, edge_faces))


def rises_beside(edge, face: TopoDS_Shape, neighbour) -> bool:
    """辺の中点から `neighbour` の中へ少し進んだ点が、`face` の外側(外向き法線の側)にあるか。"""
    curve = BRepAdaptor_Curve(edge)
    middle = 0.5 * (curve.FirstParameter() + curve.LastParameter())
    on_edge = curve.Value(middle)
    pcurve = BRepAdaptor_Curve2d(edge, neighbour)
    uv, tangent = gp_Pnt2d(), gp_Vec2d()
    pcurve.D1(middle, uv, tangent)
    if tangent.Magnitude() < 1.0e-12:
        return False
    across = gp_Vec2d(-tangent.Y(), tangent.X()).Normalized()
    surface = BRepAdaptor_Surface(neighbour)
    span = max(surface.LastUParameter() - surface.FirstUParameter(), surface.LastVParameter() - surface.FirstVParameter())
    step = 1.0e-2 * min(span, 1.0e3)
    normal = _brep_geometry.outward_normal(face, on_edge)
    if normal is None:
        return False
    for sign in (1.0, -1.0):
        probe = gp_Pnt2d(uv.X() + sign * step * across.X(), uv.Y() + sign * step * across.Y())
        if BRepClass_FaceClassifier(neighbour, probe, 1.0e-9).State() == TopAbs_IN:
            return gp_Vec(on_edge, surface.Value(probe.X(), probe.Y())).Dot(normal) > 0.0
    return False


def rising(edge, face: TopoDS_Shape, neighbour) -> Optional[bool]:
    """`neighbour` が辺で `face` から立ち上がるか(凹、または接線で続いて外側へ上がる)。凸なら False、決まらなければ None。"""
    kind = ChFi3d.DefineConnectType_s(edge, TopoDS.Face_s(face), TopoDS.Face_s(neighbour), 1.0e-6, False)
    if kind == ChFiDS_TypeOfConcavity.ChFiDS_Concave:
        return True
    if kind == ChFiDS_TypeOfConcavity.ChFiDS_Convex:
        return False
    return rises_beside(edge, face, TopoDS.Face_s(neighbour))


def without_footprints(face: TopoDS_Shape, edge_faces) -> TopoDS_Shape:
    """面の内側の輪のうち、別の形が立っている足元(隣の面と凹で接する輪)を外した面。本当の穴の輪は残す。
    残す輪だけを、同じ曲面・同じ位置の空の面へ入れ直す(辺の pcurve をそのまま使える)。"""
    wires = _brep_topology.indexed_map(face, TopAbs_WIRE)
    if wires.Extent() <= 1:
        return face
    outer = BRepTools.OuterWire_s(TopoDS.Face_s(face))
    filled = TopoDS.Face_s(face.EmptyCopied())
    builder = BRep_Builder()
    for number in range(1, wires.Extent() + 1):
        wire = wires.FindKey(number)
        if wire.IsSame(outer) or not _is_footprint(wire, face, edge_faces):
            builder.Add(filled, wire)
    return filled


def _is_footprint(wire: TopoDS_Shape, face: TopoDS_Shape, edge_faces) -> bool:
    """内側の輪の上に別の形が立っているか(穴でなく足元か)。輪の最初の辺で見る。

    鋭い辺は凹凸で決める(凹なら足元、凸なら穴)。接線で続く辺(根元を先に丸めた柱の足元、入口を丸めた穴)は凹凸が
    出ないので、辺から向こうの面の中へ少し進んだ点が `face` の外側(空気の側)にあるかで決める。
    凹凸だけで決めると、根元を丸めた柱の足元を穴と見なして柱の脇に幅 0.05 の溝を残した。向こうの面全体の重心で決めると、
    板から立ち上がって板の裏へ回り込むトーラスの足元を穴と見なした(どちらも Codex レビューの反例)。
    """
    edges = _brep_topology.indexed_map(wire, TopAbs_EDGE)
    for number in range(1, edges.Extent() + 1):
        edge = TopoDS.Edge_s(edges.FindKey(number))
        if BRep_Tool.Degenerated_s(edge) or not edge_faces.Contains(edge):
            continue
        neighbours = [other for other in _brep_topology.listed(edge_faces.FindFromKey(edge)) if not other.IsSame(face)]
        if not neighbours:
            return False
        return rising(edge, face, neighbours[0])
    return False


# --------------------------------------------------------------------------------------
# 丸めの届く距離より狭い支える面(docs/FILLET_OVERFLOW.md「届く距離より狭い支える面」)
# --------------------------------------------------------------------------------------
#: 辺1本あたり、支える面の幅を測る点の数(辺を等分した区間の中点)。
_WIDTH_SAMPLES = 48
#: 幅が届く距離にこれだけ足りなくても通し、細い所が辺に沿ってこれ以下しかない辺も通す[mm](0.01mm 以内は指示どおりとみなす)。
_WIDTH_SLACK = 0.01
#: 帯の先を接線で続くとみなす折れの上限[rad]。縁に乗って転がる球の丸めは元の面と 0.26° で交わる(`kernel_overflow._ROLL_SWELLS`)
#: ので 0 にしない。浅い折れ(1.5° など)の先は、端が丸まり残るのを承知でわざと通す(2026-12-05 本人決定)。
_TANGENT_BEYOND = math.radians(0.5)


class ShortSupport(NamedTuple):
    """支える面が、丸めの届く距離の手前で、次の面が接線で続く縁に終わる所(辺の中でいちばん狭い点)。"""

    width: float  # 辺から縁まで[mm]
    reach: float  # 丸めが辺から届く距離[mm]
    fitting: float  # この幅に収まる半径の上限[mm]
    point: gp_Pnt  # 辺の上の点


def short_support(edge, face: TopoDS_Shape, other: TopoDS_Shape, rounded: list, edge_faces, radius: float) -> Optional[ShortSupport]:
    """辺 `edge` の脇の面 `face` を辺に直角にたどり、半径 `radius` の丸めが触れる点より手前で、次の面が接線で続く縁
    (折れが `_TANGENT_BEYOND` 以下)に終わる所を探す。`other` は反対側の支える面、`rounded` は一緒に丸める辺
    (縁に数えない)。折れのある縁で終わる面(鋭い縁を越える本当のはみ出しなど)と、無い場合は None。
    """
    boundary = []
    members = coplanar_region(face, edge_faces)
    for member in members:
        edges = _brep_topology.indexed_map(without_footprints(member, edge_faces), TopAbs_EDGE)
        for number in range(1, edges.Extent() + 1):
            candidate = TopoDS.Edge_s(edges.FindKey(number))
            if BRep_Tool.Degenerated_s(candidate) or not edge_faces.Contains(candidate):
                continue
            if any(candidate.IsSame(known) for known in rounded):
                continue
            beyond = [
                found for found in _brep_topology.listed(edge_faces.FindFromKey(candidate))
                if not any(found.IsSame(known) for known in members)
            ]
            if beyond:  # 同じ平面の続きや周期面の継ぎ目は縁ではない
                box = Bnd_Box()
                BRepBndLib.Add_s(candidate, box)
                boundary.append((BRepAdaptor_Curve(candidate), box, member, beyond[0]))
    if not boundary:
        return None

    curve = BRepAdaptor_Curve(edge)
    first, last = curve.FirstParameter(), curve.LastParameter()
    narrow: List[ShortSupport] = []
    for sample in range(_WIDTH_SAMPLES):
        point, derivative = gp_Pnt(), gp_Vec()
        curve.D1(first + (last - first) * (sample + 0.5) / _WIDTH_SAMPLES, point, derivative)
        normals = _brep_geometry.outward_normal(face, point), _brep_geometry.outward_normal(other, point)
        if None in normals or derivative.Magnitude() < 1.0e-12:
            continue
        tangent = derivative.Normalized()
        inward = _into(face, edge, normals[0], tangent)
        if inward is None:
            continue
        half = math.tan(min(normals[0].Angle(normals[1]), math.pi - 0.05) / 2.0)
        reach = radius * half
        around = Bnd_Box()
        around.Add(point)
        around.Enlarge(reach)
        ahead = []
        for line, box, member, beyond in boundary:
            if around.IsOut(box):
                continue
            for crossing in _crossings(line, point, tangent):
                step = gp_Vec(point, crossing)
                if 1.0e-6 < step.Magnitude() <= reach and step.Dot(inward) > 0.0:
                    ahead.append((step.Magnitude(), crossing, member, beyond))
        if not ahead:
            continue
        width = min(item[0] for item in ahead)
        if width >= reach - _WIDTH_SLACK:
            continue
        if all(_continues(member, beyond, at) for distance, at, member, beyond in ahead if distance <= width + 1.0e-6):
            narrow.append(ShortSupport(width, reach, width / half, point))
    if len(narrow) * _brep_geometry._overflow_edge_length(edge) / _WIDTH_SAMPLES <= _WIDTH_SLACK:
        return None
    least = min(found.width for found in narrow)
    narrowest = [found for found in narrow if found.width <= least + 1.0e-6]
    return narrowest[len(narrowest) // 2]


def _into(face: TopoDS_Shape, edge, normal: gp_Vec, tangent: gp_Vec) -> Optional[gp_Vec]:
    """辺の上の点から、辺に直角に `face` の中へ向かう単位ベクトル。"""
    explorer = TopExp_Explorer(face, TopAbs_EDGE)
    while explorer.More():
        found = explorer.Current()
        if found.IsSame(edge):
            # 外部の罠: 面を辿って得た辺の向きは面の向きを合成済みで、外向き法線 × その向きの接線が面の内側になる。
            along = tangent.Reversed() if found.Orientation() == TopAbs_REVERSED else tangent
            inward = normal.Crossed(along)
            return inward.Normalized() if inward.Magnitude() > 1.0e-12 else None
        explorer.Next()
    return None


def _crossings(curve, point: gp_Pnt, tangent: gp_Vec):
    """曲線が、`point` を通り `tangent` に直角な平面を横切る点。"""
    first, last = curve.FirstParameter(), curve.LastParameter()

    def side(parameter: float) -> float:
        return gp_Vec(point, curve.Value(parameter)).Dot(tangent)

    steps = 1 if curve.GetType() == GeomAbs_CurveType.GeomAbs_Line else 32
    previous, before = first, side(first)
    for step in range(1, steps + 1):
        current = first + (last - first) * step / steps
        after = side(current)
        if before * after <= 0.0 and before != after:
            low, high, at_low = previous, current, before
            if steps == 1:
                yield curve.Value(low + (high - low) * at_low / (at_low - after))
            else:
                for _ in range(40):
                    middle = 0.5 * (low + high)
                    value = side(middle)
                    if at_low * value <= 0.0:
                        high = middle
                    else:
                        low, at_low = middle, value
                yield curve.Value(0.5 * (low + high))
        previous, before = current, after


def _continues(face: TopoDS_Shape, beyond: TopoDS_Shape, at: gp_Pnt) -> bool:
    """`at` で、`face` の先の面 `beyond` が接線で続くか。"""
    normals = _brep_geometry.outward_normal(face, at), _brep_geometry.outward_normal(beyond, at)
    return None not in normals and normals[0].Angle(normals[1]) <= _TANGENT_BEYOND


# --------------------------------------------------------------------------------------
# 別の形の中の空き(docs/FILLET_OVERFLOW.md「中空の相手と、丸め同士の重なり」)
# --------------------------------------------------------------------------------------
class Pocket(NamedTuple):
    """カップの内側: 底の外周の内側を、縁(底から立ち上がる壁の上端)の高さまで押し出した立体。"""

    hull: TopoDS_Shape
    box: Bnd_Box


def pockets(shape: TopoDS_Shape, edge_faces) -> List[Pocket]:
    """平面の底(同じ平面でつながる面の集まり)で、外周の辺がすべて立ち上がる壁につながるもの(カップ・止まり穴の底)ごとの内側。

    外周に凸の辺がある底(板の上面・箱の面・端が抜けた溝の底)は空きの底ではない。外周は底の集まりの外側の輪で、面どうしの
    継ぎ目と底の穴の縁は含まない。内側は外周の輪から1つ作る(割れた面ごとに作ると、底の辺を丸めるときに辺を含まない切れ端の
    内側で必要な肉を削った。穴の縁が割れた面の外側の輪に入ると、下がる穴の壁で空きを見落とした。どちらも sol レビューの反例)。
    縁の高さは、外周に接する壁の、底の法線の向きの最も高い所。
    """
    found: List[Pocket] = []
    seen: list = []
    faces = _brep_topology.indexed_map(shape, TopAbs_FACE)
    for number in range(1, faces.Extent() + 1):
        face = faces.FindKey(number)
        plane = outward_plane(face)
        if plane is None or any(face.IsSame(known) for known in seen):
            continue
        region = coplanar_region(face, edge_faces)
        seen.extend(region)
        outline = _outline(region, edge_faces)
        walls = []
        for edge, member, others in outline:
            if not others or not rising(edge, member, others[0]):
                walls = []
                break
            walls.append(others[0])
        if not walls:
            continue
        normal, offset = plane
        top = _highest(walls, normal) - offset
        if top <= COPLANAR_TOLERANCE:
            continue
        base = _outer_only(face) if len(region) == 1 else _loop_face([edge for edge, _, _ in outline], normal, offset)
        if base is None:
            continue
        hull = BRepPrimAPI_MakePrism(base, normal.Multiplied(top)).Shape()
        if _brep_geometry._overflow_volume(hull) < 0:
            hull.Reverse()
        box = Bnd_Box()
        BRepBndLib.Add_s(hull, box)
        found.append(Pocket(hull, box))
    return found


def _outline(region: list, edge_faces) -> list:
    """底の面の集まりの外側の輪の辺ごとの (辺, その辺を持つ底の面, 底の外の隣の面)。

    1面なら外側の輪。複数なら、集まりの外の面と接する辺(継ぎ目でない辺)を頂点でつないだ輪のうち、外接箱が最も大きいもの。
    """
    boundary = []
    for face in region:
        loops = [BRepTools.OuterWire_s(TopoDS.Face_s(face))] if len(region) == 1 else [face]
        for loop in loops:
            edges = _brep_topology.indexed_map(loop, TopAbs_EDGE)
            for number in range(1, edges.Extent() + 1):
                edge = TopoDS.Edge_s(edges.FindKey(number))
                if BRep_Tool.Degenerated_s(edge) or not edge_faces.Contains(edge):
                    continue
                others = [other for other in _brep_topology.listed(edge_faces.FindFromKey(edge)) if not other.IsSame(face)]
                if any(other.IsSame(member) for other in others for member in region):
                    continue
                boundary.append((edge, face, others))
    if len(region) == 1 or not boundary:
        return boundary
    loops: List[list] = []
    for item in boundary:
        touching = [loop for loop in loops if any(_share_vertex(item[0], known[0]) for known in loop)]
        merged = [item] + [known for loop in touching for known in loop]
        loops = [loop for loop in loops if not any(loop is other for other in touching)] + [merged]
    return max(loops, key=_extent)


def _share_vertex(one, other) -> bool:
    vertices = _brep_topology.indexed_map(other, TopAbs_VERTEX)
    mine = _brep_topology.indexed_map(one, TopAbs_VERTEX)
    return any(vertices.Contains(mine.FindKey(number)) for number in range(1, mine.Extent() + 1))


def _extent(loop: list) -> float:
    box = Bnd_Box()
    for edge, _, _ in loop:
        BRepBndLib.Add_s(edge, box)
    return box.SquareExtent()


def _loop_face(edges: list, normal: gp_Vec, offset: float) -> Optional[TopoDS_Shape]:
    """辺の輪を、底の平面の上の穴の無い面にする。輪が1本にならなければ None。"""
    # 外部の罠: 本体の辺のまま面を作ると、本体の辺に新しい平面の上の pcurve が増える(`_outer_only` と同じ)。写してから作る。
    copied = BRepBuilderAPI_Copy(_brep_topology.compound(edges), True, False).Shape()
    chained, wires = TopTools_HSequenceOfShape(), TopTools_HSequenceOfShape()
    edges_of = _brep_topology.indexed_map(copied, TopAbs_EDGE)
    for number in range(1, edges_of.Extent() + 1):
        chained.Append(edges_of.FindKey(number))
    ShapeAnalysis_FreeBounds.ConnectEdgesToWires_s(chained, 1.0e-7, True, wires)
    if wires.Length() != 1:
        return None
    plane = gp_Pln(gp_Pnt(*(normal.Multiplied(offset).XYZ().Coord())), gp_Dir(normal))
    made = BRepBuilderAPI_MakeFace(plane, TopoDS.Wire_s(wires.Value(1)), True)
    return made.Face() if made.IsDone() else None


def _highest(walls: list, normal: gp_Vec) -> float:
    """壁のうち `normal` の向きに最も高い所の、`normal` への射影。"""
    # 外接箱の隅は壁の上にないので、箱から測ると傾いた底では縁より高く出て、縁より上の肉まで引いた(同じ形を 45° 回しただけで
    # 体積が 1.9 mm³ 変わった。sol レビューの反例)。法線を Z に向けた座標で箱を取る。
    rotation = gp_Trsf()
    rotation.SetRotation(gp_Quaternion(normal, gp_Vec(0.0, 0.0, 1.0)))
    rim = Bnd_Box()
    for wall in walls:
        BRepBndLib.AddOptimal_s(wall.Moved(TopLoc_Location(rotation)), rim, False, False)
    return rim.CornerMax().Z()


def _outer_only(face: TopoDS_Shape) -> TopoDS_Shape:
    """面の写しから、内側の輪を外した面。"""
    # 外部の罠: 本体の面そのものから押し出すと、本体の辺に本体のどの面でもない曲面の上の pcurve が増える
    # (`kernel_overflow._column` と同じ。docs/FILLET_OVERFLOW.md「同じ入力で結果が揺れた原因と対策」)。写してから作る。
    copied = BRepBuilderAPI_Copy(face, True, False).Shape()
    filled = TopoDS.Face_s(copied.EmptyCopied())
    BRep_Builder().Add(filled, BRepTools.OuterWire_s(TopoDS.Face_s(copied)))
    return filled


# --------------------------------------------------------------------------------------
# 前の丸めが切った元の面(同節)
# --------------------------------------------------------------------------------------
def original_face(cut_by: TopoDS_Shape, kept: TopoDS_Shape, along, siblings: list, edge_faces) -> Optional[TopoDS_Shape]:
    """辺 `along` の両側 (`kept`, `cut_by`) のうち `cut_by` が前の丸めの面なら、それが切った元の面。違えば None。

    `siblings` は同じ連なりのほかの辺の両側の組。`kept` と同じ面を片側に持つ組のもう一方の面 Y(延長できる面)のうち、凹の辺で
    つながり、`cut_by` から接線の辺をたどって着き、`cut_by` が Y の延長の空気側にあり、窪んでいる(`_hollow`)ものが1つなら、
    それを返す。複数なら平面だけに絞る(前の丸めがトーラス・円柱なら、それも延長できる面として候補に残りうる)。
    凸の辺は置き換えない: 角丸を回る縁が角の先の面を選ばずに終わると、手前の平面だけが候補になり、肉が角から外れた
    (開口の縁が板の縦の角丸を回って終わる形)。
    """
    # 丸めの面は平面にならない。平面どうしの浅い折れ目(板の上面が 3° 折れる所に立つ柱の根元)を前の丸めと取り違えると、
    # 支える面を入れ替えて丸め全体が失敗した(sol レビューの反例)。
    if outward_plane(cut_by) is not None:
        return None
    candidates = []
    for edge, first, second in siblings:
        for same, other in ((first, second), (second, first)):
            if not joined(same, kept, edge_faces) or joined(other, cut_by, edge_faces):
                continue
            if BRepAdaptor_Surface(TopoDS.Face_s(other)).GetType() not in EXTENDABLE:
                continue
            if any(joined(other, known, edge_faces) for known in candidates):
                continue
            kind = ChFi3d.DefineConnectType_s(TopoDS.Edge_s(edge), TopoDS.Face_s(other), TopoDS.Face_s(same), 1.0e-6, False)
            if kind != ChFiDS_TypeOfConcavity.ChFiDS_Concave:
                continue
            if not _hollow(cut_by, along) or not _smoothly_reaches(cut_by, other, same, edge_faces):
                continue
            if _signed_distance(other, _middle(along)) > COPLANAR_TOLERANCE:
                candidates.append(other)
    if len(candidates) > 1:
        candidates = [face for face in candidates if outward_plane(face) is not None]
    return candidates[0] if len(candidates) == 1 else None


def _hollow(face: TopoDS_Shape, along) -> bool:
    """辺 `along` の中点で、`face` が窪んで曲がる向きを持つか(凹の辺を丸めた面は窪む)。

    出っ張りの膨らんだ側面を前の丸めと読むと、片側だけが入れ替わって、丸め足りない形を断らずに返した
    (直接つながる R10 と R5 の側面で、約 3 mm³ 欠けた。sol レビューの反例)。
    """
    curve = BRepAdaptor_Curve(TopoDS.Edge_s(along))
    middle = 0.5 * (curve.FirstParameter() + curve.LastParameter())
    uv = BRepAdaptor_Curve2d(TopoDS.Edge_s(along), TopoDS.Face_s(face)).Value(middle)
    props = BRepLProp_SLProps(BRepAdaptor_Surface(TopoDS.Face_s(face)), uv.X(), uv.Y(), 2, 1.0e-7)
    if not props.IsCurvatureDefined():
        return True
    # OCCT の主曲率の符号は面の du×dv の向きに付く。面の向きを掛けると、外向き法線の側へ曲がる(窪み)のが正。
    sign = -1.0 if face.Orientation() == TopAbs_REVERSED else 1.0
    return max(sign * props.MaxCurvature(), sign * props.MinCurvature()) > 1.0e-9


def _smoothly_reaches(start: TopoDS_Shape, target: TopoDS_Shape, wall: TopoDS_Shape, edge_faces) -> bool:
    """`start` から、接線か浅い折れ目(`NEAR_TANGENT` 未満)の辺だけを渡って `target` に着くか(`wall` は渡らない)。

    丸めが重なった所では、前の丸めの面が小さな面に割れ、元の面に直接つながらない(歯ブラシ立ての実物で、2本目の丸めの面の
    切れ端が4枚続いてから1本目の丸めを経て板に着いた)。
    """
    seen, queue = [start], [start]
    while queue:
        face = queue.pop()
        if joined(face, target, edge_faces):
            return True
        edges = _brep_topology.indexed_map(face, TopAbs_EDGE)
        for number in range(1, edges.Extent() + 1):
            edge = TopoDS.Edge_s(edges.FindKey(number))
            if BRep_Tool.Degenerated_s(edge) or not edge_faces.Contains(edge):
                continue
            for other in _brep_topology.listed(edge_faces.FindFromKey(edge)):
                if any(other.IsSame(known) for known in seen) or joined(other, wall, edge_faces):
                    continue
                middle = _middle(edge)
                normals = _brep_geometry.outward_normal(face, middle), _brep_geometry.outward_normal(other, middle)
                if None not in normals and normals[0].Angle(normals[1]) < NEAR_TANGENT:
                    seen.append(other)
                    queue.append(other)
    return False


#: 前の丸めの面が元の面とつながる辺の、外向き法線のなす角の上限[rad]。縁に乗って転がる球で作った丸めは、元の面と接線でなく
#: 折れ目で交わる(膨らませ方 1e-5 倍で 0.26°、やり直しの 1e-3 倍で 2.6°。`kernel_overflow._ROLL_SWELLS`)。5° はその上に置いた値。
NEAR_TANGENT = math.radians(5.0)


def _middle(edge) -> gp_Pnt:
    curve = BRepAdaptor_Curve(TopoDS.Edge_s(edge))
    return curve.Value(0.5 * (curve.FirstParameter() + curve.LastParameter()))


def _signed_distance(face: TopoDS_Shape, point: gp_Pnt) -> float:
    """面の曲面(延長したもの)への符号つきの距離。外向き法線の側が正。"""
    surface = BRep_Tool.Surface_s(TopoDS.Face_s(face))
    projection = GeomAPI_ProjectPointOnSurf(point, surface)
    if projection.NbPoints() == 0:
        return 0.0
    normal = _brep_geometry.outward_normal(face, point)
    if normal is None:
        return 0.0
    return gp_Vec(projection.NearestPoint(), point).Dot(normal)

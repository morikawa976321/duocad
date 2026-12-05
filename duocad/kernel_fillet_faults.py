"""フィレットが断られたとき、どの連なりがどこで落ちたかと、その近くの狭い所を断りの文面に足す。

通る・断るの判定には使わない(`kernel._blend_edges` が断りを決めた後で、文面を足すだけ)。決めたことと実測は docs/FILLET_OVERFLOW.md。
"""
from __future__ import annotations

from contextlib import contextmanager
import time
from typing import Callable, Dict, List, NamedTuple, Optional, Sequence, Tuple

from OCP.Bnd import Bnd_Box
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Curve
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeVertex
from OCP.BRepExtrema import BRepExtrema_DistShapeShape
from OCP.BRepFilletAPI import BRepFilletAPI_MakeFillet
from OCP.GCPnts import GCPnts_AbscissaPoint
from OCP.gp import gp_Pnt
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_VERTEX
from OCP.TopExp import TopExp
from OCP.TopoDS import TopoDS, TopoDS_Shape
from OCP.TopTools import TopTools_IndexedDataMapOfShapeListOfShape

from . import (
    brep_checks as _brep_checks,
    brep_topology as _brep_topology,
    kernel_chains,
)

#: フィレットの掛け始めからこの秒数を過ぎたら、次の連なりを調べ始めない[秒]。画面・MCP の期限
#: (`kernel_worker.INTERACTIVE_TIMEOUT_S` = 40 秒)が切れると断りの理由ごと失うので、組み直し1回ぶんの余裕を残す。
START_BY_S = 25.0

#: 切り分けそのものに使う時間の目安[秒]。過ぎたら次の連なりを調べ始めない(穴 144 個の板の全部の縁で 9 秒かかった。
#: 2026-12-05 実測。プレビューのたびに待たせない)。
SPEND_S = 5.0

#: 文面に並べる数の上限(落ちる連なり・通る連なりの名前・1つの連なりの近くの狭い所)。
FAILED_SHOWN = 5
PASSED_SHOWN = 6
SPOTS_SHOWN = 2

#: 長さが「同じ」とみなす差[mm]。
_TOUCHING = 1.0e-7

#: 届く幅よりこれだけ小さい所だけを狭いとする[mm]。0.5001 の丸めに幅 0.5 の段を挙げない(2026-12-05 の実物で確認)。
_NARROWER_BY = 0.01

#: 面の中へ丸めが届く幅の上限を半径の何倍にするか(鋭い角の辺では `tan(φ/2)` が際限なく大きくなる)。
_REACH_CAP = 3.0

Point = Tuple[float, float, float]


class Spot(NamedTuple):
    """面の縁の辺どうし(頂点を共有しない2本)が、丸めの届く幅より近づく所。"""

    width: float
    point: Point
    #: その2本をつなぐ、幅と同じくらいの長さの辺の添字。無ければ None。
    edge: Optional[int]


class Fault(NamedTuple):
    """単独で掛けて通らなかった連なり。"""

    what: str
    #: OCCT が言った失敗点。言わなければ空。
    points: List[Point]


@contextmanager
def annotating(shape: TopoDS_Shape, edge_map, radii: Dict[int, float], clock: Callable[[], float] = time.monotonic):
    """この中で投げられた `ValueError` の文面の末尾に `describe` を足して投げ直す(型と起きた場所はそのまま)。"""
    started = clock()
    try:
        yield
    except ValueError as error:
        try:
            note = describe(shape, edge_map, radii, started, clock)
        except MemoryError:
            raise
        except Exception:  # noqa: BLE001  切り分けの失敗で、元の断りを置き換えない
            note = ""
        if note:
            error.args = (f"{error}{note}",)
        raise


def describe(
    shape: TopoDS_Shape, edge_map, radii: Dict[int, float], started: float, clock: Callable[[], float] = time.monotonic
) -> str:
    """`radii` の連なりを1つずつ掛け直した結果の文。時間が残っていなければ、その旨だけ。"""
    begun = clock()
    whole = BRepFilletAPI_MakeFillet(shape)
    for index, radius in radii.items():
        whole.Add(radius, _brep_topology._edge_at(edge_map, index))
    chains = [
        [edge_map.FindIndex(whole.Edge(contour, number)) for number in range(1, whole.NbEdges(contour) + 1)]
        for contour in range(1, whole.NbContours() + 1)
    ]
    passed: List[str] = []
    failed: List[str] = []
    unshown = unchecked = 0
    for members in chains:
        chosen = {index: radius for index, radius in radii.items() if index in members}
        if not chosen:
            continue
        now = clock()
        if now - started >= START_BY_S or now - begun >= SPEND_S:
            unchecked += 1
            continue
        fault = _try_alone(shape, edge_map, chosen)
        if fault is None:
            passed.append(_name(members))
        elif len(failed) >= FAILED_SHOWN:
            unshown += 1
        else:
            spots = narrow_spots(shape, edge_map, members, fault.points, max(chosen.values()))
            near = "、".join(_spot_text(spot) for spot in spots[:SPOTS_SHOWN])
            failed.append(f"{_name(members)}: {fault.what}" + (f"。近くに{near}" if near else ""))

    parts = list(failed)
    if unshown:
        parts.append(f"ほかに落ちる連なりが {unshown} 個")
    if passed:
        names = "・".join(passed[:PASSED_SHOWN]) + (f"ほか {len(passed) - PASSED_SHOWN} 個" if len(passed) > PASSED_SHOWN else "")
        parts.append(f"{names}: 単独では通る" if failed else f"どれも単独では通る({names})")
    if unchecked:
        parts.append(f"{unchecked} 個の連なりは時間が足りず調べていない")
    return "。連なりごとに掛け直すと: " + " / ".join(parts) if parts else ""


def _try_alone(shape: TopoDS_Shape, edge_map, radii: Dict[int, float]) -> Optional[Fault]:
    """1つの連なりだけを掛ける。通れば None。

    `Build()` がプロセスごと落ちうる入力の事前検査は、本番(`kernel._fillet_at`)と同じものを通す。
    """
    maker = BRepFilletAPI_MakeFillet(shape)
    for index, radius in radii.items():
        maker.Add(radius, _brep_topology._edge_at(edge_map, index))
    clash = kernel_chains.fillet_consumes_face(shape, edge_map, radii)
    if clash is not None:
        return Fault(f"辺 {clash[0]} の丸めが辺 {clash[1]} まで届いて面を食い尽くすので、OCCT には掛けていない", [])
    fold = kernel_chains.fillet_folds_off_face(shape, edge_map, maker, radii)
    if fold is not None:
        return Fault(f"辺 {fold[0]} の曲がりで半径 {fold[1]:g} の丸めが平らな面をはみ出すので、OCCT には掛けていない", [])
    try:
        maker.Build()
    except Exception:  # noqa: BLE001  OCCTは例外でも失敗しうる
        return Fault("OCCT が例外で落ちる", [])
    if maker.IsDone():
        return None if _brep_checks._analyzer_valid(maker.Shape()) else Fault("作れるが形が不正", [])
    points: List[Point] = []
    for number in range(1, maker.NbFaultyVertices() + 1):
        point = BRep_Tool.Pnt_s(maker.FaultyVertex(number))
        points.append((point.X(), point.Y(), point.Z()))
    status = ""
    if maker.NbFaultyContours():
        status = f"({maker.StripeStatus(maker.FaultyContour(1)).name.replace('ChFiDS_', '')})"
    where = " と ".join(_at(point) for point in points[:SPOTS_SHOWN])
    return Fault(f"{where} で落ちる{status}" if where else f"落ちる{status}", points)


def narrow_spots(shape: TopoDS_Shape, edge_map, members: Sequence[int], points: Sequence[Point], radius: float) -> List[Spot]:
    """失敗点 `points`(空なら連なり `members` の辺)の近くで、面の幅が丸めの届く幅より狭い所を、狭い順に返す。

    形の全体は見ない: 丸めに関係の無い角の短い辺や穴の周りの狭い面まで拾う(2026-12-05 の実物で確認)。
    """
    edge_faces = TopTools_IndexedDataMapOfShapeListOfShape()
    TopExp.MapShapesAndAncestors_s(shape, TopAbs_EDGE, TopAbs_FACE, edge_faces)
    face_map = _brep_topology._face_map(shape)

    # 面の中へ丸めが届く幅。連なりの辺が乗る面はその辺の角度から、ほかの面は半径とみなす。
    reaches: Dict[int, float] = {}
    for index in members:
        edge = edge_map.FindKey(index)
        if not edge_faces.Contains(edge):
            continue
        faces = list(_brep_topology.listed(edge_faces.FindFromKey(edge)))
        reach = min(kernel_chains.fillet_reach(radius, faces), _REACH_CAP * radius)
        for face in faces:
            number = face_map.FindIndex(face)
            reaches[number] = max(reaches.get(number, 0.0), reach)
    widest = max([radius, *reaches.values()])

    if points:
        places = [BRepBuilderAPI_MakeVertex(gp_Pnt(*point)).Vertex() for point in points]
    else:
        places = [edge_map.FindKey(index) for index in members]
    boxes = [_box(place, widest) for place in places]
    places = list(zip(places, boxes))

    def close_to_a_place(point: gp_Pnt, reach: float) -> bool:
        vertex = None
        for place, box in places:
            if box.IsOut(point):
                continue
            if vertex is None:
                vertex = BRepBuilderAPI_MakeVertex(point).Vertex()
            measure = BRepExtrema_DistShapeShape(vertex, place)
            if measure.IsDone() and measure.Value() <= reach:
                return True
        return False

    found: List[Spot] = []
    for number in range(1, face_map.Extent() + 1):
        face = face_map.FindKey(number)
        face_box = _box(face)
        if all(face_box.IsOut(box) for box in boxes):
            continue
        reach = reaches.get(number, radius)
        sides = []
        around = _brep_topology.indexed_map(face, TopAbs_EDGE)
        for position in range(1, around.Extent() + 1):
            edge = TopoDS.Edge_s(around.FindKey(position))
            if not BRep_Tool.Degenerated_s(edge):
                sides.append((edge, _box(edge), _corners(edge)))
        near = {k for k, side in enumerate(sides) if any(not side[1].IsOut(box) for box in boxes)}
        for k in sorted(near):
            mine, my_box, my_corners = sides[k]
            for other, (edge, box, corners) in enumerate(sides):
                if other == k or (other < k and other in near):
                    continue
                if any(a.IsSame(b) for a in my_corners for b in corners) or my_box.Distance(box) >= reach:
                    continue
                measure = BRepExtrema_DistShapeShape(mine, edge)
                if not measure.IsDone() or measure.Value() >= reach - _NARROWER_BY:
                    continue
                first, second = measure.PointOnShape1(1), measure.PointOnShape2(1)
                if not (close_to_a_place(first, reach) or close_to_a_place(second, reach)):
                    continue
                middle = ((first.X() + second.X()) / 2, (first.Y() + second.Y()) / 2, (first.Z() + second.Z()) / 2)
                found.append(Spot(measure.Value(), middle, _bridge(sides, my_corners, corners, measure.Value(), edge_map)))

    # 同じ所を別の面・別の辺の組から何度も拾うので、近いものは一番狭い1つにまとめる。
    kept: List[Spot] = []
    for spot in sorted(found, key=lambda spot: (round(spot.width, 7), spot.edge is None)):
        if all(gp_Pnt(*spot.point).Distance(gp_Pnt(*other.point)) > widest for other in kept):
            kept.append(spot)
    return kept


def _bridge(sides, first, second, width: float, edge_map) -> Optional[int]:
    """`first` と `second` の頂点の両方に触れる、長さが `width` ほどの辺の添字。"""
    for edge, _, corners in sides:
        if all(any(a.IsSame(b) for a in corners for b in end) for end in (first, second)):
            if GCPnts_AbscissaPoint.Length_s(BRepAdaptor_Curve(edge)) <= 1.05 * width + _TOUCHING:
                return edge_map.FindIndex(edge)
    return None


def _corners(edge) -> list:
    vertices = _brep_topology.indexed_map(edge, TopAbs_VERTEX)
    return [vertices.FindKey(i) for i in range(1, vertices.Extent() + 1)]


def _box(shape, margin: float = 0.0) -> Bnd_Box:
    box = Bnd_Box()
    BRepBndLib.Add_s(shape, box)
    if margin:
        box.Enlarge(margin)
    return box


def _name(members: Sequence[int]) -> str:
    ordered = sorted(members)
    if len(ordered) <= 4:
        return "辺 " + ", ".join(str(index) for index in ordered)
    return f"辺 {ordered[0]} ほか {len(ordered) - 1} 本の連なり"


def _at(point: Point) -> str:
    return "(" + ", ".join(f"{value:.2f}" for value in point) + ")"


def _spot_text(spot: Spot) -> str:
    edge = f"(短い辺 {spot.edge})" if spot.edge is not None else ""
    return f"幅 {spot.width:.2g} mm の所 {_at(spot.point)}{edge}"

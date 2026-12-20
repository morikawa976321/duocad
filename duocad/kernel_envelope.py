"""選択領域を包む形 D(d)( D(-R)( D(R)(和集合) ) ) の幾何(OCPを触るカーネル層。`kernel_sketch` を使う一方向)。

楕円・ベジエの辺は、先に円弧の列へ直す(`kernel_arc_fit`)。線分と円弧だけの形はオフセットしても線分と円弧だけなので、
OCCT の2Dオフセットの結果を、段ごとに式で検算できる(`_offset_error`)。
"""
from __future__ import annotations

import math
from typing import Any, Dict, List, NamedTuple, Sequence, Tuple

import numpy as np
from OCP.BRepAdaptor import BRepAdaptor_Curve
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakeWire
from OCP.BRepClass import BRepClass_FaceClassifier
from OCP.BRepOffsetAPI import BRepOffsetAPI_MakeOffset
from OCP.BRepTools import BRepTools_WireExplorer
from OCP.GeomAbs import GeomAbs_Arc
from OCP.TopAbs import TopAbs_Orientation, TopAbs_ShapeEnum, TopAbs_State
from OCP.TopoDS import TopoDS
from OCP.gp import gp_Ax3, gp_Pln, gp_Pnt, gp_Vec

from . import (
    brep_geometry as _brep_geometry,
    brep_planar as _brep_planar,
    brep_topology as _brep_topology,
    kernel_sketch as _kernel_sketch,
)
from .kernel_arc_fit import Arc, Point, arcs_of_edge, edge_of_arc

#: 曲線を円弧に直す誤差[mm]。`APPROXIMATION_TOLERANCE` の半分(つなぎの円弧のずれは、直した曲線のずれより少し大きくなる。
#: 2026-12-20 実測: 楕円の輪 17 通りを 0.001 で直すと最大 0.00107)。
FIT_TOLERANCE = 5.0e-4

#: 検算で許す、オフセットの距離からのずれ[mm]。置いた値。2026-12-20 実測(3766 通り・検算 7883 回): 通った値は最大 7.5e-12、
#: 落ちた値は最小 4.1e-2 で、間には1つも無い。
_CHECK_TOLERANCE = 1.0e-4

#: 同じ点とみなす距離[mm]。
_SAME_POINT = 1.0e-7


class Envelope(NamedTuple):
    """包んだ面の並びと、曲線を直した円弧の中心(オフセットしても中心は動かないので、結果の円弧が近似かを見分けられる)。"""

    pieces: List[Any]
    fitted_centers: List[Point]


class _Loop(NamedTuple):
    """面の境界1周。`left` は、たどる向きの左が面の内側か。"""

    arcs: List[Arc]
    left: bool


def envelope_faces(plane: dict, faces: Sequence[Any], radius: float, offset: float) -> Envelope:
    """選択領域の面 `faces` を D(offset)( D(-radius)( D(radius)(和集合) ) ) で包む。

    D(r) は半径 r の円とのミンコフスキー和(r<0 は縮小)。出力の辺は、元の直線・円弧、曲線を直した円弧、radius・offset による
    円弧だけになる。R で埋まる所が無く offset も 0 なら、元の辺のまま返す。
    面は**1枚とは限らない**(分裂した数を判定するのは呼び出し側)。空の並びはオフセットで領域が消えたこと。`radius` は 0 以上、
    `offset` は負も許す。
    """
    if not faces:
        return Envelope([], [])
    ax3 = _brep_planar._ax3_from_plane(plane)
    union = _merged(_brep_planar._union_faces(list(faces)))
    if radius == 0.0 and offset == 0.0:
        return Envelope(union, [])
    try:
        rebuilt, centers = _with_arcs(ax3, faces)
        pieces = _merged(_brep_planar._union_faces(rebuilt))
        closed = _closing(ax3, pieces, radius) if radius > 0.0 else pieces
        if offset != 0.0:
            return Envelope(_offset(ax3, closed, offset), centers)
        return Envelope(union, []) if closed is pieces else Envelope(closed, centers)
    except _BrokenOffset as error:
        raise ValueError(f"包む計算(R={radius} mm, d={offset} mm)が壊れた形を返した。R か d を少し変えてください") from error


class _BrokenOffset(Exception):
    """OCCT が失敗したか、結果が検算に通らなかった。"""


def _merged(faces: Sequence[Any]) -> List[Any]:
    return _brep_planar._shape_faces(_brep_planar._unified(_brep_topology.compound(list(faces))))


def _with_arcs(ax3: "gp_Ax3", faces: Sequence[Any]) -> Tuple[List[Any], List[Point]]:
    """直線・円でない辺を円弧の列に直した面の並び。2つ目の戻り値は直した円弧の中心。"""
    centers: List[Point] = []
    rebuilt: List[Any] = []
    for face in faces:
        wires, changed = [], False
        for wire in _wires(face):
            builder = BRepBuilderAPI_MakeWire()
            for edge in _ordered_edges(wire):
                arcs = arcs_of_edge(ax3, edge, FIT_TOLERANCE)
                if arcs is None:
                    builder.Add(edge)
                    continue
                changed = True
                centers.extend(arc.center for arc in arcs if arc.center is not None)
                if edge.Orientation() == TopAbs_Orientation.TopAbs_REVERSED:
                    arcs = arcs[::-1]
                for arc in arcs:
                    builder.Add(edge_of_arc(ax3, arc))
            if not builder.IsDone():
                raise _BrokenOffset
            wires.append(builder.Wire())
        rebuilt.extend(_faces_from_wires(ax3, wires) if changed else [face])
    return rebuilt, centers


def _closing(ax3: "gp_Ax3", faces: List[Any], radius: float) -> List[Any]:
    """D(-radius)( D(radius)(faces) )。埋まる所が無ければ `faces` そのものを返す。

    広げた形の角は、元の形に2点以上で触れる半径 `radius` の円の中心なので、辺を内側へ `radius` ずらし、角では中心を通る
    2本の線分でつないでから、その円を引く(`_offset_by_bands` でも同じ形になる。ブーリアンに渡す面が少ないぶん速い)。
    """
    grown = _offset(ax3, faces, radius)
    regions: List[Any] = []
    centers: List[Point] = []
    for face in grown:
        wires = []
        for loop in _loops(ax3, face):
            edges, corners = _moved_inward(loop, radius)
            centers.extend(corners)
            wires.append(_wire(ax3, edges))
        regions.extend(_faces_from_wires(ax3, wires))
    if not centers:
        return faces
    disks = [disk for center in centers for disk in _disk(ax3, center, radius)]
    closed = _merged(_brep_planar._shape_faces(_boolean_cut(regions, disks)))
    _require_offset(ax3, grown, closed, -radius)
    return closed


def _moved_inward(loop: _Loop, distance: float) -> Tuple[List[Arc], List[Point]]:
    """1周の辺を内側へ `distance` ずらし、離れた端どうしを元の角を通る2本の線分でつないだもの。2つ目の戻り値はその角。"""
    inward = distance if loop.left else -distance
    ends = [tuple(_moved(point, tangent, inward) for point, tangent in _end_tangents(arc)) for arc in loop.arcs]
    edges: List[Arc] = []
    corners: List[Point] = []
    for index, (arc, (start, end)) in enumerate(zip(loop.arcs, ends)):
        length = math.dist(start, end) if arc.center is None else abs(arc.sweep) * math.dist(start, arc.center)
        if length > _SAME_POINT:
            edges.append(Arc(start, end, arc.center, arc.sweep))
        following = ends[(index + 1) % len(ends)][0]
        if math.dist(end, following) > _SAME_POINT:
            corners.append(arc.end)
            edges.extend([Arc(end, arc.end, None, 0.0), Arc(arc.end, following, None, 0.0)])
    return edges, corners


def _offset(ax3: "gp_Ax3", faces: List[Any], distance: float) -> List[Any]:
    """面の和集合を `distance` だけ広げ(負なら縮め)、つながった成分ごとの面の並びにする。消えたら空リスト。"""
    if distance > 0.0:
        try:
            return _dilate(ax3, faces, distance)
        except _BrokenOffset:
            pass
    return _offset_by_bands(ax3, faces, distance)


def _dilate(ax3: "gp_Ax3", faces: Sequence[Any], distance: float) -> List[Any]:
    """`distance`(正)だけ広げる。OCCT の2Dオフセットを使う、速いほうの手。

    `BRepOffsetAPI_MakeOffset` は面を渡してもワイヤの並びしか返さないので、外周と穴を `_faces_from_wires` で組み直す。
    """
    grown: List[Any] = []
    for face in faces:
        maker = BRepOffsetAPI_MakeOffset(face, GeomAbs_Arc)
        maker.Perform(distance)
        if not maker.IsDone() or _brep_topology.is_null(maker.Shape()):
            raise _BrokenOffset
        # 入れ子の数え上げは入力の面ごと(別の面のオフセット結果は重なりうる)。
        grown.extend(_faces_from_wires(ax3, _wires(maker.Shape())))
    merged = _merged(_brep_planar._union_faces(grown))
    _require_offset(ax3, faces, merged, distance)
    return merged


def _offset_by_bands(ax3: "gp_Ax3", faces: Sequence[Any], distance: float) -> List[Any]:
    """境界から |distance| 以内を、辺ごとの帯と角ごとの円で作り、面へ足す(負なら面から引く)。

    意図的な変則: 縮めるほうは `BRepOffsetAPI_MakeOffset` を使わない。内向きのオフセットは同心円の面で必ず失敗し、穴のある面
    (箱 − 面)を広げて引いても、例外を出さずに別の形になることがある。
    広げるほうの予備にもする(2026-12-20 実測: 3766 通りのうち 28 通りで OCCT が失敗し、これはすべて通る)。先に使わないのは、
    楕円を大きく広げると帯どうしの重なりが増えて遅いから(中央 1.4 秒・最大 203 秒。OCCT は中央 0.1 秒)。
    """
    tools: List[Any] = []
    for loop in (loop for face in faces for loop in _loops(ax3, face)):
        side = -distance if loop.left else distance
        for arc, following in zip(loop.arcs, loop.arcs[1:] + loop.arcs[:1]):
            for part in _short_arcs(arc):
                tools.extend(_band(ax3, part, side))
            if math.dist(_moved(*_end_tangents(arc)[1], side), _moved(*_end_tangents(following)[0], side)) > _SAME_POINT:
                tools.extend(_disk(ax3, arc.end, abs(distance)))
    if distance > 0.0:
        pieces = _brep_planar._union_faces([*faces, *tools])
    else:
        pieces = _brep_planar._shape_faces(_boolean_cut(faces, tools))
    merged = _merged(pieces)
    _require_offset(ax3, faces, merged, distance)
    return merged


def _short_arcs(arc: Arc) -> List[Arc]:
    """`arc` を、回転角が 3π/4 以下の円弧に等分したもの(帯の面が1周して自分に触れないようにする)。"""
    count = max(1, math.ceil(abs(arc.sweep) / (0.75 * math.pi)))
    points = [arc.start, *(_point_and_tangent(arc, k / count)[0] for k in range(1, count)), arc.end]
    return [Arc(start, end, arc.center, arc.sweep / count) for start, end in zip(points, points[1:])]


def _band(ax3: "gp_Ax3", arc: Arc, side: float) -> List[Any]:
    """`arc` と、それを進む向きの左へ `side` ずらした辺の間の面。ずらすと円の中心を越えるなら、中心までの扇形。"""
    if math.dist(arc.start, arc.end) <= _SAME_POINT:
        return []
    start, end = (_moved(point, tangent, side) for point, tangent in _end_tangents(arc))
    if arc.center is not None and side * arc.sweep > 0.0 and abs(side) > math.dist(arc.start, arc.center) - _SAME_POINT:
        start = end = arc.center
    far = [Arc(end, start, arc.center, -arc.sweep)] if math.dist(start, end) > _SAME_POINT else []
    return _faces_from_wires(ax3, [_wire(ax3, [arc, Arc(arc.end, end, None, 0.0), *far, Arc(start, arc.start, None, 0.0)])])


def _boolean_cut(faces: Sequence[Any], tools: Sequence[Any]) -> Any:
    try:
        return _brep_planar._boolean(BRepAlgoAPI_Cut(), faces, tools)
    except ValueError as error:
        raise _BrokenOffset from error


def _disk(ax3: "gp_Ax3", center: Point, radius: float) -> List[Any]:
    start = (center[0] + radius, center[1])
    return _faces_from_wires(ax3, [_wire(ax3, [Arc(start, start, center, 2.0 * math.pi)])])


def _wire(ax3: "gp_Ax3", arcs: Sequence[Arc]) -> Any:
    builder = BRepBuilderAPI_MakeWire()
    for arc in arcs:
        builder.Add(edge_of_arc(ax3, arc))
    if not builder.IsDone():
        raise _BrokenOffset
    return builder.Wire()


def _wires(shape: Any) -> List[Any]:
    wire_map = _brep_topology.indexed_map(shape, TopAbs_ShapeEnum.TopAbs_WIRE)
    return [TopoDS.Wire_s(wire_map.FindKey(index)) for index in range(1, wire_map.Extent() + 1)]


def _ordered_edges(wire: Any) -> List[Any]:
    edges = []
    explorer = BRepTools_WireExplorer(wire)
    while explorer.More():
        edges.append(explorer.Current())
        explorer.Next()
    return edges


# --------------------------------------------------------------------------------------
# 検算 —— 線分と円弧だけの境界どうしの距離を、OCCT を使わずに測る
# --------------------------------------------------------------------------------------
#: 検算で取る、1辺あたりの標本点の数。
_CHECK_SAMPLES = 5


def _require_offset(ax3: "gp_Ax3", source: Sequence[Any], result: Sequence[Any], distance: float) -> None:
    before = [loop for face in source for loop in _loops(ax3, face)]
    after = [loop for face in result for loop in _loops(ax3, face)]
    if _offset_error(before, after, distance) > _CHECK_TOLERANCE:
        raise _BrokenOffset


def _offset_error(source: Sequence[_Loop], result: Sequence[_Loop], distance: float) -> float:
    """`result` が `source` を `distance`(負は縮小)だけオフセットした境界から、最大でどれだけ外れるか[mm]。

    両向きに見る: 結果の境界の点は元の境界からちょうど |distance| にあり、元の境界を法線の向きへずらした点は、ほかの境界が
    |distance| より近くに無い限り、結果の境界の上にある(欠けた面・消えすぎた面はこちらでしか見つからない)。
    意図的な変則: 後者は `_CHECK_TOLERANCE` だけ余分にずらして選ぶ。隙間がちょうど 2R のときや半径がちょうど R の穴では、
    広げた形どうしが線や点で触れて境界が消えるので、ちょうど |distance| で選ぶと正しい結果を断る。
    """
    reach = abs(distance)
    worst = 0.0
    if result:
        worst = float(np.abs(_distances(_samples(result, 0.0), source) - reach).max())
    beyond = _samples(source, math.copysign(reach + _CHECK_TOLERANCE, distance))
    expected = _samples(source, distance)[_distances(beyond, source) >= reach + _CHECK_TOLERANCE - 1.0e-10]
    if len(expected):
        worst = max(worst, float(_distances(expected, result).max()) if result else math.inf)
    return worst


def _samples(loops: Sequence[_Loop], distance: float) -> np.ndarray:
    """各辺の内側の標本点を、面の外へ `distance` ずらしたもの。"""
    points = []
    for loop in loops:
        outward = -distance if loop.left else distance
        for arc in loop.arcs:
            for k in range(_CHECK_SAMPLES):
                points.append(_moved(*_point_and_tangent(arc, (k + 0.5) / _CHECK_SAMPLES), outward))
    return np.array(points)


def _distances(points: np.ndarray, loops: Sequence[_Loop]) -> np.ndarray:
    """各点から、境界の線分・円弧までの最短距離。"""
    best = np.full(len(points), np.inf)
    x, y = points[:, 0:1], points[:, 1:2]
    lines = np.array([(*arc.start, *arc.end) for loop in loops for arc in loop.arcs if arc.center is None])
    if len(lines):
        x0, y0, dx, dy = lines[:, 0], lines[:, 1], lines[:, 2] - lines[:, 0], lines[:, 3] - lines[:, 1]
        along = np.clip(((x - x0) * dx + (y - y0) * dy) / (dx * dx + dy * dy), 0.0, 1.0)
        best = np.minimum(best, np.hypot(x - x0 - along * dx, y - y0 - along * dy).min(axis=1))
    arcs = [arc for loop in loops for arc in loop.arcs if arc.center is not None]
    if arcs:
        centers = np.array([arc.center for arc in arcs])
        radii = np.array([math.dist(arc.start, arc.center) for arc in arcs])
        # 反時計回りの始点から測った角が回転角の内側にあれば、最寄りは円の上。外なら端点
        first = np.array([_angle(arc, arc.start if arc.sweep > 0.0 else arc.end) for arc in arcs])
        dx, dy = x - centers[:, 0], y - centers[:, 1]
        inside = (np.arctan2(dy, dx) - first) % (2.0 * math.pi) <= np.array([abs(arc.sweep) for arc in arcs])
        ends = np.array([(*arc.start, *arc.end) for arc in arcs])
        to_ends = np.minimum(np.hypot(x - ends[:, 0], y - ends[:, 1]), np.hypot(x - ends[:, 2], y - ends[:, 3]))
        best = np.minimum(best, np.where(inside, np.abs(np.hypot(dx, dy) - radii), to_ends).min(axis=1))
    return best


def _loops(ax3: "gp_Ax3", face: Any) -> List[_Loop]:
    """面の境界(外周と穴)を、向きのついた線分・円弧の1周の並びにする。"""
    loops = []
    for wire in _wires(face):
        edges = _ordered_edges(wire)
        if len(edges) != _brep_topology.indexed_map(wire, TopAbs_ShapeEnum.TopAbs_EDGE).Extent():
            raise _BrokenOffset  # 頂点が共有されておらず、1周をたどりきれない
        loops.append([arc for edge in edges for arc in _directed_arcs(ax3, edge)])
    areas = [_signed_area(arcs) for arcs in loops]
    outer = max(range(len(loops)), key=lambda index: abs(areas[index]))
    return [_Loop(arcs, (area > 0.0) == (index == outer)) for index, (arcs, area) in enumerate(zip(loops, areas))]


def _directed_arcs(ax3: "gp_Ax3", edge: Any) -> List[Arc]:
    """線分か円に乗る辺を、ワイヤをたどる向きの `Arc` にする(点に縮んだ辺は空)。"""
    curve = BRepAdaptor_Curve(edge)
    first, last = curve.FirstParameter(), curve.LastParameter()
    if edge.Orientation() == TopAbs_Orientation.TopAbs_REVERSED:
        first, last = last, first
    start, end = (_brep_planar._to_uv(ax3, p.X(), p.Y(), p.Z()) for p in (curve.Value(first), curve.Value(last)))
    arcs = []
    for entity in _kernel_sketch.edge_entities(ax3, edge):
        params = entity["params"]
        if entity["kind"] == "line":
            arcs.append(Arc(start, end, None, 0.0))
            continue
        if entity["kind"] not in ("arc", "circle"):
            raise _BrokenOffset
        center = (params["cx"], params["cy"])
        sweep = 2.0 * math.pi if entity["kind"] == "circle" else math.radians((params["end_deg"] - params["start_deg"]) % 360.0)
        point, vector = gp_Pnt(), gp_Vec()
        curve.D1((first + last) / 2.0, point, vector)
        x, y = _brep_planar._to_uv(ax3, point.X(), point.Y(), point.Z())
        turn = (x - center[0]) * vector.Dot(gp_Vec(ax3.YDirection())) - (y - center[1]) * vector.Dot(gp_Vec(ax3.XDirection()))
        arcs.append(Arc(start, end, center, sweep if (turn > 0.0) == (last > first) else -sweep))
    return arcs


def _signed_area(arcs: Sequence[Arc]) -> float:
    """1周が囲む面積(反時計回りが正)。"""
    total = 0.0
    for arc in arcs:
        total += arc.start[0] * arc.end[1] - arc.end[0] * arc.start[1]
        if arc.center is not None:
            total += math.dist(arc.start, arc.center) ** 2 * (arc.sweep - math.sin(arc.sweep))
    return total / 2.0


def _angle(arc: Arc, point: Point) -> float:
    return math.atan2(point[1] - arc.center[1], point[0] - arc.center[0])


def _point_and_tangent(arc: Arc, ratio: float) -> Tuple[Point, Point]:
    """`arc` の始点から `ratio`(0〜1)の点と、進む向きの単位ベクトル。"""
    if arc.center is None:
        dx, dy = arc.end[0] - arc.start[0], arc.end[1] - arc.start[1]
        length = math.hypot(dx, dy)
        return (arc.start[0] + dx * ratio, arc.start[1] + dy * ratio), (dx / length, dy / length)
    angle = _angle(arc, arc.start) + arc.sweep * ratio
    radius, side = math.dist(arc.start, arc.center), math.copysign(1.0, arc.sweep)
    point = (arc.center[0] + radius * math.cos(angle), arc.center[1] + radius * math.sin(angle))
    return point, (-side * math.sin(angle), side * math.cos(angle))


def _end_tangents(arc: Arc) -> List[Tuple[Point, Point]]:
    return [_point_and_tangent(arc, ratio) for ratio in (0.0, 1.0)]


def _moved(point: Point, tangent: Point, distance: float) -> Point:
    """`point` を、`tangent` の左へ `distance` ずらした点。"""
    return point[0] - tangent[1] * distance, point[1] + tangent[0] * distance


def _faces_from_wires(ax3: "gp_Ax3", wires: Sequence[Any]) -> List[Any]:
    """ワイヤの集まりを、入れ子の深さ(偶数=外周・奇数=穴)で面(外周+穴)へ組む。

    `BRepBuilderAPI_MakeFace` はワイヤの向きによらず有界な面を作る(時計回りでも面積は正)ので、
    向きでは外周と穴を区別できない —— 他のワイヤの面が、上のワイヤの1点を含むかで数える。
    """
    pln = gp_Pln(ax3)
    entries: List[dict] = []
    for wire in wires:
        made = BRepBuilderAPI_MakeFace(pln, wire, True)
        if not made.IsDone():
            continue
        face = made.Face()
        edge = TopoDS.Edge_s(_brep_topology.indexed_map(wire, TopAbs_ShapeEnum.TopAbs_EDGE).FindKey(1))
        curve = BRepAdaptor_Curve(edge)
        point = curve.Value((curve.FirstParameter() + curve.LastParameter()) / 2.0)
        entries.append({"face": face, "point": point, "area": _brep_geometry._face_props(face)[0]})

    for entry in entries:
        entry["containers"] = [
            other
            for other in entries
            if other is not entry
            and BRepClass_FaceClassifier(other["face"], entry["point"], _brep_planar._ENVELOPE_TOLERANCE).State()
            == TopAbs_State.TopAbs_IN
        ]
        entry["depth"] = len(entry["containers"])

    holes_of: Dict[int, List[dict]] = {}
    for hole in (e for e in entries if e["depth"] % 2 == 1):
        owners = [c for c in hole["containers"] if c["depth"] % 2 == 0]
        if owners:
            owner = min(owners, key=lambda c: c["area"])
            holes_of.setdefault(id(owner), []).append(hole)

    faces: List[Any] = []
    for entry in sorted((e for e in entries if e["depth"] % 2 == 0), key=lambda e: -e["area"]):
        face = entry["face"]
        for hole in holes_of.get(id(entry), []):
            face = _brep_planar._shape_faces(_brep_planar._boolean(BRepAlgoAPI_Cut(), [face], [hole["face"]]))[0]
        faces.append(face)
    return faces

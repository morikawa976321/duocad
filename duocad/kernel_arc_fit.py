"""曲線の辺を、接線のつながった円弧の列に直す(OCPを触るカーネル層。`kernel_envelope` から呼ばれるだけの一方向)。

1区間は、両端の点と接線を通る2つの円弧(バイアーク)。誤差が許容差を超える区間を二分する。円弧は広げても縮めても円弧なので、
楕円・ベジエのオフセット曲線を `BRepOffsetAPI_MakeOffset` に渡さずに済む。
"""
from __future__ import annotations

import math
from typing import Any, Callable, List, NamedTuple, Optional, Tuple

from OCP.BRepAdaptor import BRepAdaptor_Curve
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge
from OCP.GeomAbs import GeomAbs_CurveType
from OCP.gp import gp_Ax2, gp_Ax3, gp_Circ, gp_Dir, gp_Pnt, gp_Vec

from . import brep_planar as _brep_planar

Point = Tuple[float, float]

#: 誤差を測る、1区間の内側の点の数。
_ERROR_SAMPLES = 16

#: 1辺あたりの区間の上限。これを超えるのは曲線が尖っているとき。
_MAX_SPANS = 1024


class Arc(NamedTuple):
    """`start` から `end` への円弧。`sweep` は回転角[rad](反時計回りが正、1周は ±2π)。`center` が None なら線分。"""

    start: Point
    end: Point
    center: Optional[Point]
    sweep: float


def arcs_of_edge(ax3: "gp_Ax3", edge: Any, tolerance: float) -> Optional[List[Arc]]:
    """平面 `ax3` の上の辺を、誤差 `tolerance` 以下の円弧の列にする(曲線のパラメータの順)。直線・円の辺なら None。"""
    curve = BRepAdaptor_Curve(edge)
    if curve.GetType() in (GeomAbs_CurveType.GeomAbs_Line, GeomAbs_CurveType.GeomAbs_Circle):
        return None
    xdir, ydir = gp_Vec(ax3.XDirection()), gp_Vec(ax3.YDirection())

    def point_and_tangent(parameter: float) -> Tuple[Point, Point]:
        point, vector = gp_Pnt(), gp_Vec()
        curve.D1(parameter, point, vector)
        return _brep_planar._to_uv(ax3, point.X(), point.Y(), point.Z()), (vector.Dot(xdir), vector.Dot(ydir))

    arcs = fit_arcs(point_and_tangent, curve.FirstParameter(), curve.LastParameter(), tolerance)
    return arcs


def fit_arcs(
    point_and_tangent: Callable[[float], Tuple[Point, Point]], first: float, last: float, tolerance: float
) -> List[Arc]:
    """曲線の `[first, last]` を通る、接線のつながった円弧の列。円弧と曲線の距離は `tolerance` 以下。"""
    arcs: List[Arc] = []
    spans = 0
    pending = [(first, last)]
    while pending:
        t0, t1 = pending.pop()
        fitted = _biarc(point_and_tangent(t0), point_and_tangent(t1))
        if fitted is None or _error(fitted, point_and_tangent, t0, t1) > tolerance:
            spans += 1
            if spans > _MAX_SPANS:
                raise ValueError(f"曲線を円弧で近似できない({_MAX_SPANS} 区間に割っても誤差が {tolerance} mm に収まらない)")
            middle = (t0 + t1) / 2.0
            pending.extend([(middle, t1), (t0, middle)])
            continue
        arcs.extend(fitted)
    return arcs


def _biarc(start: Tuple[Point, Point], end: Tuple[Point, Point]) -> Optional[List[Arc]]:
    """両端の点と接線を通る2つの円弧(端から継ぎ目までの接線の長さを等しく取る)。曲がりが 90 度を超えるか、端が重なる区間は None。"""
    (p0, d0), (p1, d1) = start, end
    n0, n1 = math.hypot(*d0), math.hypot(*d1)
    if n0 == 0.0 or n1 == 0.0:
        return None
    t0, t1 = (d0[0] / n0, d0[1] / n0), (d1[0] / n1, d1[1] / n1)
    v = (p1[0] - p0[0], p1[1] - p0[1])
    turn = t0[0] * t1[0] + t0[1] * t1[1]
    along = v[0] * (t0[0] + t1[0]) + v[1] * (t0[1] + t1[1])
    chord = v[0] * v[0] + v[1] * v[1]
    if turn < 0.0 or along <= 0.0:
        return None
    # 2(1 - turn) d^2 + 2 along d - chord = 0 の正の根(turn が 1 に近くても桁が落ちない形)
    d = chord / (along + math.sqrt(along * along + 2.0 * (1.0 - turn) * chord))
    joint = ((p0[0] + p1[0] + d * (t0[0] - t1[0])) / 2.0, (p0[1] + p1[1] + d * (t0[1] - t1[1])) / 2.0)
    first = _arc_from_tangent(p0, t0, joint)
    last = _arc_from_tangent(p1, (-t1[0], -t1[1]), joint)
    return [first, Arc(last.end, last.start, last.center, -last.sweep)]


def _arc_from_tangent(start: Point, tangent: Point, end: Point) -> Arc:
    """`start` を `tangent`(単位ベクトル)の向きに出て `end` に着く円弧。"""
    dx, dy = end[0] - start[0], end[1] - start[1]
    side = tangent[0] * dy - tangent[1] * dx  # 弦の、接線から左への離れ
    chord = dx * dx + dy * dy
    if abs(side) <= 1.0e-12 * math.sqrt(chord):
        return Arc(start, end, None, 0.0)
    radius = chord / (2.0 * side)
    sweep = 2.0 * math.atan2(side, tangent[0] * dx + tangent[1] * dy)
    return Arc(start, end, (start[0] - tangent[1] * radius, start[1] + tangent[0] * radius), sweep)


def _error(arcs: List[Arc], point_and_tangent: Callable[[float], Tuple[Point, Point]], t0: float, t1: float) -> float:
    """区間の曲線の標本点から、対応する側の円弧までの距離の最大。"""
    first, last = arcs
    joint = first.end
    heading = (last.end[0] - first.start[0], last.end[1] - first.start[1])
    worst = 0.0
    for k in range(1, _ERROR_SAMPLES + 1):
        point, _ = point_and_tangent(t0 + (t1 - t0) * k / (_ERROR_SAMPLES + 1))
        before = (point[0] - joint[0]) * heading[0] + (point[1] - joint[1]) * heading[1] < 0.0
        worst = max(worst, _distance(point, first if before else last))
    return worst


def _distance(point: Point, arc: Arc) -> float:
    """点から、円弧を含む円(線分を含む直線)までの距離。"""
    if arc.center is not None:
        return abs(math.dist(point, arc.center) - math.dist(arc.start, arc.center))
    dx, dy = arc.end[0] - arc.start[0], arc.end[1] - arc.start[1]
    return abs(dx * (point[1] - arc.start[1]) - dy * (point[0] - arc.start[0])) / math.hypot(dx, dy)


def edge_of_arc(ax3: "gp_Ax3", arc: Arc) -> Any:
    start, end = (_brep_planar._to_pnt(ax3, *point) for point in (arc.start, arc.end))
    if arc.center is None:
        maker = BRepBuilderAPI_MakeEdge(start, end)
    else:
        center = _brep_planar._to_pnt(ax3, *arc.center)
        # 外部の罠: 面に貼ったスケッチの `ax3` は左手系でありうるので、反時計回りの軸は `Direction()` でなく X×Y で取る
        normal = ax3.XDirection().Crossed(ax3.YDirection())
        axis = normal if arc.sweep > 0.0 else normal.Reversed()
        circle = gp_Circ(gp_Ax2(center, axis, gp_Dir(gp_Vec(center, start))), math.dist(arc.start, arc.center))
        maker = BRepBuilderAPI_MakeEdge(circle, 0.0, abs(arc.sweep))
    if not maker.IsDone():
        raise ValueError("円弧の辺を作れなかった")
    return maker.Edge()

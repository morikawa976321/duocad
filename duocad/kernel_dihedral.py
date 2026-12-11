"""辺の二面角 — 隣り合う2面のなす角。箱の角は凸でも凹でも 90°、接線連続(滑らか)なら 180°。

`select_sharp_edges`(画面・MCP)が、指した角度より鋭い辺を選ぶための表を作る。幾何は OCCT の面の法線だけで、
新しい計算はない。添字は `brep_topology.indexed_map` の1始まり(`kernel_chains.BlendChains` と同じ数え方)。
"""
from __future__ import annotations

import math
from typing import Dict, Optional

from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
from OCP.BRepGProp import BRepGProp_Face
from OCP.GeomAbs import GeomAbs_Plane
from OCP.gp import gp_Pnt, gp_Vec
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE
from OCP.TopExp import TopExp
from OCP.TopoDS import TopoDS, TopoDS_Shape
from OCP.TopTools import TopTools_IndexedDataMapOfShapeListOfShape

from . import brep_topology as _brep_topology

#: 辺の上で面の法線を測る点の数(両端を含む等間隔)。平らな面どうしは角度が辺の上で一定なので1点だけ測る。
SAMPLES = 5

#: 2面の外向き法線のなす角(折れ)がこれ未満の辺は滑らかとして表に入れない[度]。OCCT のフィレットが辺を鋭いとみなす
#: 境(`ChFi3d::IsTangentFaces` の G1 の角度の許容 0.1 rad)に揃えた置いた値(辺が滑らかなら、フィレットはそこから始められない)。
#: 実測(2026-12-11): 27部品の PC ケース(2面で成る 7,590辺)で、この表に入るかどうかと `IsTangentFaces` が偽かどうかは
#: 全辺で一致した。`IsTangentFaces` が真の辺の折れは最大 1.40 度(STEP の B-spline の取り合い。解析的なフィレットは
#: 1e-6 度未満)、偽の辺は最小 9.07 度で、この境(5.73 度)はその間に入る。
SMOOTH_BEND_DEGREES = math.degrees(0.1)

#: 法線が決まらない点(球の極など)を飛ばす、面の法線(外積)の長さの下限。
_DEGENERATE_NORMAL = 1.0e-7


def sharp_edge_angles(shape: TopoDS_Shape) -> Dict[int, float]:
    """辺の添字 → 二面角[度](辺の上でいちばん鋭い値)。滑らかな辺と、測れない辺は入れない。

    測れない辺: 隣の面が2枚でない(継ぎ目の辺は同じ面が2回現れる・縮退辺・つながりが2面でない辺)、面の上での線が無い、
    標本点の法線がすべて決まらない。いずれも「鋭い」とは言えないので選ばない。
    """
    edge_map = _brep_topology.indexed_map(shape, TopAbs_EDGE)
    edge_faces = TopTools_IndexedDataMapOfShapeListOfShape()
    TopExp.MapShapesAndAncestors_s(shape, TopAbs_EDGE, TopAbs_FACE, edge_faces)
    angles: Dict[int, float] = {}
    for number in range(1, edge_faces.Extent() + 1):
        faces = edge_faces.FindFromIndex(number)
        if faces.Extent() != 2:
            continue
        edge = TopoDS.Edge_s(edge_faces.FindKey(number))
        first, second = TopoDS.Face_s(faces.First()), TopoDS.Face_s(faces.Last())
        if first.IsSame(second) or BRep_Tool.Degenerated_s(edge):
            continue
        bend = _largest_bend(edge, first, second)
        if bend is None or bend < SMOOTH_BEND_DEGREES:
            continue
        angles[edge_map.FindIndex(edge)] = 180.0 - bend
    return angles


def _largest_bend(edge, first, second) -> Optional[float]:
    """辺の標本点での、2面の外向き法線のなす角[度]の最大。測れなければ None。"""
    curve = BRepAdaptor_Curve(edge)
    start, end = curve.FirstParameter(), curve.LastParameter()
    flat = all(BRepAdaptor_Surface(face).GetType() == GeomAbs_Plane for face in (first, second))
    steps = 1 if flat else SAMPLES
    try:
        sides = [(BRepGProp_Face(face), BRep_Tool.CurveOnSurface_s(edge, face, 0.0, 0.0)) for face in (first, second)]
    except Exception:  # noqa: BLE001  OCCT は面の上の線が無い辺で例外を投げる
        return None
    largest: Optional[float] = None
    for step in range(steps):
        parameter = start + (end - start) * (step / (steps - 1) if steps > 1 else 0.5)
        normals = [_normal(side, parameter) for side in sides]
        if normals[0] is None or normals[1] is None:
            continue
        # 外積の長さと内積から測る: 逆余弦は法線がほぼ同じ向きの所で桁が落ちる
        angle = math.degrees(math.atan2(normals[0].Crossed(normals[1]).Magnitude(), normals[0].Dot(normals[1])))
        largest = angle if largest is None else max(largest, angle)
    return largest


def _normal(side, parameter: float) -> Optional[gp_Vec]:
    """面の外向き単位法線(`BRepGProp_Face` が面の向きを含める)。法線が決まらない点は None。"""
    face, line = side
    uv = line.Value(parameter)
    point, normal = gp_Pnt(), gp_Vec()
    face.Normal(uv.X(), uv.Y(), point, normal)
    return normal.Normalized() if normal.Magnitude() > _DEGENERATE_NORMAL else None

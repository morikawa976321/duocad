"""支える面が丸めの届く距離より狭い辺(`kernel_overflow_faces.short_support`)。吸収は帯の端で肉を切るので、先が接線で
続くときは断る。浅い折れや鋭い縁の先は通す。"""
from __future__ import annotations

import math

import pytest
from OCP.BRepBuilderAPI import (
    BRepBuilderAPI_MakeEdge,
    BRepBuilderAPI_MakeFace,
    BRepBuilderAPI_MakePolygon,
    BRepBuilderAPI_MakeWire,
    BRepBuilderAPI_Transform,
)
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepFilletAPI import BRepFilletAPI_MakeFillet
from OCP.BRepPrimAPI import BRepPrimAPI_MakePrism
from OCP.GC import GC_MakeArcOfCircle
from OCP.TopoDS import TopoDS
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt, gp_Trsf, gp_Vec

from duocad import brep_geometry, brep_topology, kernel, query


def _lip_beside_a_strip(width: float, below: float, mirrored: bool = False):
    """凸の辺 x=0・z=0(長さ 10)。上面は x=0..`width` の平らな帯で終わり、その先は半径 3 の入隅が接線のまま立ち上がる。
    辺の下の側面の高さは `below`。`mirrored` は x を反転した形(平面が左手系になる)。"""

    def at(x, z):
        return gp_Pnt(x, 0.0, z)

    inset = 3.0 * math.sin(math.pi / 4)
    corners = [(0, 0), (0, -below), (8, -below), (8, 5), (width + 3, 5), (width + 3, 3)]
    wire = BRepBuilderAPI_MakeWire()
    for start, end in zip(corners, corners[1:]):
        wire.Add(BRepBuilderAPI_MakeEdge(at(*start), at(*end)).Edge())
    arc = GC_MakeArcOfCircle(at(width + 3, 3), at(width + inset, 3 - inset), at(width, 0)).Value()
    wire.Add(BRepBuilderAPI_MakeEdge(arc).Edge())
    wire.Add(BRepBuilderAPI_MakeEdge(at(width, 0), at(0, 0)).Edge())
    shape = BRepPrimAPI_MakePrism(BRepBuilderAPI_MakeFace(wire.Wire(), True).Face(), gp_Vec(0, 10, 0)).Shape()
    if mirrored:
        flip = gp_Trsf()
        flip.SetMirror(gp_Ax2(gp_Pnt(0, 0, 0), gp_Dir(1, 0, 0)))
        shape = BRepBuilderAPI_Transform(shape, flip, True).Shape()
    return shape


def _lip_folding_beyond_a_strip(width: float, degrees: float):
    """`_lip_beside_a_strip` の入隅の代わりに、帯の先が `degrees` だけ折れて上がる平面(辺の下の高さは 0.3)。"""
    polygon = BRepBuilderAPI_MakePolygon()
    for x, z in [(0, 0), (0, -0.3), (8, -0.3), (8, (8 - width) * math.tan(math.radians(degrees))), (width, 0)]:
        polygon.Add(gp_Pnt(x, 0.0, z))
    polygon.Close()
    return BRepPrimAPI_MakePrism(BRepBuilderAPI_MakeFace(polygon.Wire(), True).Face(), gp_Vec(0, 10, 0)).Shape()


def _lip_edge(shape) -> int:
    (found,) = [
        edge["index"] for edge in query.describe_edges(shape)
        if edge["kind"] == "line" and all(abs(p[0]) < 1e-6 and abs(p[2]) < 1e-6 for p in (edge["start"], edge["end"]))
    ]
    return found


def _native(shape, index: int, radius: float):
    """OCCT の `MakeFillet` だけで丸めた形。断れば None。"""
    maker = BRepFilletAPI_MakeFillet(shape)
    maker.Add(radius, TopoDS.Edge_s(brep_topology.edge_of(shape, index)))
    maker.Build()
    if not maker.IsDone() or not BRepCheck_Analyzer(maker.Shape()).IsValid():
        return None
    return maker.Shape()


@pytest.mark.parametrize("width, mirrored", [(0.003, False), (0.2, False), (0.003, True)])
def test_a_support_narrower_than_the_fillet_that_goes_on_smoothly_is_refused_with_the_place(width, mirrored):
    """支える面が丸めの届く距離より狭く、先がなめらかに続く辺は、場所と幅を示して断る。落ちると、帯の端で肉が切れた
    ほぼ角のままの形が成功扱いで返る。"""
    shape = _lip_beside_a_strip(width, below=0.3, mirrored=mirrored)
    index = _lip_edge(shape)
    assert _native(shape, index, 0.5) is None, "前提: OCCT はこの形を断る"

    with pytest.raises(ValueError, match=rf"\(-?0\.00, \d\.\d\d, -?0\.00\) の所で幅 {width:g} mm"):
        kernel.fillet_edges(shape, {index: 0.5})


def test_a_fold_as_slight_as_a_rolled_fillet_s_crease_counts_as_tangent():
    """縁に乗る丸めが残す 0.26° の折れの先も接線として断る。落ちると、duocad の丸めに続く帯を黙って通す。"""
    shape = _lip_folding_beyond_a_strip(0.2, 0.26)
    index = _lip_edge(shape)

    with pytest.raises(ValueError, match="の所で幅 0.2 mm"):
        kernel.fillet_edges(shape, {index: 0.5})


def test_a_narrow_strip_that_goes_on_past_a_shallow_fold_is_not_refused():
    """帯の先が 1.5° 折れて続く形は断らない(丸め残りが出ても通すと決めた)。落ちると、断る範囲が浅い折れの先まで広がった。"""
    shape = _lip_folding_beyond_a_strip(0.2, 1.5)
    index = _lip_edge(shape)
    assert _native(shape, index, 0.5) is None, "前提: OCCT はこの形を断る"

    rounded = kernel.fillet_edges(shape, {index: 0.5})

    assert rounded["volume_after"] < rounded["volume_before"]
    assert BRepCheck_Analyzer(rounded["shape"]).IsValid()


@pytest.mark.parametrize("width", [0.5, 0.7])
def test_a_support_as_wide_as_the_fillet_reaches_is_rounded_past_the_sharp_bottom(width):
    """幅が届く距離以上なら、辺の下の鋭い縁を越える丸め(本当のはみ出し)は通る。落ちると、幅の判定が広すぎる。"""
    radius, below = 0.5, 0.3
    shape = _lip_beside_a_strip(width, below)

    rounded = kernel.fillet_edges(shape, {_lip_edge(shape): radius})

    # 断面: 半径 0.5 の角の肉のうち、下の縁(z=-0.3)より上の分。
    inner = radius - below
    under_arc = math.pi * radius ** 2 / 4 - inner / 2 * math.sqrt(radius ** 2 - inner ** 2) - radius ** 2 / 2 * math.asin(inner / radius)
    removed = rounded["volume_before"] - rounded["volume_after"]
    assert removed == pytest.approx(10.0 * (radius * below - under_arc), rel=1e-4)


def test_a_fillet_occt_carries_past_a_narrow_strip_is_not_replaced_by_a_cut_off_one():
    """帯の先の面まで続く丸めを OCCT が作れる形は OCCT の形のまま。落ちると、帯の端で切った吸収の形に置き換わる。"""
    shape = _lip_beside_a_strip(0.003, below=6.0)
    index = _lip_edge(shape)
    native = _native(shape, index, 0.5)
    assert native is not None, "前提: OCCT はこの形を丸められる"

    rounded = kernel.fillet_edges(shape, {index: 0.5})

    assert rounded["volume_after"] == pytest.approx(brep_geometry.volume(native), rel=1e-9)

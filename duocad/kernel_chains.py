"""辺の連なり: フィレット・面取りで1本として振る舞う辺の組(画面の辺の選択単位)と、フィレットの事前検査。

画面は辺の折れ線(`kernel.tessellate_edges`)とは別に、指した辺の分だけ取り寄せる(`BlendChains`。`view.DocumentView.edge_chains`)。
添字は `brep_topology._edge_map` と同じ数え方(`indexed_map` の1始まり)。
"""
from __future__ import annotations

import math
from typing import Dict, Iterable, List, Optional, Tuple

from OCP.Bnd import Bnd_Box
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepClass import BRepClass_FaceClassifier
from OCP.BRepExtrema import BRepExtrema_DistShapeShape
from OCP.BRepFilletAPI import BRepFilletAPI_MakeFillet
from OCP.BRepGProp import BRepGProp_Face
from OCP.ChFi3d import ChFi3d
from OCP.GCPnts import GCPnts_AbscissaPoint
from OCP.GeomAbs import GeomAbs_C0, GeomAbs_CurveType, GeomAbs_G1, GeomAbs_SurfaceType
from OCP.gp import gp_Pnt, gp_Pnt2d, gp_Vec
from OCP.Law import Law_Interpol
from OCP.TopAbs import (
    TopAbs_EDGE,
    TopAbs_EXTERNAL,
    TopAbs_FACE,
    TopAbs_INTERNAL,
    TopAbs_OUT,
    TopAbs_REVERSED,
    TopAbs_VERTEX,
)
from OCP.TColgp import TColgp_Array1OfPnt2d
from OCP.TopExp import TopExp, TopExp_Explorer
from OCP.TopoDS import TopoDS, TopoDS_Shape, TopoDS_Vertex
from OCP.TopTools import TopTools_IndexedDataMapOfShapeListOfShape

from . import (
    brep_geometry as _brep_geometry,
    brep_topology as _brep_topology,
)


class BlendChains:
    """1つの形の辺の連なりを、頼まれた辺の分だけ求めて覚える。形は不変(差し替えは別の形)なので、作り直すのは形が変わったときだけ。

    `Add` 1回は形の複雑さに比例して重い(実測: 1,212辺で 0.9ms、4,812辺で 3.8ms、27部品の PC ケース
    (`web/scripts/models.mjs` の `PC_CASE_STEP`)の最大ボディ 645辺で 9.5ms)ので、全辺に呼ぶと辺数の2乗で伸びる
    (円柱の穴を400個あけた板の4,812辺で 8.4 秒)。全辺ぶんを求めるときは伸びうる辺だけに呼ぶ(`_sieve`)。篩を入れた実測:
    同じ板 0.09 秒、PC ケースで最も重いボディ(471辺・候補256本)0.71 秒、27ボディすべてで全辺に `Add` した結果と一致。
    篩そのものも重い(最大ボディで 0.12 秒。`IsTangentFaces` が大半)ので、辺1本なら篩を通さず `Add` 1回で求める。
    """

    #: 一度に頼まれた未知の辺がこれより多ければ、先に篩で伸びうる辺を絞る(篩 0.12 秒 ≒ `Add` 12回ぶん。上の実測)。
    SIEVE_ABOVE = 12

    def __init__(self, shape: TopoDS_Shape) -> None:
        self._shape = shape
        self._edge_map = _brep_topology.indexed_map(shape, TopAbs_EDGE)
        self._maker: Optional[BRepFilletAPI_MakeFillet] = None
        self._candidates: Optional[set] = None
        self._groups: Dict[int, Tuple[int, ...]] = {}

    def of(self, indices: Iterable[int]) -> Dict[int, Tuple[int, ...]]:
        """頼まれた辺それぞれ → その辺が属する連なりの添字の全部(昇順。連なりの無い辺は自分1本)。範囲外は ValueError。"""
        wanted = [int(index) for index in indices]
        extent = self._edge_map.Extent()
        for index in wanted:
            if not 1 <= index <= extent:
                raise ValueError(f"edge index out of range: {index} (1..{extent})")
        unknown = [index for index in dict.fromkeys(wanted) if index not in self._groups]
        if len(unknown) > self.SIEVE_ABOVE and self._candidates is None:
            self._candidates = set(_sieve(self._shape, self._edge_map))
        for index in unknown:
            if index in self._groups:
                continue
            if self._candidates is not None and index not in self._candidates:
                self._groups[index] = (index,)
                continue
            self._spread(index)
        return {index: self._groups[index] for index in wanted}

    def _spread(self, index: int) -> None:
        """`Add` 1回でその辺の連なりを求め、連なりの全部の辺に覚えさせる。"""
        if self._maker is None:
            self._maker = BRepFilletAPI_MakeFillet(self._shape)
        maker = self._maker
        contours = maker.NbContours()
        try:
            maker.Add(1.0, TopoDS.Edge_s(self._edge_map.FindKey(index)))
        except Exception:  # noqa: BLE001  OCCTはかけられない辺で例外を投げることがある
            self._groups[index] = (index,)
            return
        if maker.NbContours() == contours:
            self._groups[index] = (index,)
            return
        contour = contours + 1
        members = {index} | {
            self._edge_map.FindIndex(maker.Edge(contour, j)) for j in range(1, maker.NbEdges(contour) + 1)
        }
        members.discard(0)
        group = tuple(sorted(members))
        for member in group:
            self._groups[member] = group


def _sieve(shape: TopoDS_Shape, edge_map) -> List[int]:
    """連なりが伸びうる辺の添字: 頂点で伸びを止める鋭い辺が2本以下のとき、その頂点の鋭い辺(2本以上あるとき)。

    OCCT 7.9.3 の伝播(`ChFi3d_Builder::PerformElement` と `FaceTangency`、src/ChFi3d/ChFi3d_Builder_1.cxx)は、
    頂点 V で辺 E0 から E1 へ伸ばす条件を「E1 が鋭く、V に集まる他の辺(E0・E1・退化辺・INTERNAL/EXTERNAL を除く)が
    すべて滑らか」とし、鋭くない辺からは始めない。向きによる除外は止める側の辺にだけ効き、E0・E1 は全出現が
    INTERNAL / EXTERNAL の辺でもよい。よって伸びるのは、V で止める側に数える鋭い辺が {E0, E1} に含まれるときに限る。
    鋭い = 両側の面が2枚で `ChFi3d::IsTangentFaces`(G1。角度の許容 0.1 rad)が偽、または面が2枚でない。
    辺の接線の角度では絞れない: 面の継ぎ目が 0.1 rad 未満なら、辺が5度以上折れていても伸びる(平面図で 5.5° 折れた輪郭の押し出しの底辺)。
    写像は OCCT と同じ `TopExp::MapShapesAndAncestors`(継ぎ目の辺は同じ面が2回入る)。
    """
    edge_faces = TopTools_IndexedDataMapOfShapeListOfShape()
    TopExp.MapShapesAndAncestors_s(shape, TopAbs_EDGE, TopAbs_FACE, edge_faces)
    vertex_map = _brep_topology.indexed_map(shape, TopAbs_VERTEX)

    # 形状リストは走査に固定費がある(`brep_topology.listed`。4,812辺の板で 2.5 秒)。
    # 面は `Extent` / `First` / `Last` で読み、頂点に集まる辺は辺の両端から組む。
    sides: Dict[int, object] = {}
    for number in range(1, edge_faces.Extent() + 1):
        faces = edge_faces.FindFromIndex(number)
        index = edge_map.FindIndex(edge_faces.FindKey(number))
        if faces.Extent() == 2:
            sides[index] = (TopoDS.Edge_s(edge_faces.FindKey(number)), TopoDS.Face_s(faces.First()), TopoDS.Face_s(faces.Last()))
    # OCCT は止める側の辺を出現ごとに見て INTERNAL / EXTERNAL の出現だけを飛ばす。同じ辺が通常の向きでも
    # 現れれば止める側に数えるので、数えないのは全出現が INTERNAL / EXTERNAL の辺だけ(代表キー1つの向きで決めない)。
    regular: set = set()
    explorer = TopExp_Explorer(shape, TopAbs_EDGE)
    while explorer.More():
        if explorer.Current().Orientation() not in (TopAbs_INTERNAL, TopAbs_EXTERNAL):
            regular.add(edge_map.FindIndex(explorer.Current()))
        explorer.Next()
    vertex_edges: Dict[int, List[int]] = {}
    for index in range(1, edge_map.Extent() + 1):
        edge = TopoDS.Edge_s(edge_map.FindKey(index))
        if BRep_Tool.Degenerated_s(edge):
            continue
        first, last = TopoDS_Vertex(), TopoDS_Vertex()
        TopExp.Vertices_s(edge, first, last)
        for vertex in {vertex_map.FindIndex(first), vertex_map.FindIndex(last)} - {0}:
            vertex_edges.setdefault(vertex, []).append(index)

    def maybe_sharp(index: int) -> bool:
        """連続性の印が C0 でない辺は滑らか(`IsTangentFaces` が G1 で最初に見る印。標本を取らずに真を返す)。"""
        side = sides.get(index)
        return side is None or BRep_Tool.Continuity_s(side[0], side[1], side[2]) == GeomAbs_C0

    sharp_cache: Dict[int, bool] = {}

    def sharp(index: int) -> bool:
        if index not in sharp_cache:
            side = sides.get(index)
            sharp_cache[index] = side is None or not ChFi3d.IsTangentFaces_s(side[0], side[1], side[2], GeomAbs_G1)
        return sharp_cache[index]

    found: set = set()
    for edges in vertex_edges.values():
        here = [index for index in edges if maybe_sharp(index)]
        # 印で滑らかと分かった辺を除いて2本未満なら、鋭い辺は2本になりえない(高い `IsTangentFaces` を呼ばない)
        if len(here) < 2:
            continue
        sharp_here = {index for index in here if sharp(index)}
        if len({index for index in sharp_here if index in regular}) <= 2 and len(sharp_here) >= 2:
            found |= sharp_here
    return sorted(found)


#: フィレットの半径と、辺から同じ面の別の辺までの距離が「一致」とみなす差[mm]。OCCT の `Precision::Confusion`。
_COINCIDENT = 1.0e-7


def _outward_plane_normal(face: TopoDS_Shape) -> Optional[Tuple[float, float, float]]:
    """平面の面の外向き単位法線。平面でなければ None。"""
    surface = BRepAdaptor_Surface(TopoDS.Face_s(face))
    if surface.GetType() != GeomAbs_SurfaceType.GeomAbs_Plane:
        return None
    return _brep_geometry._face_normal(face)


def fillet_reach(radius: float, faces: list) -> float:
    """半径 `radius` のフィレットが、辺の両側の面の中へ使う幅(接線までの距離)。

    辺をはさむ2つの**平面**の外向き法線のなす角を φ とすると `radius * tan(φ/2)`(直角の辺は φ=90 度で `radius`、
    鈍角の辺は `radius` より短く、鋭角の辺は長い)。辺は直線で角度は辺に沿って一定。

    **どちらかが曲面(面が1枚のときも)なら `radius` とみなす**。曲面では接線の位置が曲率に依り、辺の1点の法線角
    からは決まらない: 辺の中点の法線で `radius * tan(φ/2)` を当てはめると、球を抜いた環の内周(R=2、環の幅 4)や斜めに
    切った円管の切断面の外周が、幅が偶然一致して正当なフィレットまで断られた(OCCT は `IsDone()=True`、2026-10-18 実測)。
    半径をそのまま使う側は、平面と円錐面の環の外周(R=5、環の幅 5)のように幅と半径がちょうど一致すると、OCCT が通す
    丸めも断る。落ちる窓を塞ぐ側に倒した安全側の判断で、半径をわずかにずらせば通る。
    """
    if len(faces) != 2:
        return radius
    first, second = _outward_plane_normal(faces[0]), _outward_plane_normal(faces[1])
    if first is None or second is None:
        return radius
    cosine = max(-1.0, min(1.0, sum(a * b for a, b in zip(first, second))))
    return radius * math.tan(min(math.acos(cosine), math.pi - 1.0e-6) / 2.0)


#: 触れる線の裏返りを調べる、曲がった辺1本あたりの区間の数(両端を含めて +1 点)。
_FOLD_SAMPLES = 16
#: `r·tan(φ/2)/ρ`(1 で裏返る)がこれ以上の点は、連なりに指定した最大の半径で調べる(`fillet_folds_off_face` の実測)。
_NEARLY_FOLDED = 0.95


def fillet_folds_off_face(
    shape: TopoDS_Shape, edge_map, maker: BRepFilletAPI_MakeFillet, radii: Dict[int, float]
) -> Optional[Tuple[int, float]]:
    """丸めが平面の面に触れる線が裏返り、その場で面の外へ出る連なりを探す。あれば `(裏返る辺の添字, 判定に使った半径)`。

    辺が面の内へ曲がり(曲率の中心が面の側。曲率半径 ρ)、丸めが面の中へ使う幅 `r·tan(φ/2)` が ρ 以上の点では、触れる線が
    裏返る。そこで辺から面の中へ `max(r, ρ)·tan(φ/2)` 進んだ点が面の外なら、OCCT の `Build()` は
    **ネイティブの access violation でプロセスごと落ちる**か `IsDone()=False` になる(`ChFi3d_Builder::PerformSetOfKGen` の
    null 参照。OCCT 7.9.3)。`maker` は `radii`(`{辺の添字: 半径}`)の順に辺を足し終えた組み立て前のもの。

    `r` は OCCT の半径則がその辺の上で取る最大値(`_contour_max_radii`)。裏返る寸前の点(`_NEARLY_FOLDED` 以上)だけは、
    連なりに指定した最大値と大きいほうを使う: 半径を変えた連なりは、曲がった辺の半径が裏返りに少し足りなくても落ちる。

    実測(2026-12-05。`tests/test_fillet.py` の傾いた箱の族を傾き・残る幅・半径・尺度などで振った):
    - 半径が1つの 2,184 件: 素の `Build()` が落ちた 287 件はすべてこの条件に当たり、当たった件で OCCT が正常な形を
      返したものは無い。裏返っても面の中に収まる件は止めない。傾き 0 度は裏返る辺が円で、条件に当たっても落ちない
      (`IsDone()=False`)。
    - 辺ごとに半径を変えた 3,600 件: 落ちた 622 件のうち 599 件が当たる。残り 23 件は、連なりの最大値だけで調べても
      当たらない。通る形も 1,906 件中 219 件当たる(最大値だけで調べると 319 件)。

    **平面の面でだけ測る**。
    """
    edge_faces = TopTools_IndexedDataMapOfShapeListOfShape()
    TopExp.MapShapesAndAncestors_s(shape, TopAbs_EDGE, TopAbs_FACE, edge_faces)
    for contour in range(1, maker.NbContours() + 1):
        members = [maker.Edge(contour, number) for number in range(1, maker.NbEdges(contour) + 1)]
        indices = [edge_map.FindIndex(member) for member in members]
        given = {indices.index(i): float(r) for i, r in radii.items() if i in indices}
        if not given:
            continue
        tops: Optional[List[float]] = None
        for position, (member, index) in enumerate(zip(members, indices)):
            edge = TopoDS.Edge_s(member)
            if BRep_Tool.Degenerated_s(edge) or not edge_faces.Contains(edge):
                continue
            curve = BRepAdaptor_Curve(edge)
            ancestors = edge_faces.FindFromKey(edge)
            if curve.GetType() == GeomAbs_CurveType.GeomAbs_Line or ancestors.Extent() != 2:
                continue
            first, second = TopoDS.Face_s(ancestors.First()), TopoDS.Face_s(ancestors.Last())
            for face, other in ((first, second), (second, first)):
                if BRepAdaptor_Surface(face).GetType() != GeomAbs_SurfaceType.GeomAbs_Plane:
                    continue
                if tops is None:
                    lengths = [_arc_length(TopoDS.Edge_s(each)) for each in members]
                    tops = _contour_max_radii(lengths, given, maker.ClosedAndTangent(contour))
                radius = _folds_off(edge, curve, face, other, tops[position], max(given.values()))
                if radius is not None:
                    return index, radius
    return None


def _arc_length(edge) -> float:
    return 0.0 if BRep_Tool.Degenerated_s(edge) else GCPnts_AbscissaPoint.Length_s(BRepAdaptor_Curve(edge))


def _contour_max_radii(lengths: List[float], given: Dict[int, float], periodic: bool) -> List[float]:
    """連なりの辺ごとに、OCCT の半径則がその辺の上で取る最大値。

    `lengths` は `maker.Edge` の順の辺の長さ、`given` は `{何番目の辺か: 半径}`(`Add` した順)。OCCT 7.9.3
    (`ChFiDS_FilSpine`)は `Add(R, E)` で辺の両端に R を置き、共有する頂点は後の `Add` が勝つ。値の無い連なりの両端は
    最寄りの値で埋め、周期の連なりの終端は始端の値にする。両端の値が違う辺の続きは、両端の傾きを 0 にした1本の
    `Law_Interpol` で結ぶ(定数の辺が1本も無い周期の連なりは周期で結ぶ)。そのため辺の半径は指定した値と違い、
    指定の最大を超えることもある(実測: 指定がすべて 0.99 以下の連なりで、間の辺が 3.1)。
    この半径則は `Simulate`(同じ落ち方をしうる)の後でないと `GetLaw` で読めないので、同じ作りで組み立てる。

    `periodic` は `maker.ClosedAndTangent`。`maker.Closed` は始点と終点が同じ頂点なら真で、そこが角の連なりを
    OCCT は周期にしない。
    """
    count = len(lengths)
    at: Dict[int, float] = {}  # 辺の端の番号(0〜count) → そこに置かれる半径
    for position, radius in given.items():
        at[position] = at[position + 1] = radius
    at.setdefault(0, at[min(at)])
    at.setdefault(count, at[max(at)])
    if periodic:
        at[count] = at[0]

    def fixed(position: int) -> Optional[float]:
        low = at[max(k for k in at if k <= position)]
        high = at[min(k for k in at if k > position)]
        return low if abs(low - high) <= 1.0e-7 else None

    values = [fixed(position) for position in range(count)]
    if periodic and all(value is None for value in values):
        starts = [sum(lengths[:k]) for k in range(count + 1)]
        law = _radius_law([(starts[k], at[k]) for k in sorted(at)], periodic=True)
        return [_law_top(law, starts[position], lengths[position]) for position in range(count)]
    tops = [0.0 if value is None else value for value in values]
    # 周期の連なりは、定数の辺から数え始めると半径の変わる続きが継ぎ目で切れない
    first = next((position for position, value in enumerate(values) if value is not None), 0) if periodic else 0
    order = [(first + step) % count for step in range(count)]
    step = 0
    while step < count:
        if values[order[step]] is not None:
            step += 1
            continue
        run: List[Tuple[int, float]] = []  # (辺の番号, 続きの始点からの弧長)
        points: List[Tuple[float, float]] = []
        travelled = 0.0
        while step < count and values[order[step]] is None:
            position = order[step]
            run.append((position, travelled))
            for end, along in ((position, travelled), (position + 1, travelled + lengths[position])):
                if end in at and (not points or along > points[-1][0] + 1.0e-7):
                    points.append((along, at[end]))
            travelled += lengths[position]
            step += 1
        law = _radius_law(points, periodic=False)
        for position, start in run:
            tops[position] = _law_top(law, start, lengths[position])
    return tops


def _radius_law(points: List[Tuple[float, float]], periodic: bool) -> Law_Interpol:
    """`(弧長, 半径)` を OCCT の半径則と同じ作りで結ぶ。"""
    array = TColgp_Array1OfPnt2d(1, len(points))
    for number, (along, radius) in enumerate(points, start=1):
        array.SetValue(number, gp_Pnt2d(along, radius))
    law = Law_Interpol()
    if periodic:
        law.Set(array, True)
    else:
        law.Set(array, 0.0, 0.0, False)
    return law


def _law_top(law: Law_Interpol, start: float, length: float) -> float:
    first, last = law.Bounds()
    return max(law.Value(min(last, max(first, start + length * step / 32))) for step in range(33))


def _folds_off(edge, curve: BRepAdaptor_Curve, face, other, radius: float, widest: float) -> Optional[float]:
    """辺の標本点で、`face` に触れる線が裏返ったうえ面の外へ出れば、その判定に使った半径。

    `radius` はこの辺の上の半径の最大、`widest` は連なりに指定した最大(`fillet_folds_off_face`)。
    """
    explorer = TopExp_Explorer(face, TopAbs_EDGE)
    while explorer.More() and not explorer.Current().IsSame(edge):
        explorer.Next()
    if not explorer.More():
        return None
    # 面の材料は、外から見て辺の向きの左側(外向き法線 × 接線)
    side = -1.0 if explorer.Current().Orientation() == TopAbs_REVERSED else 1.0
    start, end = curve.FirstParameter(), curve.LastParameter()
    for step in range(_FOLD_SAMPLES + 1):
        parameter = start + (end - start) * step / _FOLD_SAMPLES
        point, velocity, acceleration = gp_Pnt(), gp_Vec(), gp_Vec()
        curve.D2(parameter, point, velocity, acceleration)
        speed = velocity.Magnitude()
        if speed <= _COINCIDENT:
            continue
        normal = _normal_at(face, edge, parameter)
        if normal is None:
            continue
        inward = normal.Crossed(velocity) * (side / speed)
        curvature = acceleration.Dot(inward) / (speed * speed)  # 面の内へ曲がる向きが正
        if curvature <= 0.0:
            continue
        theirs = _normal_at(other, edge, parameter)
        if theirs is None:
            continue
        cosine = max(-1.0, min(1.0, normal.Dot(theirs)))
        factor = math.tan(min(math.acos(cosine), math.pi - 1.0e-6) / 2.0)
        used = max(radius, widest) if radius * factor * curvature >= _NEARLY_FOLDED else radius
        if used * factor * curvature < 1.0:
            continue
        need = max(used, 1.0 / curvature) * factor - _COINCIDENT
        reached = gp_Pnt(point.XYZ() + inward.XYZ() * need)
        if BRepClass_FaceClassifier(face, reached, _COINCIDENT).State() == TopAbs_OUT:
            return used
    return None


def _normal_at(face, edge, parameter: float) -> Optional[gp_Vec]:
    """辺の上の点(辺の曲線のパラメータ)での、面の外向き単位法線。法線が決まらない点(球の極など)は None。"""
    uv = BRep_Tool.CurveOnSurface_s(edge, face, 0.0, 0.0).Value(parameter)
    point, normal = gp_Pnt(), gp_Vec()
    BRepGProp_Face(face).Normal(uv.X(), uv.Y(), point, normal)
    return normal.Normalized() if normal.Magnitude() > _COINCIDENT else None


def fillet_consumes_face(shape: TopoDS_Shape, edge_map, radii: Dict[int, float]) -> Optional[Tuple[int, int]]:
    """フィレットが辺の隣の平面の面を過不足なく食い尽くすものを探す。あれば `(辺の添字, 反対側の辺の添字)`。

    フィレットは辺から面の中へ幅 `w`(`fillet_reach`。直角の辺では半径そのもの)を使う。その幅が、同じ面の別の辺
    (辺と頂点を共有しない辺)までの距離と一致すると面を過不足なく食い尽くし、OCCT は `IsDone()=False` で断るか、
    **ネイティブの access violation でプロセスごと落ちる**(Python の例外にならず `except` で捕まらない)。
    落ちる実測: `BRepPrimAPI_MakeBox` の箱の上面を厚さ 2 で抜き、縁(厚さ 2 の環状の面)の外側の辺を半径 2 で丸める
    (縁の外側4辺・縁の8辺・X に平行な辺全部・Y に平行な辺全部・全辺)。半径が 2 の 1.000000001 倍・0.999999999 倍では
    落ちない(窓は 2e-9 mm 未満)。同じ形を押し出しで作ると `IsDone()=False`。
    鈍角の辺は幅が半径より短いので、半径が面の幅と一致しても面は食い尽くされない(平行四辺形(0,0)(10,0)(13,4)(3,4)の
    柱の(10,0)の縦辺は R=5 で体積 1172.7 の正常な形になり、幅 5 を食い尽くす R=10 で `IsDone()=False`、2026-10-18 実測)。
    **平面の面でだけ測る**(曲面の面は実測していない)。面取りは同じ距離で落ちなかったので対象にしない。
    """
    edge_faces = TopTools_IndexedDataMapOfShapeListOfShape()
    TopExp.MapShapesAndAncestors_s(shape, TopAbs_EDGE, TopAbs_FACE, edge_faces)
    vertex_map = _brep_topology.indexed_map(shape, TopAbs_VERTEX)
    face_map = _brep_topology.indexed_map(shape, TopAbs_FACE)
    boundaries: Dict[int, List[tuple]] = {}

    def vertices_of(edge: TopoDS_Shape) -> set:
        first, last = TopoDS_Vertex(), TopoDS_Vertex()
        TopExp.Vertices_s(TopoDS.Edge_s(edge), first, last)
        return {vertex_map.FindIndex(first), vertex_map.FindIndex(last)} - {0}

    def boundary_of(face: TopoDS_Shape) -> List[tuple]:
        """面の縁の辺ごとの `(辺の添字, 辺, 外接箱, 頂点の添字の集合)`(面ごとに1回だけ求める)。"""
        key = face_map.FindIndex(face)
        if key not in boundaries:
            entries = []
            face_edges = _brep_topology.indexed_map(face, TopAbs_EDGE)
            for number in range(1, face_edges.Extent() + 1):
                edge = face_edges.FindKey(number)
                if BRep_Tool.Degenerated_s(TopoDS.Edge_s(edge)):
                    continue
                box = Bnd_Box()
                BRepBndLib.Add_s(edge, box)
                entries.append((edge_map.FindIndex(edge), edge, box, vertices_of(edge)))
            boundaries[key] = entries
        return boundaries[key]

    for index, radius in radii.items():
        edge = edge_map.FindKey(int(index))
        if not edge_faces.Contains(edge):
            continue
        ancestors = edge_faces.FindFromKey(edge)
        if ancestors.Extent() == 0:
            continue
        faces = [ancestors.First(), ancestors.Last()] if ancestors.Extent() > 1 else [ancestors.First()]
        box = Bnd_Box()
        BRepBndLib.Add_s(edge, box)
        mine = vertices_of(edge)
        reach = fillet_reach(float(radius), faces)
        for face in faces:
            if BRepAdaptor_Surface(TopoDS.Face_s(face)).GetType() != GeomAbs_SurfaceType.GeomAbs_Plane:
                continue
            for other_index, other, other_box, theirs in boundary_of(face):
                if other_index == int(index) or mine & theirs:
                    continue
                # 外接箱の距離は真の距離以下。半径より遠い辺は、正確な距離を測らずに除く。
                if box.Distance(other_box) > reach + _COINCIDENT:
                    continue
                measure = BRepExtrema_DistShapeShape(edge, other)
                if measure.IsDone() and abs(measure.Value() - reach) <= _COINCIDENT:
                    return int(index), other_index
    return None

"""スケッチ平面の枠と、スケッチ図形からOCCTの辺・領域を作る幾何(OCPを触るカーネル層)。

平面の枠(`face_frame` / `sketch_plane_frame` / `offset_plane_frame`)、領域検出(`sketch_regions`)、
図形種別ごとの辺と外接矩形(`_KERNEL_ENTITY_KIND_TABLE`)を持つ。面の数え方(`_face_map` の
1始まりの添字)は `brep_topology`、平面と面集合の共通機構は `brep_planar` を参照する。

戻り値の規律は kernel と同じ(JSON化できる素の値だけ)。例外は `sketch_regions` の戻りに含まれる
領域の面(`kernel_extrude.extrude_regions` の入力になる TopoDS_Face)。
"""
from __future__ import annotations

import bisect
import math
from dataclasses import dataclass
from typing import Any, Callable, Dict, Iterator, List, Sequence, Tuple

from OCP.BRep import BRep_Builder, BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut, BRepAlgoAPI_Splitter
from OCP.BRepBuilderAPI import (
    BRepBuilderAPI_Copy,
    BRepBuilderAPI_MakeEdge,
    BRepBuilderAPI_MakeFace,
    BRepBuilderAPI_MakeVertex,
    BRepBuilderAPI_MakeWire,
)
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepClass import BRepClass_FaceClassifier
from OCP.BRepExtrema import BRepExtrema_DistShapeShape
from OCP.Bnd import Bnd_Box
from OCP.BRepOffsetAPI import BRepOffsetAPI_MakeOffset
from OCP.BRepTools import BRepTools_WireExplorer
from OCP.Geom import Geom_BezierCurve, Geom_TrimmedCurve
from OCP.GeomAbs import GeomAbs_Arc, GeomAbs_CurveType, GeomAbs_Shape, GeomAbs_SurfaceType
from OCP.GeomConvert import GeomConvert_ApproxCurve, GeomConvert_BSplineCurveToBezierCurve
from OCP.TopAbs import TopAbs_Orientation, TopAbs_ShapeEnum, TopAbs_State
from OCP.TopoDS import TopoDS, TopoDS_Compound, TopoDS_Iterator, TopoDS_Shape  # noqa: F401  TopoDS_Shape は型注釈だけ
from OCP.TopTools import TopTools_ListOfShape
from OCP.TColgp import TColgp_Array1OfPnt
from OCP.gp import gp_Ax2, gp_Ax3, gp_Circ, gp_Dir, gp_Elips, gp_Pln, gp_Pnt, gp_Vec

from . import (
    brep_geometry as _brep_geometry,
    brep_planar as _brep_planar,
    brep_topology as _brep_topology,
)


def require_planar_face(shape: "TopoDS_Shape", face_index: int) -> Any:
    """面 `face_index` が平面でなければ ValueError。平面ならその面を返す(`_face_map` の数え直しを避ける)。"""
    face = _brep_topology.face_of(shape, face_index)
    kind = _brep_geometry.classify_face(face)
    if kind != "plane":
        raise ValueError(
            f"face {face_index} is {kind}: スケッチを貼れるのは平面の面だけ"
        )
    return face


def face_frame(shape: "TopoDS_Shape", face_index: int) -> dict:
    """面 `face_index` の**その時点の姿勢**を素の数値の枠として切り出す。

    戻り値は `sketch_plane_frame` と同じ形 —— {"origin", "u", "v", "normal"}。

    **これがスケッチの姿勢を「焼き付ける」入口である**。スケッチを貼った面の添字は、その後の
    面取り・フィレットで(スケッチと無関係な場所の操作でも)静かに別の面へずれる。ずれた添字で
    引き直すと、平面だったはずの参照が円錐面・円筒面になって領域計算ごと落ちる
    (実測: `face is cone: スケッチ平面にできるのは平面だけ`)。
    面が完全に消えてもスケッチはその場に残る、というのが CAD の期待される挙動なので
    (Fusion 360 実機で反証確認済み)、**姿勢は作成時に1回だけ解決して固定する**。

    平面でなければ ValueError(スケッチを貼れない面)。
    """
    return _brep_planar._frame_from_ax3(_ax3_from_face(require_planar_face(shape, face_index)))


def sketch_plane_normal(plane: dict) -> Tuple[float, float, float]:
    """スケッチ平面の法線(単位)。押し出し方向の正の向き。"""
    ax3 = _brep_planar._ax3_from_plane(plane)
    direction = ax3.Direction()
    return (direction.X(), direction.Y(), direction.Z())


def sketch_plane_frame(plane: dict) -> dict:
    """スケッチ平面の3Dの枠 {"origin", "u", "v", "normal"}(各 [x,y,z])を素の数値で返す。

    (u, v) と3D座標を行き来する規則そのもの(`p = origin + u*u_axis + v*v_axis`)。アプリ層が
    独自に持つと基準平面の軸の取り方と `ZReverse` の扱いがずれるので、**枠はコアが配る**。
    """
    return _brep_planar._frame_from_ax3(_brep_planar._ax3_from_plane(plane))


def offset_plane_frame(frame: dict, distance: float) -> dict:
    """`frame` を自身の法線方向へ `distance` だけ平行移動した枠(u/v/normalは不変)。

    `gp_Ax3` を経由しない数値計算。**往復検査はここでせず**、後で `_ax3_from_frame` を通るときに行う。
    """
    origin = frame["origin"]
    normal = frame["normal"]
    return {
        "origin": [float(origin[i]) + float(normal[i]) * float(distance) for i in range(3)],
        "u": [float(value) for value in frame["u"]],
        "v": [float(value) for value in frame["v"]],
        "normal": [float(value) for value in normal],
    }


def copy_face(face: Any) -> Any:
    """領域の面の写し(形も三角形分割も元と共有しない)。

    `region` は検出結果を入力の署名で共有する(`region._DETECTED`)。面は測る間だけ三角形分割を書き込まれ(`kernel.tessellate`)、
    押し出したソリッドの底面にもそのまま入るので、共有した面を外へ渡すと、別の粗さの分割が混ざる・
    同じ領域を2回押し出した2つのボディが同じ面を共有してブーリアンの結果が変わる。外へ渡すのは必ずこの写し。
    """
    return TopoDS.Face_s(BRepBuilderAPI_Copy(face, True, False).Shape())


def _is_dangling_wire(wire: Any) -> bool:
    edges = _brep_topology.subshapes(wire, TopAbs_ShapeEnum.TopAbs_EDGE)
    return bool(edges) and all(edge.Orientation() == TopAbs_Orientation.TopAbs_INTERNAL for edge in edges)


def _without_dangling_wires(face: Any) -> Any:
    """面の中に残る、辺がすべて `INTERNAL` の wire(領域の内側・縁から生える行き止まりの線)を外した面。無ければ `face` 自身。

    `BRepAlgoAPI_Splitter` は領域に触れる行き止まりの線を、その領域の面に1辺だけの wire として残す。
    面そのものは `BRepCheck` を通るが、その面を押し出した(`BRepPrimAPI_MakePrism`)ソリッドが不正になる。
    線は図形としても他の領域の境界としても残るので、領域の面積・重心・個数は変わらない。
    """
    wires = _brep_topology.subshapes(face, TopAbs_ShapeEnum.TopAbs_WIRE)
    if not any(_is_dangling_wire(wire) for wire in wires):
        return face
    cleaned = copy_face(face)
    builder = BRep_Builder()
    for wire in _brep_topology.subshapes(cleaned, TopAbs_ShapeEnum.TopAbs_WIRE):
        if _is_dangling_wire(wire):
            builder.Remove(cleaned, wire)
    return cleaned


def sketch_regions(plane: dict, entities: list) -> List[dict]:
    """スケッチの閉領域を返す。

    戻り値: [{"index": int, "area": float, "face": <TopoDS_Face>, "centroid": [x,y,z]}, ...]
    添字は1始まり。順序は面積の降順、同値なら重心の (u, v) の昇順(決定的)。比べる値は面積・u・v とも小数6桁に丸めたもの
    (1ulp の差で順序が変わらないように)。丸めの境目をまたぐ差は割れうる。
    """
    if not entities:
        return []

    ax3 = _brep_planar._ax3_from_plane(plane)
    edges = []
    for entity in entities:
        edges.extend(_entity_edges(ax3, entity))
    if not edges:
        return []

    u_min, u_max, v_min, v_max = _entities_bbox_2d(entities)
    diagonal = math.hypot(u_max - u_min, v_max - v_min)
    margin = max(10.0, diagonal)
    aux = _brep_planar._plane_face(
        ax3,
        u_min - margin,
        u_max + margin,
        v_min - margin,
        v_max + margin,
    )

    arguments = TopTools_ListOfShape()
    arguments.Append(aux)
    tools = TopTools_ListOfShape()
    for edge in edges:
        tools.Append(edge)

    splitter = BRepAlgoAPI_Splitter()
    splitter.SetArguments(arguments)
    splitter.SetTools(tools)
    splitter.Build()
    if not splitter.IsDone():
        raise ValueError("BRepAlgoAPI_Splitter failed (IsDone is false)")
    result = splitter.Shape()
    if result is None or _brep_topology.is_null(result):
        raise ValueError("BRepAlgoAPI_Splitter produced an empty shape")

    tol = 1.0e-6 * max(1.0, diagonal)
    kept: List[tuple] = []
    result_map = _brep_topology._face_map(result)
    for index in range(1, result_map.Extent() + 1):
        region_face = TopoDS.Face_s(result_map.FindKey(index))
        if not _face_vertices_inside_bbox_2d(
            region_face, ax3, u_min, u_max, v_min, v_max, tol
        ):
            continue
        region_face = _without_dangling_wires(region_face)
        area, centroid = _brep_geometry._face_props(region_face)
        if area <= 0:
            continue
        u, v = _brep_planar._to_uv(ax3, centroid[0], centroid[1], centroid[2])
        # 3つのキーとも**丸めた**値。生の面積だと等しい2領域でも1e-16級の積分残差で先に決着し、
        # docstringが約束するタイブレーク(重心の u,v)が発火しない(y=0で割った半円が
        # 628.3185307179587 と ...584 になる)。重心の u も同じ: 同じ x に縦に積んだ同じ形の領域は u が
        # 1ulp ずれ、v より先に効いて順序が入れ替わる(`move_sketch_entities` の undo は座標が bit 単位では戻らない)。
        kept.append((-round(area, 6), round(u, 6), round(v, 6), area, centroid, region_face))

    kept.sort(key=lambda item: (item[0], item[1], item[2]))
    regions: List[dict] = []
    for position, item in enumerate(kept, start=1):
        _neg_area, _u, _v, area, centroid, region_face = item
        regions.append(
            {
                "index": position,
                "area": float(area),
                "face": region_face,
                "centroid": [float(centroid[0]), float(centroid[1]), float(centroid[2])],
            }
        )
    return regions


def envelope_faces(
    plane: dict, faces: Sequence[Any], radius: float, offset: float
) -> List[Any]:
    """選択領域の面 `faces` を D(offset)( D(-radius)( D(radius)(和集合) ) ) で包んだ面の並び。

    D(r) は半径 r の円とのミンコフスキー和(r<0 は縮小)。角の接続は円弧(`GeomAbs_Arc`)で、
    出力の辺は元の直線・円弧と、radius・offset による円弧だけになる(近似はしない)。
    戻り値は**単一とは限らない**(分裂した数を判定するのは呼び出し側)。空リストはオフセットで
    領域が消えたこと。`radius` は 0 以上、`offset` は負も許す。
    """
    if not faces:
        return []
    ax3 = _brep_planar._ax3_from_plane(plane)
    if radius > 0.0:
        pieces = _closing(ax3, list(faces), radius)
    else:
        pieces = _brep_planar._union_faces(list(faces))
    if offset > 0.0:
        pieces = _dilate_faces(ax3, pieces, offset)
    elif offset < 0.0:
        pieces = _erode_faces(ax3, pieces, -offset)
    return _brep_planar._shape_faces(_brep_planar._unified(_brep_topology.compound(pieces)))


#: 包んだ結果からはみ出した元の領域の面積の上限(元の面積に対する比)。正しい結果でも境界が接する所に残る細片を許す。
_CLOSING_LEFTOVER = 1.0e-6


def _closing(ax3: "gp_Ax3", faces: List[Any], radius: float) -> List[Any]:
    """D(-radius)( D(radius)(面の和集合) )。元の面をはみ出す結果は壊れたものとして捨て、別の経路で取り直す。

    外部の罠: 楕円のオフセット曲線を辺に持つ面の和は1枚にまとまらず断片のまま残ることがあり、`_erode_faces` の `箱 − 断片` で
    断片の一部が引かれずに残って、図形を内側から削る。例外も出さない。どの距離で起きるかは、面を辺で接したまま渡すか1枚に
    まとめてから渡すかで入れ替わる(2026-12-02 実測: 楕円の輪3つと内側3つ、和の面積 921.2。そのまま渡すと R=12 で 478.9・
    R=12.5 で 533.8・R=13 で空。まとめて渡すと R=8 で 407.9・R=15 で 276.5。正しくは R=8 で 1054.8・R=12 で 1073.9)。
    """
    area = sum(_brep_geometry._face_props(face)[0] for face in faces)
    merged = _brep_planar._shape_faces(_brep_planar._unified(_brep_topology.compound(_brep_planar._union_faces(faces))))
    for candidate in (faces, merged):
        try:
            closed = _erode_faces(ax3, _dilate_faces(ax3, candidate, radius), radius)
            left = _brep_planar._shape_faces(_brep_planar._boolean(BRepAlgoAPI_Cut(), faces, closed)) if closed else faces
        except ValueError:
            continue
        if sum(_brep_geometry._face_props(face)[0] for face in left) <= _CLOSING_LEFTOVER * area:
            return closed
    raise ValueError(f"へこみを埋める計算(半径 {radius} mm)が壊れた形を返した。R を少し変えてください")


def _erode_faces(ax3: "gp_Ax3", faces: Sequence[Any], distance: float) -> List[Any]:
    """面の和集合を `distance` だけ縮める(補集合を広げて引く)。消えたら空リスト。

    **負のオフセットを OCCT に直接頼まない**: 同心円で囲まれた面(座金の形)の内向きオフセットは
    どの距離でも `IsDone()=False` で失敗し、円が完全に潰れる距離(r 以上)でも同じ失敗になる。
    正のオフセットは同じ形で通るので、`縮小 = 十分大きな箱 − (箱 − 面) の拡大` で取る。
    """
    box_3d = Bnd_Box()
    for face in faces:
        BRepBndLib.Add_s(face, box_3d)
    x0, y0, z0, x1, y1, z1 = box_3d.Get()
    corners = [_brep_planar._to_uv(ax3, x, y, z) for x in (x0, x1) for y in (y0, y1) for z in (z0, z1)]
    u_min, u_max = min(c[0] for c in corners), max(c[0] for c in corners)
    v_min, v_max = min(c[1] for c in corners), max(c[1] for c in corners)
    margin = 2.0 * distance + 1.0
    box = _brep_planar._plane_face(ax3, u_min - margin, u_max + margin, v_min - margin, v_max + margin)
    complement = _brep_planar._shape_faces(_brep_planar._boolean(BRepAlgoAPI_Cut(), [box], list(faces)))
    grown = _dilate_faces(ax3, complement, distance)
    return _brep_planar._shape_faces(_brep_planar._boolean(BRepAlgoAPI_Cut(), [box], grown))


def _dilate_faces(ax3: "gp_Ax3", faces: Sequence[Any], distance: float) -> List[Any]:
    """面の和集合を `distance`(正)だけ広げ、つながった成分ごとの面の並びにする。

    `BRepOffsetAPI_MakeOffset` は面を渡してもワイヤの並びしか返さないので、外周と穴を
    `_faces_from_wires` で組み直す。
    """
    result: List[Any] = []
    for face in faces:
        grown = None
        for candidate in _offset_candidates(ax3, face):
            try:
                grown = _dilate_face(ax3, candidate, distance)
            except ValueError:
                grown = None
            if grown is not None and _plausible_dilation(face, grown):
                break
        else:
            if grown is None:
                raise ValueError(f"2Dオフセット(距離 {distance} mm)に失敗した")
            raise ValueError(f"2Dオフセット(距離 {distance} mm)が壊れた形を返した")
        result.extend(grown)
    return _brep_planar._union_faces(result)


def _offset_candidates(ax3: "gp_Ax3", face: Any) -> Iterator[Any]:
    """広げる面の候補を、元の形に近い順に出す: 元の面、直線・円に乗らないオフセット曲線の辺を近似し直した面、残りのオフセット曲線の辺も近似し直した面。
    前の候補と同じになるものは出さない。

    外部の罠: 楕円の継ぎ目の付近に、ブーリアンが長さ 1e-4 mm ほどのオフセット曲線の辺を残す。短すぎて標本点が直線に乗り、
    最初の近似し直しから漏れる。近似した辺の間にこれが残ると、距離によらず `IsDone()=False` になる(2026-12-01 実測: 楕円の輪3つを
    R=11, d=7.5 で包むと、(12, 17.8) に長さ 4.1e-4 mm と 9.9e-5 mm の2辺が残り、d=5〜11 のどれでも失敗した。入力の座標を
    1e-14 mm 変えると通る)。その2辺も近似すると 2228.02 の1枚に広がる。
    """
    yield face
    retry = _offset_ready(ax3, face)
    if retry is not face:
        yield retry
    everything = _offset_ready(ax3, retry, lines_and_circles=True)
    if everything is not retry:
        yield everything


def _dilate_face(ax3: "gp_Ax3", face: Any, distance: float) -> List[Any]:
    maker = BRepOffsetAPI_MakeOffset(face, GeomAbs_Arc)
    maker.Perform(distance)
    if not maker.IsDone():
        raise ValueError(f"2Dオフセット(距離 {distance} mm)に失敗した")
    shape = maker.Shape()
    if shape is None or _brep_topology.is_null(shape):
        raise ValueError(f"2Dオフセット(距離 {distance} mm)が空の結果を返した")
    wire_map = _brep_topology.indexed_map(shape, TopAbs_ShapeEnum.TopAbs_WIRE)
    wires = [TopoDS.Wire_s(wire_map.FindKey(i)) for i in range(1, wire_map.Extent() + 1)]
    # 入れ子の数え上げは入力の面ごと(別の面のオフセット結果は重なりうる)。
    return _faces_from_wires(ax3, wires)


def _plausible_dilation(face: Any, grown: Sequence[Any]) -> bool:
    """つながった面を広げた結果としてありうるか(つながった1枚で、面積が減らない)。"""
    return len(grown) == 1 and _brep_geometry._face_props(grown[0])[0] >= _brep_geometry._face_props(face)[0] - _brep_planar._ENVELOPE_TOLERANCE


#: オフセットの前に楕円由来のオフセット曲線を置き換える多項式の B-スプラインの誤差の上限[mm]。出力の近似(`APPROXIMATION_TOLERANCE`)
#: より3桁小さく、最終の誤差にほとんど足さない。
_REOFFSET_TOLERANCE = 1.0e-6


def _offset_ready(ax3: "gp_Ax3", face: Any, lines_and_circles: bool = False) -> Any:
    """広げると失敗した・壊れた形が返った面の、直線・円に乗らないオフセット曲線の辺(`lines_and_circles` なら乗るものも)を
    多項式の B-スプラインで近似し直した面。近似する辺が無ければ元の面。

    外部の罠: 楕円を広げて縮めた面(辺が楕円のオフセットのオフセット)を `BRepOffsetAPI_MakeOffset` でさらに広げると、例外も
    `IsDone()=False` も出さずに壊れたワイヤを返す(2026-10-22 実測: 20×10 の楕円を R=1, d=1.5 で包むと、面積 43.3 と −16.8 の
    2枚に分かれた。正しくは 236.81 の1枚)。同じ面で距離によっては `IsDone()=False` になる(角度 30 度の同じ楕円で R=1, d=2。
    近似し直すと 266.53 の1枚)。`BRepBuilderAPI_NurbsConvert` で有理 B-スプラインにすると access violation で
    プロセスごと落ちる。有理でない多項式の B-スプライン(C2 を頼むので5次)に近似し直すと正しく広がる。
    壊れたときだけ使う: 辺ごとに近似すると継ぎ目の接線がわずかに折れ、広げた結果の継ぎ目に短い円弧が挟まる。
    直線・円に乗るオフセット曲線(円と長方形の領域で出る)は、それでも広げられないときまで触らない(最後に円弧へ直せなくなる)。
    """
    wire_map = _brep_topology.indexed_map(face, TopAbs_ShapeEnum.TopAbs_WIRE)
    rebuilt_wires: List[Any] = []
    changed = False
    for w in range(1, wire_map.Extent() + 1):
        builder = BRepBuilderAPI_MakeWire()
        explorer = BRepTools_WireExplorer(TopoDS.Wire_s(wire_map.FindKey(w)))
        while explorer.More():
            edge = explorer.Current()
            replacement = _reoffset_edge(ax3, edge, lines_and_circles)
            changed = changed or replacement is not None
            builder.Add(replacement if replacement is not None else edge)
            explorer.Next()
        if not builder.IsDone():
            return face
        rebuilt_wires.append(builder.Wire())
    if not changed:
        return face
    rebuilt = _faces_from_wires(ax3, rebuilt_wires)
    return rebuilt[0] if len(rebuilt) == 1 else face


def _reoffset_edge(ax3: "gp_Ax3", edge: Any, lines_and_circles: bool = False) -> Any:
    """直線・円に乗らない(`lines_and_circles` なら乗るものも)オフセット曲線の辺を、多項式の B-スプラインの辺にしたもの。
    それ以外・近似できないなら None。"""
    curve = BRepAdaptor_Curve(edge)
    if curve.GetType() != GeomAbs_CurveType.GeomAbs_OffsetCurve:
        return None
    first, last = curve.FirstParameter(), curve.LastParameter()

    def uv(parameter: float) -> Tuple[float, float]:
        point = curve.Value(parameter)
        return _brep_planar._to_uv(ax3, point.X(), point.Y(), point.Z())

    if not lines_and_circles and _entities_of_offset_curve(uv, first, last) is not None:
        return None
    approx = GeomConvert_ApproxCurve(
        Geom_TrimmedCurve(BRep_Tool.Curve_s(edge, first, last), first, last),
        _REOFFSET_TOLERANCE, GeomAbs_Shape.GeomAbs_C2, 200, 3,
    )
    if not approx.HasResult() or approx.MaxError() > _REOFFSET_TOLERANCE:
        return None
    maker = BRepBuilderAPI_MakeEdge(approx.Curve())
    return maker.Edge() if maker.IsDone() else None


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


#: 正確な図形に直せない辺を3次ベジエの列で近似するときの、誤差の上限[mm]。図形の大きさに比例させない固定値
#: (3D プリントの精度より2桁小さい。区間の数は誤差がおよそ区間長の4乗に比例するので、大きさの 1/4 乗でしか増えない)。
APPROXIMATION_TOLERANCE = 1.0e-3

#: 2本の閉曲線が同じ場所にあるとみなす線どうしの距離[mm]。どちらも `APPROXIMATION_TOLERANCE` までずれた近似でありうる。
SAME_CURVE_TOLERANCE = 2.0 * APPROXIMATION_TOLERANCE

#: `same_curve` が1区間で距離を測る点の数(両端を含む)。
_SAME_CURVE_SAMPLES = 5

#: 近似の1辺あたりの区間の上限。これを超えるのは曲線が尖っている・微分が壊れているときで、黙って細切れの線を出さずに断る。
_MAX_APPROXIMATION_SEGMENTS = 512

#: 区間の誤差を測る標本の数(区間の内側。端点は一致する)。
_APPROXIMATION_SAMPLES = 15


#: 閉曲線(`path`)の区間にできる図形の種別。
PATH_SEGMENT_KINDS = ("line", "arc", "bezier")


def face_boundary_entities(plane: dict, face: Any, ellipses: Sequence[dict] = ()) -> List[dict]:
    """面の境界(外周と穴)を、スケッチ図形 `{"kind", "params"}` の並びにする(`face_boundary_loops` を平らに並べたもの)。"""
    return [entity for loop in face_boundary_loops(plane, face, ellipses) for entity in loop]


def face_boundary_loops(plane: dict, face: Any, ellipses: Sequence[dict] = ()) -> List[List[dict]]:
    """面の境界(外周と穴)を、閉曲線1本ごとのスケッチ図形の並びにする(辺ごとの直し方は `edge_entities`)。
    2つ以上の図形の組は、端がつながって1周する。つながりを確かめられなかった1周は、図形1つずつの組に分ける。

    `ellipses` は元の領域にあった楕円の図形の params。1周のループの辺がすべて同じ楕円に乗っていれば、ループを
    その楕円1つにする(楕円を R で広げて R で縮めると、元の楕円がずらし曲線の4辺になって返る)。
    """
    ax3 = _brep_planar._ax3_from_plane(plane)
    loops: List[List[dict]] = []
    wire_map = _brep_topology.indexed_map(face, TopAbs_ShapeEnum.TopAbs_WIRE)
    for w in range(1, wire_map.Extent() + 1):
        edge_map = _brep_topology.indexed_map(wire_map.FindKey(w), TopAbs_ShapeEnum.TopAbs_EDGE)
        edges = [TopoDS.Edge_s(edge_map.FindKey(i)) for i in range(1, edge_map.Extent() + 1)]
        matched = next((params for params in ellipses if all(_edge_on_ellipse(ax3, e, params) for e in edges)), None)
        if matched is not None:
            loops.append([{"kind": "ellipse", "params": dict(matched)}])
            continue
        entities, closed = _loop_entities(ax3, TopoDS.Wire_s(wire_map.FindKey(w)), edges)
        if closed and all(entity["kind"] in PATH_SEGMENT_KINDS for entity in entities):
            loops.append(entities)
        else:
            loops.extend([entity] for entity in entities)
    return loops


#: 1周の境界で、隣り合う辺の図形の端点のずれを埋める上限[mm]。これより離れたずれは形の誤りなので、動かさずに残す。
_LOOP_GAP_LIMIT = APPROXIMATION_TOLERANCE


def _loop_entities(ax3: "gp_Ax3", wire: Any, edges: Sequence[Any]) -> Tuple[List[dict], bool]:
    """ワイヤ1周の辺を順にスケッチ図形にし、隣り合う辺の図形の端点を同じ点にそろえる。2つ目の戻り値は、端が
    つながって1周したか。

    外部の罠: `BRepOffsetAPI_MakeOffset` は、端点のずれた辺を、頂点の許容差を膨らませてつないだワイヤを返すことがある
    (2026-12-01 実測: 楕円の輪3つを R=11, d=7.5 で包み、最後の広げが近似し直しの経路を通った結果。頂点の許容差が最大
    2.5e-4 mm、辺の端点のずれが 4.8e-5 mm と 1.4e-4 mm)。図形の端点は曲線の端から取るので、ずれがそのまま図形に写り、
    スケッチの領域判定では閉じない。線分・ベジエの端点を相手へ寄せ、両側が円弧ならその間を線分でつなぐ。
    辺はワイヤに入っている順と向きでたどる: そのずれた所では頂点が共有されておらず、`BRepTools_WireExplorer` は
    そこでたどるのを止める(同じ実測で 24 辺のうち 10 辺)。入っている順で端がつながらないワイヤは端の近さで並べ直し
    (`_chain_order`)、それでもつながらなければ辺の図形を並べるだけにする。最後に極小の図形を除く(`_without_slivers`)。
    """
    def uv(curve: Any, parameter: float) -> Tuple[float, float]:
        point = curve.Value(parameter)
        return _brep_planar._to_uv(ax3, point.X(), point.Y(), point.Z())

    pieces: List[Tuple[List[dict], Tuple[float, float], Tuple[float, float]]] = []
    iterator = TopoDS_Iterator(wire)
    while iterator.More():
        edge = TopoDS.Edge_s(iterator.Value())
        made = edge_entities(ax3, edge)
        if made:
            curve = BRepAdaptor_Curve(edge)
            ends = (uv(curve, curve.FirstParameter()), uv(curve, curve.LastParameter()))
            if edge.Orientation() == TopAbs_Orientation.TopAbs_REVERSED:
                ends = (ends[1], ends[0])
                made = made[::-1]
            pieces.append((made, ends[0], ends[1]))
        iterator.Next()
    if not _chained(pieces):
        pieces = _chain_order(pieces)
        if not _chained(pieces):
            return [entity for edge in edges for entity in edge_entities(ax3, edge)], False

    entities: List[dict] = []
    for index, (made, _, end) in enumerate(pieces):
        entities.extend(made)
        following, start, _ = pieces[(index + 1) % len(pieces)]
        bridge = _join_ends(_nearest_end(made, end), _nearest_end(following, start))
        if bridge is not None:
            entities.append(bridge)
    return _without_slivers([entity for entity in entities if not _collapsed_line(entity)]), True


def _chained(pieces: Sequence[Tuple[List[dict], Tuple[float, float], Tuple[float, float]]]) -> bool:
    return all(
        math.dist(end, pieces[(index + 1) % len(pieces)][1]) <= _LOOP_GAP_LIMIT for index, (_, _, end) in enumerate(pieces)
    )


def _chain_order(pieces: Sequence[Tuple[List[dict], Tuple[float, float], Tuple[float, float]]]) -> list:
    """辺の図形を、終点に最も近い始点の辺を次に置く順に並べ直す。

    外部の罠: ブーリアンの結果のワイヤ(包む verb で d=0 のとき)は、辺が端のつながらない順に入っていることがある
    (2026-12-02 実測: 楕円の輪3つを R=12, d=0 で包むと 16 辺の1周がそうなり、継ぎ目の 1e-4 mm 台の線分が並べ直されずに残った)。
    """
    remaining = list(pieces[1:])
    ordered = list(pieces[:1])
    while remaining:
        nearest = min(range(len(remaining)), key=lambda index: math.dist(ordered[-1][2], remaining[index][1]))
        ordered.append(remaining.pop(nearest))
    return ordered


def _without_slivers(entities: List[dict]) -> List[dict]:
    """端のそろった1周から、長さが `APPROXIMATION_TOLERANCE` 未満の図形を落とし、前後の図形の端を1点にそろえる。

    外部の罠: `BRepOffsetAPI_MakeOffset`(GeomAbs_Arc)は、ほぼ滑らかな継ぎ目(近似し直した辺の継ぎ目)にも距離を半径とする
    ほぼ 0° の円弧を挟み、楕円の継ぎ目には 1e-4 mm ほどの辺を並べる(2026-12-02 実測: 楕円の輪3つを R=11, d=7.5 で包むと、
    (12, 25.3) に 9.2e-6 mm の円弧2つ・2.6e-5 mm のつなぎの線分・1e-4 mm 台の線分6本が並ぶ)。押し出すと極小の辺になり、
    面取り・フィレットが失敗する。
    続けて並ぶ極小の図形はまとめて1点に縮める(1つずつ落とすと端のずれが積み重なる)。まとめた端どうしが許容差以上離れていれば
    その間を線分1本にする。長い図形が2つ未満の1周は、縮めると閉じなくなるのでそのまま返す。端を寄せて短くなった図形が
    また縮められるように、数が減らなくなるまで繰り返す。
    """
    while True:
        cleaned = _without_slivers_once(entities)
        if len(cleaned) == len(entities):
            return cleaned
        entities = cleaned


def _without_slivers_once(entities: List[dict]) -> List[dict]:
    short = [_entity_length(entity) < APPROXIMATION_TOLERANCE for entity in entities]
    if not any(short) or short.count(False) < 2:
        return entities
    first_long = short.index(False)
    entities = entities[first_long:] + entities[:first_long]
    short = short[first_long:] + short[:first_long]
    kept: List[dict] = []
    index = 0
    while index < len(entities):
        if not short[index]:
            kept.append(entities[index])
            index += 1
            continue
        run_end = index
        while run_end < len(entities) and short[run_end]:
            run_end += 1
        run = entities[index:run_end]
        previous, following = kept[-1], entities[run_end % len(entities)]
        before = _nearest_end([previous], _entity_ends(run[0])[0][2])
        after = _nearest_end([following], _entity_ends(run[-1])[0][2])
        joint = _merge_ends(before, after)
        if joint is not None:
            kept.append(joint)
        index = run_end
    return kept


def _entity_length(entity: dict) -> float:
    """図形の長さ(ベジエは制御点の折れ線の長さ。曲線の長さの上限)。閉じた図形は無限大(落とさない)。"""
    params = entity["params"]
    if entity["kind"] == "line":
        return math.hypot(params["x1"] - params["x0"], params["y1"] - params["y0"])
    if entity["kind"] == "arc":
        return params["radius"] * math.radians((params["end_deg"] - params["start_deg"]) % 360.0)
    if entity["kind"] == "bezier":
        points = [(params[kx], params[ky]) for kx, ky in BEZIER_POINT_KEYS]
        return sum(math.dist(a, b) for a, b in zip(points, points[1:]))
    return math.inf


def _merge_ends(first: Any, second: Any) -> Any:
    """極小の図形の並びを挟む2つの端を1点にする。動かせる端が両方なら中点へ、片方なら相手へ寄せる。両方とも円弧の端なら、
    2つの円の交点が両方の端の近くにあればそこで円弧を終え、無ければつなぐ線分を返す(それ以外は None)。"""
    gap = math.dist(first[2], second[2])
    if gap >= APPROXIMATION_TOLERANCE:
        (x0, y0), (x1, y1) = first[2], second[2]
        return {"kind": "line", "params": {"x0": x0, "y0": y0, "x1": x1, "y1": y1}}
    if first[1] is not None and second[1] is not None:
        middle = ((first[2][0] + second[2][0]) / 2.0, (first[2][1] + second[2][1]) / 2.0)
        _move_end(first[0], first[1], middle)
        _move_end(second[0], second[1], middle)
        return None
    if gap == 0.0:
        return None
    if first[1] is not None or second[1] is not None:
        return _join_ends(first, second)
    if _end_arcs_at_intersection(first, second):
        return None
    return _join_ends(first, second)


def _end_arcs_at_intersection(first: Any, second: Any) -> bool:
    """2つの円弧の端を、両方の円の交点のうち両方の端から `_LOOP_GAP_LIMIT` 以内にあるものへ動かす。無ければ何もしない。"""
    (c1x, c1y, r1), (c2x, c2y, r2) = (
        (end[0]["params"]["cx"], end[0]["params"]["cy"], end[0]["params"]["radius"]) for end in (first, second)
    )
    distance = math.hypot(c2x - c1x, c2y - c1y)
    if distance == 0.0:
        return False
    along = (r1 * r1 - r2 * r2 + distance * distance) / (2.0 * distance)
    across_squared = r1 * r1 - along * along
    if across_squared < 0.0:
        return False
    across = math.sqrt(across_squared)
    ux, uy = (c2x - c1x) / distance, (c2y - c1y) / distance
    base = (c1x + along * ux, c1y + along * uy)
    candidates = [(base[0] - sign * across * uy, base[1] + sign * across * ux) for sign in (1.0, -1.0)]
    point = min(candidates, key=lambda p: math.dist(p, first[2]) + math.dist(p, second[2]))
    if max(math.dist(point, first[2]), math.dist(point, second[2])) > _LOOP_GAP_LIMIT:
        return False
    for end in (first, second):
        params = end[0]["params"]
        key = min(("start_deg", "end_deg"), key=lambda k: abs((params[k] - _angle_of(params, end[2]) + 180.0) % 360.0 - 180.0))
        params[key] = _angle_of(params, point)
    return True


def _angle_of(params: dict, point: Tuple[float, float]) -> float:
    return math.degrees(math.atan2(point[1] - params["cy"], point[0] - params["cx"]))


_END_KEYS = (("x0", "y0"), ("x1", "y1"))
#: ベジエの端点を動かすとき一緒に動かす制御点(端の接線の向きを保つ)。
_BEZIER_HANDLE_KEYS = {("x0", "y0"): ("cx1", "cy1"), ("x1", "y1"): ("cx2", "cy2")}


def _entity_ends(entity: dict) -> List[Tuple[dict, Any, Tuple[float, float]]]:
    """図形の端 `(図形, 動かせる端点のキー or None, 点)`。円弧の端は動かせない(None)。閉じた図形は端を持たない。"""
    kind, params = entity["kind"], entity["params"]
    if kind in ("line", "bezier"):
        return [(entity, keys, (params[keys[0]], params[keys[1]])) for keys in _END_KEYS]
    if kind == "arc":
        cx, cy, radius = params["cx"], params["cy"], params["radius"]
        return [
            (entity, None, (cx + radius * math.cos(math.radians(params[key])), cy + radius * math.sin(math.radians(params[key]))))
            for key in ("start_deg", "end_deg")
        ]
    return []


def _nearest_end(entities: Sequence[dict], point: Tuple[float, float]) -> Any:
    ends = [end for entity in entities for end in _entity_ends(entity)]
    return min(ends, key=lambda end: math.dist(end[2], point)) if ends else None


def _join_ends(first: Any, second: Any) -> Any:
    """2つの端を同じ点にする。動かせる側を相手へ寄せ、両方とも円弧の端なら、つなぐ線分を返す(それ以外は None)。"""
    if first is None or second is None:
        return None
    gap = math.dist(first[2], second[2])
    if gap == 0.0 or gap > _LOOP_GAP_LIMIT:
        return None
    if first[1] is not None:
        _move_end(first[0], first[1], second[2])
    elif second[1] is not None:
        _move_end(second[0], second[1], first[2])
    else:
        (x0, y0), (x1, y1) = first[2], second[2]
        return {"kind": "line", "params": {"x0": x0, "y0": y0, "x1": x1, "y1": y1}}
    return None


def _move_end(entity: dict, keys: Tuple[str, str], point: Tuple[float, float]) -> None:
    params = entity["params"]
    dx, dy = point[0] - params[keys[0]], point[1] - params[keys[1]]
    params[keys[0]], params[keys[1]] = point
    handle = _BEZIER_HANDLE_KEYS.get(keys) if entity["kind"] == "bezier" else None
    if handle is not None:
        params[handle[0]] += dx
        params[handle[1]] += dy


def _collapsed_line(entity: dict) -> bool:
    """端点をそろえた結果、長さが無くなった線分(隣どうしは同じ点でつながっているので、消しても閉じたまま)。"""
    params = entity["params"]
    return entity["kind"] == "line" and math.hypot(params["x1"] - params["x0"], params["y1"] - params["y0"]) <= 1.0e-12


def edge_entities(ax3: "gp_Ax3", edge: Any) -> List[dict]:
    """平面 `ax3` の上にある辺1本を、スケッチ図形 `{"kind", "params"}` の並びにする(点に縮んだ辺は空)。

    線分・円/円弧・閉じた楕円・3次以下の多項式のベジエ/B-スプライン・直線や円に乗るオフセット曲線は**正確な**図形にする。
    それ以外(楕円弧・楕円のオフセット・有理 B-スプラインなど)は3次ベジエの列で近似し、その図形に `"approximated": True` を
    付ける(誤差は `APPROXIMATION_TOLERANCE` 以下)。ポリラインにはしない(押し出した側面が線分の数だけ平面に割れる。
    docs/DESIGN_DECISIONS.md)。
    """
    curve = BRepAdaptor_Curve(edge)
    first, last = curve.FirstParameter(), curve.LastParameter()
    kind = curve.GetType()

    def uv(parameter: float) -> Tuple[float, float]:
        point = curve.Value(parameter)
        return _brep_planar._to_uv(ax3, point.X(), point.Y(), point.Z())

    if kind == GeomAbs_CurveType.GeomAbs_Line:
        (x0, y0), (x1, y1) = uv(first), uv(last)
        if math.hypot(x1 - x0, y1 - y0) <= _brep_planar._ENVELOPE_TOLERANCE:
            return []
        return [{"kind": "line", "params": {"x0": x0, "y0": y0, "x1": x1, "y1": y1}}]
    if kind == GeomAbs_CurveType.GeomAbs_Circle:
        circle = curve.Circle()
        centre = circle.Location()
        cx, cy = _brep_planar._to_uv(ax3, centre.X(), centre.Y(), centre.Z())
        return _circular_entities(uv, first, last, cx, cy, circle.Radius())
    if kind == GeomAbs_CurveType.GeomAbs_Ellipse and _closed_edge(uv, first, last):
        return [{"kind": "ellipse", "params": _ellipse_params(ax3, curve.Ellipse())}]
    if kind == GeomAbs_CurveType.GeomAbs_OffsetCurve:
        fitted = _entities_of_offset_curve(uv, first, last)
        if fitted is not None:
            return fitted
    if kind in (GeomAbs_CurveType.GeomAbs_BezierCurve, GeomAbs_CurveType.GeomAbs_BSplineCurve):
        exact = _polynomial_beziers(ax3, curve, kind, first, last)
        if exact is not None:
            return exact
    return _approximated_beziers(ax3, curve, first, last)


def _bezier_entity(points: Sequence[Tuple[float, float]], approximated: bool = False) -> dict:
    """制御点4つ(始点・制御点1・制御点2・終点)のスケッチ図形。"""
    params = {}
    for (key_x, key_y), (x, y) in zip(BEZIER_POINT_KEYS, points):
        params[key_x], params[key_y] = x, y
    entity: dict = {"kind": "bezier", "params": params}
    if approximated:
        entity["approximated"] = True
    return entity


def _polynomial_beziers(ax3: "gp_Ax3", curve: Any, kind: Any, first: float, last: float) -> Any:
    """3次以下の非有理ベジエ/B-スプラインの辺 `[first, last]` を、3次ベジエの図形へ**正確に**分ける。直せなければ None。"""
    if kind == GeomAbs_CurveType.GeomAbs_BezierCurve:
        # 写しを切る: `BRepAdaptor_Curve.Bezier()` は位置が恒等なら辺の曲線そのものを返し、`Segment` は辺の形を書き換える(実測)
        bezier = curve.Bezier().Copy()
        if bezier.IsRational() or bezier.Degree() > 3:
            return None
        if first > bezier.FirstParameter() or last < bezier.LastParameter():
            bezier.Segment(first, last)
        arcs = [bezier]
    else:
        bspline = curve.BSpline()
        if bspline.IsRational() or bspline.Degree() > 3:
            return None
        converter = GeomConvert_BSplineCurveToBezierCurve(bspline, first, last, 1.0e-12)
        arcs = [converter.Arc(index) for index in range(1, converter.NbArcs() + 1)]
    entities: List[dict] = []
    for arc in arcs:
        if arc.Degree() < 3:
            arc.Increase(3)
        poles = [arc.Pole(index) for index in range(1, 5)]
        points = [_brep_planar._to_uv(ax3, pole.X(), pole.Y(), pole.Z()) for pole in poles]
        if max(math.dist(points[0], point) for point in points) > _brep_planar._ENVELOPE_TOLERANCE:
            entities.append(_bezier_entity(points))
    return entities


#: 辺が元の楕円の上にあるとみなす距離[mm]。楕円を R で広げて R で縮めて戻った辺の実測の残差より十分大きく、
#: 近似の誤差の上限(`APPROXIMATION_TOLERANCE`)より十分小さい。
_ELLIPSE_MATCH_TOLERANCE = 1.0e-6


def _edge_on_ellipse(ax3: "gp_Ax3", edge: Any, params: dict) -> bool:
    """辺の標本点がすべて楕円 `params` の上にあるか。

    距離は、楕円の枠で同じ角の位置にある楕円上の点までの長さで測る(楕円上の点は 0、外れた点は真の最短距離以上)。
    """
    curve = BRepAdaptor_Curve(edge)
    first, last = curve.FirstParameter(), curve.LastParameter()
    cx, cy = float(params["cx"]), float(params["cy"])
    a, b = float(params["width"]) / 2.0, float(params["height"]) / 2.0
    if a <= 0.0 or b <= 0.0:
        return False
    angle = math.radians(float(params["angle"]))
    cos_a, sin_a = math.cos(angle), math.sin(angle)
    for k in range(_OFFSET_FIT_SAMPLES * 4 + 1):
        point = curve.Value(first + (last - first) * k / (_OFFSET_FIT_SAMPLES * 4))
        x, y = _brep_planar._to_uv(ax3, point.X(), point.Y(), point.Z())
        local_x = (x - cx) * cos_a + (y - cy) * sin_a
        local_y = -(x - cx) * sin_a + (y - cy) * cos_a
        theta = math.atan2(local_y / b, local_x / a)
        if math.hypot(local_x - a * math.cos(theta), local_y - b * math.sin(theta)) > _ELLIPSE_MATCH_TOLERANCE:
            return False
    return True


def _approximated_beziers(ax3: "gp_Ax3", curve: Any, first: float, last: float) -> List[dict]:
    """辺 `[first, last]` を3次ベジエの列で近似する(つなぎ目で接線が連続する)。

    各区間は3次エルミート(端点と、区間の内側から取った端点の1階微分の 区間長/3 を制御点に)。区間の内側の標本で、ベジエの点と
    同じ割合のパラメータにある曲線の点の距離を測り、`APPROXIMATION_TOLERANCE` を超えたら区間を二分する。標本は、区間の中にある
    曲線のノット(B-スプラインのノット、オフセット曲線なら元の曲線のノット)で区切った小区間ごとの等間隔の点(ノットの区間の中の
    細い山を飛び越えないため。ノットで区間そのものを割ると、ノットの多い滑らかな曲線が区間の上限に当たる)。
    誤差の上限は標本の点での値で、標本の間の保証ではない。
    OCCT の `GeomConvert_ApproxCurve` は使わない: 3次で接線を連続にする(C1)と区間の数はこれと同じで、C2 を頼むと黙って
    5次にする(2026-10-22 実測。20×10 の楕円を包んだ辺)。
    """
    def uv(parameter: float) -> Tuple[float, float]:
        point = curve.Value(parameter)
        return _brep_planar._to_uv(ax3, point.X(), point.Y(), point.Z())

    if max(math.dist(uv(first), uv(first + (last - first) * k / 8)) for k in range(1, 9)) <= _brep_planar._ENVELOPE_TOLERANCE:
        return []
    xdir, ydir = gp_Vec(ax3.XDirection()), gp_Vec(ax3.YDirection())

    def point_and_tangent(parameter: float, inside: float) -> Tuple[Tuple[float, float], Tuple[float, float]]:
        # 微分は区間の内側へ `inside` だけ寄せて取る: ノットの上では片側の微分しか返らず、G1 だが C1 でない継ぎ目(有理の
        # B-スプラインの円など)で区間の終わりの接線の大きさが食い違い、二分しても誤差が縮まない。
        vector = gp_Vec()
        curve.D1(parameter + inside, gp_Pnt(), vector)
        point = curve.Value(parameter)
        return _brep_planar._to_uv(ax3, point.X(), point.Y(), point.Z()), (vector.Dot(xdir), vector.Dot(ydir))

    entities: List[dict] = []
    knots = _brep_planar._smooth_breaks(curve, first, last)[1:-1]
    pending = [(first, last)]
    while pending:
        if len(entities) + len(pending) > _MAX_APPROXIMATION_SEGMENTS:
            raise ValueError(
                f"辺を3次ベジエで近似できない({_MAX_APPROXIMATION_SEGMENTS} 区間に割っても誤差が "
                f"{APPROXIMATION_TOLERANCE} mm に収まらない。曲線が尖っている)"
            )
        t0, t1 = pending.pop()
        nudge = (t1 - t0) * 1.0e-9
        (p0, d0), (p3, d3) = point_and_tangent(t0, nudge), point_and_tangent(t1, -nudge)
        third = (t1 - t0) / 3.0
        points = [p0, (p0[0] + d0[0] * third, p0[1] + d0[1] * third), (p3[0] - d3[0] * third, p3[1] - d3[1] * third), p3]
        inside = knots[bisect.bisect_right(knots, t0) : bisect.bisect_left(knots, t1)]
        if _arc_error(points, uv, t0, t1, inside) <= APPROXIMATION_TOLERANCE:
            entities.append(_bezier_entity(points, approximated=True))
        else:
            middle = (t0 + t1) / 2.0
            pending.extend([(middle, t1), (t0, middle)])
    return entities


def _arc_error(
    points: Sequence[Tuple[float, float]],
    uv: Callable[[float], Tuple[float, float]],
    t0: float,
    t1: float,
    knots: Sequence[float] = (),
) -> float:
    """ベジエ `points` と、曲線の `[t0, t1]` を同じ割合のパラメータで対応させたときの距離の最大。標本は、区間の中のノット
    `knots`(昇順)で区切った小区間ごとの内側の等間隔の点と、ノットそのもの(ノットの区間の中の細い山を見落とさない)。"""
    marks = [t0, *knots, t1]
    shares = [(knot - t0) / (t1 - t0) for knot in knots]
    for a, b in zip(marks, marks[1:]):
        shares += [((a + (b - a) * k / (_APPROXIMATION_SAMPLES + 1)) - t0) / (t1 - t0) for k in range(1, _APPROXIMATION_SAMPLES + 1)]
    worst = 0.0
    for s in shares:
        r = 1.0 - s
        weights = (r * r * r, 3.0 * r * r * s, 3.0 * r * s * s, s * s * s)
        bx = sum(w * p[0] for w, p in zip(weights, points))
        by = sum(w * p[1] for w, p in zip(weights, points))
        worst = max(worst, math.dist((bx, by), uv(t0 + (t1 - t0) * s)))
    return worst


def _circular_entities(
    uv: Callable[[float], Tuple[float, float]], first: float, last: float, cx: float, cy: float, radius: float
) -> List[dict]:
    """中心と半径の円の、辺 `[first, last]` にあたる円弧(閉じた辺は円、点に縮んだ辺は空)のスケッチ図形。"""
    if _closed_edge(uv, first, last):
        return [{"kind": "circle", "params": {"cx": cx, "cy": cy, "diameter": 2.0 * radius}}]
    (sx, sy), (ex, ey) = uv(first), uv(last)
    if math.hypot(ex - sx, ey - sy) <= _brep_planar._ENVELOPE_TOLERANCE:
        return []
    mx, my = uv((first + last) / 2.0)
    start = math.degrees(math.atan2(sy - cy, sx - cx))
    end = math.degrees(math.atan2(ey - cy, ex - cx))
    middle = math.degrees(math.atan2(my - cy, mx - cx))
    # 辺の向きと円の軸の向きは独立なので、始点→中点→終点の回り方から反時計回りの端点を決める。
    if (middle - start) % 360.0 > (end - start) % 360.0:
        start, end = end, start
    return [{"kind": "arc", "params": {"cx": cx, "cy": cy, "radius": radius, "start_deg": start, "end_deg": end}}]


#: オフセット曲線の辺を線分・円に直すとき、標本点が直線・円に乗っているとみなす距離[mm]。
#: 実測の残差は 1e-10 以下(基礎曲線が円を B-スプラインに直したもの)。
_OFFSET_FIT_TOLERANCE = 1.0e-8
_OFFSET_FIT_SAMPLES = 9


def _entities_of_offset_curve(uv: Callable[[float], Tuple[float, float]], first: float, last: float) -> Any:
    """`GeomAbs_OffsetCurve` の辺を、線分・円弧・円のスケッチ図形にする(点にまで縮んだ辺は図形なし)。直線にも円にも
    乗らなければ None(呼び出し側が近似する)。

    外部の罠: 円や直線を B-スプラインに直した辺(ブーリアンやオフセットの途中で出る)を、さらにオフセットすると、
    OCCT は辺を元の円・直線の型に戻さず `GeomAbs_OffsetCurve` のまま返す(2026-10-18 実測: 円と長方形だけの領域を
    R=0.5, d=-0.5 で包むと、円の頂点まわりの長さ 0.01〜0.1 mm の2辺が出た)。曲線そのものは元の円と同心の円で、
    標本点の円への残差は 1e-10 以下。標本点を直線・円へ当てはめ、残差が `_OFFSET_FIT_TOLERANCE` を超えるなら直さない。
    """
    params = [first + (last - first) * k / (_OFFSET_FIT_SAMPLES - 1) for k in range(_OFFSET_FIT_SAMPLES)]
    points = [uv(parameter) for parameter in params]
    start, middle, end = points[0], points[len(points) // 2], points[-1]
    extent = max(math.dist(start, point) for point in points)
    if extent <= _brep_planar._ENVELOPE_TOLERANCE:
        return []

    chord = math.dist(start, end)
    if chord > _brep_planar._ENVELOPE_TOLERANCE:
        along = ((end[0] - start[0]) / chord, (end[1] - start[1]) / chord)
        if all(abs((p[0] - start[0]) * along[1] - (p[1] - start[1]) * along[0]) <= _OFFSET_FIT_TOLERANCE for p in points):
            return [{"kind": "line", "params": {"x0": start[0], "y0": start[1], "x1": end[0], "y1": end[1]}}]

    fitted = _circle_through(start, middle, end)
    if fitted is not None:
        cx, cy, radius = fitted
        if all(abs(math.hypot(p[0] - cx, p[1] - cy) - radius) <= _OFFSET_FIT_TOLERANCE for p in points):
            return _circular_entities(uv, first, last, cx, cy, radius)
    return None


def _circle_through(a: Tuple[float, float], b: Tuple[float, float], c: Tuple[float, float]) -> Any:
    """3点を通る円 `(cx, cy, radius)`。共線なら None。

    最初の点を原点とする局所座標で解く。絶対座標の二乗を差し引く解き方だと、図形が原点から離れる(1000 mm など)と
    0.01〜0.1 mm の短い弧で桁が落ち、当てはめを検査する残差の許容を超えて包み込みを断ってしまう。
    """
    bx, by = b[0] - a[0], b[1] - a[1]
    px, py = c[0] - a[0], c[1] - a[1]
    d = 2.0 * (bx * py - by * px)
    if d == 0.0:
        return None
    sb, sc = bx * bx + by * by, px * px + py * py
    ux = (py * sb - by * sc) / d
    uy = (bx * sc - px * sb) / d
    return a[0] + ux, a[1] + uy, math.hypot(ux, uy)


def _ax3_from_face(face: Any) -> "gp_Ax3":
    """平面の面から gp_Ax3 を取る。平面でなければ ValueError。法線は面の外向きにそろえる。"""
    face = TopoDS.Face_s(face)
    adaptor = BRepAdaptor_Surface(face)
    if adaptor.GetType() != GeomAbs_SurfaceType.GeomAbs_Plane:
        raise ValueError(
            f"face is {_brep_geometry.classify_face(face)}: スケッチ平面にできるのは平面だけ"
        )
    # OCP には gp_Ax3(gp_Ax3) のコンストラクタが無いので位置・法線・X方向から組み直す。
    # 外向きと逆なら `ZReverse`(`ReverseZ` は存在しない)で法線だけを裏返す(X/Y は変わらない)。
    position = adaptor.Plane().Position()
    ax3 = gp_Ax3(position.Location(), position.Direction(), position.XDirection())
    # 外部の罠: 向きが REVERSED かどうかで反転を決めてはいけない。奇数回鏡映したボディの面は平面の Position が
    # 左手系で、REVERSED のときに Direction がすでに外を向いている(実測: 鏡映した直方体の6面すべてで法線が逆になった)。
    # `BRepGProp_Face` の外向き法線(`brep_geometry._face_normal`)と突き合わせる。
    if _brep_planar._dot3(ax3.Direction(), _brep_geometry._face_normal(face)) < 0.0:
        ax3.ZReverse()
    return ax3


def _edges_point(ax3: "gp_Ax3", params: dict) -> List[Any]:
    """点の図形は辺を持たない(領域を割らない)。"""
    return []


def _edges_line(ax3: "gp_Ax3", params: dict) -> List[Any]:
    p0 = _brep_planar._to_pnt(ax3, float(params["x0"]), float(params["y0"]))
    p1 = _brep_planar._to_pnt(ax3, float(params["x1"]), float(params["y1"]))
    maker = BRepBuilderAPI_MakeEdge(p0, p1)
    if not maker.IsDone():
        raise ValueError("failed to build a line edge")
    return [maker.Edge()]


def _curve_axis(ax3: "gp_Ax3", center: "gp_Pnt", angle_deg: float = 0.0) -> "gp_Ax2":
    """円・円弧・楕円の軸。第1軸はスケッチの X から `angle_deg` 度、パラメータが増える向きはスケッチの反時計回り。

    外部の罠: 面に貼ったスケッチの `ax3` は左手系でありうる(`ZReverse` は X/Y を据え置く。`_ax3_from_frame`)。
    `ax3.Direction()` を法線に使うと、`gp_Ax2` が Y を N×X で作り直すのでスケッチの Y と逆になり、
    円弧は時計回りに・楕円は角度が逆向きに出る(2026-10-17 実測: 立方体6面のうち5面で四分円の領域が閉じない)。
    法線はスケッチの X×Y から作る。
    """
    radians = math.radians(angle_deg)
    x_dir = ax3.XDirection()
    y_dir = ax3.YDirection()
    first = gp_Dir(
        math.cos(radians) * x_dir.X() + math.sin(radians) * y_dir.X(),
        math.cos(radians) * x_dir.Y() + math.sin(radians) * y_dir.Y(),
        math.cos(radians) * x_dir.Z() + math.sin(radians) * y_dir.Z(),
    )
    return gp_Ax2(center, x_dir.Crossed(y_dir), first)


def _edges_circle(ax3: "gp_Ax3", params: dict) -> List[Any]:
    center = _brep_planar._to_pnt(ax3, float(params["cx"]), float(params["cy"]))
    diameter = float(params["diameter"])
    if diameter <= 0:
        raise ValueError(f"circle diameter must be positive, got {diameter}")
    maker = BRepBuilderAPI_MakeEdge(gp_Circ(_curve_axis(ax3, center), diameter / 2.0))
    if not maker.IsDone():
        raise ValueError("failed to build a circle edge")
    return [maker.Edge()]


def _closed_edge(uv: Callable[[float], Tuple[float, float]], first: float, last: float) -> bool:
    """円・楕円の辺が全周か。端どうしの近さだけでは決めない: `BRepOffsetAPI_MakeOffset` は滑らかな継ぎ目に、長さ 3e-8 mm の
    円弧を挟むことがある(実測)。"""
    start = uv(first)
    tolerance = _brep_planar._ENVELOPE_TOLERANCE
    return math.dist(start, uv(last)) <= tolerance < math.dist(start, uv((first + last) / 2.0))


def _ellipse_params(ax3: "gp_Ax3", ellipse: "gp_Elips") -> dict:
    """OCCT の楕円を `ellipse` の params へ(長軸を `width` にする)。"""
    centre = ellipse.Location()
    cx, cy = _brep_planar._to_uv(ax3, centre.X(), centre.Y(), centre.Z())
    major = ellipse.XAxis().Direction()
    du = major.Dot(ax3.XDirection())
    dv = major.Dot(ax3.YDirection())
    return {
        "cx": cx,
        "cy": cy,
        "width": 2.0 * ellipse.MajorRadius(),
        "height": 2.0 * ellipse.MinorRadius(),
        "angle": math.degrees(math.atan2(dv, du)),
    }


#: 長半径と短半径の差がこれ以下の楕円は、辺を円にする[mm]。OCCT の `Precision::Confusion`(1e-7)の10倍。
_CIRCULAR_ELLIPSE_TOLERANCE = 1.0e-6


def _ellipse_gp(ax3: "gp_Ax3", params: dict) -> Any:
    """`ellipse` の params を OCCT の楕円(`gp_Elips`)へ。縦横がほぼ等しいときは円(`gp_Circ`)。

    外部の罠: `gp_Elips` は長半径 >= 短半径でないと `Standard_ConstructionError` になる
    (2026-10-17 実測: (5,10) で失敗、(5,5) は通る)。`height` の方が長いときは2つを入れ替え、軸を 90° 回して渡す。
    離心率0の `gp_Elips`(長半径と短半径の差が 5e-8 以下)の辺は、`BRepOffsetAPI_MakeOffset` に渡すと
    例外にならず access violation でプロセスごと落ちる(差が 1e-7 以上なら ValueError)。
    縦横が等しい楕円は docs/ELLIPSE.md が「真円になるだけ」と許すので、辺を円にする。
    """
    center = _brep_planar._to_pnt(ax3, float(params["cx"]), float(params["cy"]))
    semi_width = float(params["width"]) / 2.0
    semi_height = float(params["height"]) / 2.0
    if semi_width <= 0 or semi_height <= 0:
        raise ValueError(f"ellipse width/height must be positive, got {params['width']} x {params['height']}")
    if abs(semi_width - semi_height) <= _CIRCULAR_ELLIPSE_TOLERANCE:
        return gp_Circ(_curve_axis(ax3, center), (semi_width + semi_height) / 2.0)
    angle_deg = float(params["angle"])
    if semi_height > semi_width:
        semi_width, semi_height = semi_height, semi_width
        angle_deg += 90.0
    return gp_Elips(_curve_axis(ax3, center, angle_deg), semi_width, semi_height)


def _edges_ellipse(ax3: "gp_Ax3", params: dict) -> List[Any]:
    maker = BRepBuilderAPI_MakeEdge(_ellipse_gp(ax3, params))
    if not maker.IsDone():
        raise ValueError("failed to build an ellipse edge")
    return [maker.Edge()]


def ellipse_perimeter(params: dict) -> float:
    """楕円の周長[mm]。閉じた式が無いので OCCT に辺の長さを測らせる(許容差の罠は `brep_geometry.edge_length`)。"""
    return _brep_geometry.edge_length(_edges_ellipse(gp_Ax3(), params)[0])


def _edges_arc(ax3: "gp_Ax3", params: dict) -> List[Any]:
    center = _brep_planar._to_pnt(ax3, float(params["cx"]), float(params["cy"]))
    radius = float(params["radius"])
    if radius <= 0:
        raise ValueError(f"arc radius must be positive, got {radius}")
    start_deg = float(params["start_deg"])
    end_deg = float(params["end_deg"])
    sweep_deg = (end_deg - start_deg) % 360.0
    start_rad = math.radians(start_deg)
    end_rad = start_rad + math.radians(sweep_deg)
    maker = BRepBuilderAPI_MakeEdge(gp_Circ(_curve_axis(ax3, center), radius), start_rad, end_rad)
    if not maker.IsDone():
        raise ValueError("failed to build an arc edge")
    return [maker.Edge()]


#: 3次ベジエの `params` のキー(**始点・制御点1・制御点2・終点の順**)。**この並びが唯一の正**で、
#: `sketch.BEZIER_KEYS` / `sketch._bezier_points` / `sketch` の表の `points` はここから導く。
BEZIER_POINT_KEYS = (("x0", "y0"), ("cx1", "cy1"), ("cx2", "cy2"), ("x1", "y1"))


def _edges_bezier(ax3: "gp_Ax3", params: dict) -> List[Any]:
    """3次ベジエを**厳密に**1本の辺にする(折れ線へ落とさない)。

    折れ線化した輪郭を押し出すと側面が線分の数だけ平面に割れる(実測: 制御点2本ぶんの形で
    面数4に対し130)ので、`Geom_BezierCurve` へ渡す。
    """
    points = TColgp_Array1OfPnt(1, 4)
    for index, (key_x, key_y) in enumerate(BEZIER_POINT_KEYS, start=1):
        points.SetValue(
            index, _brep_planar._to_pnt(ax3, float(params[key_x]), float(params[key_y]))
        )
    maker = BRepBuilderAPI_MakeEdge(Geom_BezierCurve(points))
    if not maker.IsDone():
        raise ValueError("failed to build a bezier edge")
    return [maker.Edge()]


def rectangle_angle(params: dict) -> float:
    """長方形の傾き(度・反時計回り)。**`angle` キーが無ければ 0**。

    `angle` を持たない時代に保存された操作ログの `add_rectangle` はこのキーを書いていない
    (`FORMAT_VERSION` は上げていない)。
    """
    return float(params.get("angle", 0.0))


def rectangle_corners(params: dict) -> List[Tuple[float, float]]:
    """長方形の4隅を、基準の角 `(x, y)` から反時計回りに返す。

    基準の角から `angle` 度だけ回した局所軸に沿って `width`(第1軸)と `height`(第2軸)を
    測る。**`web/src/entityKinds.ts` の rectangle の `toPoints` / `snap` と同じ規則で
    なければならない** —— ここがずれると、ブラウザの幽霊と確定した形が別の場所に出る。
    """
    x = float(params["x"])
    y = float(params["y"])
    width = float(params["width"])
    height = float(params["height"])
    radians = math.radians(rectangle_angle(params))
    cos_a = math.cos(radians)
    sin_a = math.sin(radians)
    return [
        (x + ox * cos_a - oy * sin_a, y + ox * sin_a + oy * cos_a)
        for ox, oy in ((0.0, 0.0), (width, 0.0), (width, height), (0.0, height))
    ]


def rectangle_center(params: dict) -> Tuple[float, float]:
    """長方形の中心(対角の2隅の中点)。"""
    corners = rectangle_corners(params)
    return ((corners[0][0] + corners[2][0]) / 2, (corners[0][1] + corners[2][1]) / 2)


def rectangle_corner_from_center(
    center: Tuple[float, float], width: float, height: float, angle: float
) -> Tuple[float, float]:
    """中心 `center`・傾き `angle`(度・中心まわり)の長方形の基準の角。`web/src/entityKinds.ts` の
    `rectangleCornerFromCenter` と同じ規則でなければならない。"""
    half = rectangle_center({"x": 0.0, "y": 0.0, "width": width, "height": height, "angle": angle})
    return (center[0] - half[0], center[1] - half[1])


def _edges_rectangle(ax3: "gp_Ax3", params: dict) -> List[Any]:
    corners = [_brep_planar._to_pnt(ax3, u, v) for u, v in rectangle_corners(params)]
    edges = []
    for index in range(4):
        maker = BRepBuilderAPI_MakeEdge(corners[index], corners[(index + 1) % 4])
        if not maker.IsDone():
            raise ValueError("failed to build a rectangle edge")
        edges.append(maker.Edge())
    return edges


def _bbox_point(params: dict) -> Tuple[float, float, float, float]:
    cx, cy = float(params["cx"]), float(params["cy"])
    return (cx, cx, cy, cy)


def _bbox_line(params: dict) -> Tuple[float, float, float, float]:
    x0, y0, x1, y1 = float(params["x0"]), float(params["y0"]), float(params["x1"]), float(params["y1"])
    return (min(x0, x1), max(x0, x1), min(y0, y1), max(y0, y1))


def _bbox_around(cx: float, cy: float, half_u: float, half_v: float) -> Tuple[float, float, float, float]:
    return (cx - half_u, cx + half_u, cy - half_v, cy + half_v)


def _bbox_circle(params: dict) -> Tuple[float, float, float, float]:
    radius = float(params["diameter"]) / 2.0
    return _bbox_around(float(params["cx"]), float(params["cy"]), radius, radius)


def _bbox_ellipse(params: dict) -> Tuple[float, float, float, float]:
    a = float(params["width"]) / 2.0
    b = float(params["height"]) / 2.0
    radians = math.radians(float(params["angle"]))
    cos_a, sin_a = math.cos(radians), math.sin(radians)
    return _bbox_around(
        float(params["cx"]),
        float(params["cy"]),
        math.hypot(a * cos_a, b * sin_a),
        math.hypot(a * sin_a, b * cos_a),
    )


def _bbox_arc(params: dict) -> Tuple[float, float, float, float]:
    # 円全体の外接箱で囲む。図形の範囲に狭めない(理由は `_entities_bbox_2d`。範囲は `_extent_arc`)。
    radius = float(params["radius"])
    return _bbox_around(float(params["cx"]), float(params["cy"]), radius, radius)


def _extent_arc(params: dict) -> Tuple[float, float, float, float]:
    """端点と、掃く範囲に入る軸方向の極(0°・90°・180°・270°)で囲む(向きと掃引は `_edges_arc` と同じ)。"""
    cx, cy, radius = float(params["cx"]), float(params["cy"]), float(params["radius"])
    start_deg = float(params["start_deg"])
    sweep_deg = (float(params["end_deg"]) - start_deg) % 360.0
    angles = [start_deg, start_deg + sweep_deg]
    angles.extend(axis for axis in (0.0, 90.0, 180.0, 270.0) if (axis - start_deg) % 360.0 <= sweep_deg)
    us = [cx + radius * math.cos(math.radians(angle)) for angle in angles]
    vs = [cy + radius * math.sin(math.radians(angle)) for angle in angles]
    return (min(us), max(us), min(vs), max(vs))


def _bezier_extent_1d(p0: float, p1: float, p2: float, p3: float) -> Tuple[float, float]:
    """3次ベジエの1軸の値域。端点と、導関数(2次式)の根のうち 0<t<1 にあるもの。"""
    d0, d1, d2 = p1 - p0, p2 - p1, p3 - p2
    a, b, c = d0 - 2.0 * d1 + d2, 2.0 * (d1 - d0), d0
    roots: List[float] = []
    if a == 0.0:
        if b != 0.0:
            roots.append(-c / b)
    else:
        discriminant = b * b - 4.0 * a * c
        if discriminant >= 0.0:
            q = -0.5 * (b + math.copysign(math.sqrt(discriminant), b))
            roots.append(q / a)
            if q != 0.0:
                roots.append(c / q)
    values = [p0, p3]
    for t in roots:
        if 0.0 < t < 1.0:
            s = 1.0 - t
            values.append(s * s * s * p0 + 3.0 * s * s * t * p1 + 3.0 * s * t * t * p2 + t * t * t * p3)
    return min(values), max(values)


def _bbox_bezier(params: dict) -> Tuple[float, float, float, float]:
    """制御点の凸包で押さえる(真のbboxより広いことはあっても狭くはない。補助面の大きさにしか使わない。狭めない: `_entities_bbox_2d`)。"""
    xs = [float(params[key_x]) for key_x, _ in BEZIER_POINT_KEYS]
    ys = [float(params[key_y]) for _, key_y in BEZIER_POINT_KEYS]
    return (min(xs), max(xs), min(ys), max(ys))


def _extent_bezier(params: dict) -> Tuple[float, float, float, float]:
    xs = [float(params[key_x]) for key_x, _ in BEZIER_POINT_KEYS]
    ys = [float(params[key_y]) for _, key_y in BEZIER_POINT_KEYS]
    u_min, u_max = _bezier_extent_1d(*xs)
    v_min, v_max = _bezier_extent_1d(*ys)
    return (u_min, u_max, v_min, v_max)


def _bbox_rectangle(params: dict) -> Tuple[float, float, float, float]:
    corners = rectangle_corners(params)
    us = [u for u, _ in corners]
    vs = [v for _, v in corners]
    return (min(us), max(us), min(vs), max(vs))


def _edges_path(ax3: "gp_Ax3", params: dict) -> List[Any]:
    """区間の辺を、区間の順に並べる(区間をばらばらの図形として持つスケッチと同じ辺の並び)。"""
    return [edge for segment in params["segments"] for edge in _entity_edges(ax3, segment)]


def _bbox_path(params: dict) -> Tuple[float, float, float, float]:
    return _entities_bbox_2d(params["segments"])


def _extent_path(params: dict) -> Tuple[float, float, float, float]:
    return entities_extent_2d(params["segments"])


@dataclass(frozen=True)
class _KernelEntityKindOps:
    """図形1種別ぶんのOCP依存演算(辺生成・2D bbox)。

    `duocad/sketch.py` の `EntityKindOps`(純幾何)の姉妹表。import境界(OCPはカーネル層だけ)のため
    1本化できない(docs/DEVELOPMENT.md「モジュールとimport境界」)。
    """

    edges: Callable[["gp_Ax3", dict], List[Any]]
    bbox: Callable[[dict], Tuple[float, float, float, float]]


_KERNEL_ENTITY_KIND_TABLE: Dict[str, _KernelEntityKindOps] = {
    "point": _KernelEntityKindOps(_edges_point, _bbox_point),
    "line": _KernelEntityKindOps(_edges_line, _bbox_line),
    "circle": _KernelEntityKindOps(_edges_circle, _bbox_circle),
    "ellipse": _KernelEntityKindOps(_edges_ellipse, _bbox_ellipse),
    "arc": _KernelEntityKindOps(_edges_arc, _bbox_arc),
    "rectangle": _KernelEntityKindOps(_edges_rectangle, _bbox_rectangle),
    "bezier": _KernelEntityKindOps(_edges_bezier, _bbox_bezier),
    "path": _KernelEntityKindOps(_edges_path, _bbox_path),
}


def _kernel_entity_kind_ops(kind: str) -> _KernelEntityKindOps:
    """種別ごとのOCP依存演算を引く。表に無い種別は ValueError。"""
    try:
        return _KERNEL_ENTITY_KIND_TABLE[kind]
    except KeyError:
        raise ValueError(f"unknown entity kind: {kind!r}") from None


def _entity_edges(ax3: "gp_Ax3", entity: dict) -> List[Any]:
    return _kernel_entity_kind_ops(entity["kind"]).edges(ax3, entity["params"])


def _entities_bbox_2d(entities: list) -> Tuple[float, float, float, float]:
    """領域検出の補助面に使う 2D バウンディングボックス (u_min, u_max, v_min, v_max)。円弧は円全体、ベジエは制御点まで含む。

    **狭めない**: 実測で、円弧の箱を図形の範囲に狭めると、検出される領域の面積・辺数・頂点数は同じなのに、その面を押し出した
    ボディの辺の数が変わり、保存済みの文書の再生がフィレットの辺番号の範囲外で失敗した(辺 339 を指す文書で 326 本)。
    """
    return _union_bbox_2d(entities, lambda kind: _kernel_entity_kind_ops(kind).bbox)


#: 図形の範囲(`entities_extent_2d`)で、領域検出の箱と測り方が違う種類。
_EXTENT_OVERRIDES: Dict[str, Callable[[dict], Tuple[float, float, float, float]]] = {
    "arc": _extent_arc,
    "bezier": _extent_bezier,
    "path": _extent_path,
}


def entities_extent_2d(entities: list) -> Tuple[float, float, float, float]:
    """図形群(`{"kind", "params"}` の並び)が実際に占める範囲 (u_min, u_max, v_min, v_max)。空なら全部 0。"""
    return _union_bbox_2d(
        entities, lambda kind: _EXTENT_OVERRIDES.get(kind) or _kernel_entity_kind_ops(kind).bbox
    )


def same_curve(left: Sequence[dict], right: Sequence[dict]) -> bool:
    """合同な2つの閉曲線(区間の並び)が、同じ場所に重なっているか。区間の切れ目・並び・向きの違いは見ない。

    区間の数値どうしでは比べられない: 対称な輪を対称の中心で回しても、円弧の端の角度は 3.6e-5 度ずれ、継ぎ目を
    つなぐ 1e-12 mm の線分の場所も変わる(実測)。
    """
    if any(abs(a - b) > SAME_CURVE_TOLERANCE for a, b in zip(entities_extent_2d(left), entities_extent_2d(right))):
        return False
    ax3 = gp_Ax3()
    target = TopoDS_Compound()
    builder = BRep_Builder()
    builder.MakeCompound(target)
    for edge in _drawn_edges(ax3, right):
        builder.Add(target, edge)
    for edge in _drawn_edges(ax3, left):
        curve = BRepAdaptor_Curve(edge)
        first, last = curve.FirstParameter(), curve.LastParameter()
        for index in range(_SAME_CURVE_SAMPLES):
            point = curve.Value(first + (last - first) * index / (_SAME_CURVE_SAMPLES - 1))
            distance = BRepExtrema_DistShapeShape(BRepBuilderAPI_MakeVertex(point).Vertex(), target)
            if not distance.IsDone() or distance.Value() > SAME_CURVE_TOLERANCE:
                return False
    return True


def _drawn_edges(ax3: "gp_Ax3", entities: Sequence[dict]) -> Iterator[Any]:
    """点に縮んだ図形を除いた辺(1e-12 mm の線分の辺は曲線を持たず、`BRepAdaptor_Curve` が例外を出す)。"""
    for entity in entities:
        if _entity_length(entity) > _brep_planar._ENVELOPE_TOLERANCE:
            yield from _entity_edges(ax3, entity)


def _union_bbox_2d(
    entities: list, measure_of: Callable[[str], Callable[[dict], Tuple[float, float, float, float]]]
) -> Tuple[float, float, float, float]:
    u_min = float("inf")
    u_max = float("-inf")
    v_min = float("inf")
    v_max = float("-inf")

    for entity in entities:
        eu_min, eu_max, ev_min, ev_max = measure_of(entity["kind"])(entity["params"])
        u_min = min(u_min, eu_min)
        u_max = max(u_max, eu_max)
        v_min = min(v_min, ev_min)
        v_max = max(v_max, ev_max)

    if u_min == float("inf"):
        return 0.0, 0.0, 0.0, 0.0
    return u_min, u_max, v_min, v_max


def _face_vertices_inside_bbox_2d(
    face: Any,
    ax3: "gp_Ax3",
    u_min: float,
    u_max: float,
    v_min: float,
    v_max: float,
    tol: float,
) -> bool:
    """面の頂点がすべて 2D bbox(+tol) の内側なら True。"""
    shape_map = _brep_topology.indexed_map(TopoDS.Face_s(face), TopAbs_ShapeEnum.TopAbs_VERTEX)
    if shape_map.Extent() < 1:
        return False
    for index in range(1, shape_map.Extent() + 1):
        point = BRep_Tool.Pnt_s(TopoDS.Vertex_s(shape_map.FindKey(index)))
        u, v = _brep_planar._to_uv(ax3, point.X(), point.Y(), point.Z())
        if not (
            u_min - tol <= u <= u_max + tol and v_min - tol <= v <= v_max + tol
        ):
            return False
    return True

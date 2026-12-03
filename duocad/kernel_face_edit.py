"""面の削除と面のオフセットの幾何(OCPを触るカーネル層)。方式・実測・罠は docs/FACE_EDIT.md。

- 削除(`delete_faces`): `BOPAlgo_RemoveFeatures`。消した面の周りの面を、それぞれ自分の曲面のまま延ばして閉じ直す。
  OCCT が延ばせない曲面(押し出し・回転・オフセット)の隣は、消す間だけ同じ形の B-spline の面に置き換え、消した後に元の曲面へ戻す。
- オフセット(`offset_faces`): `BRepOffset_MakeOffset` を全体0・選んだ面だけ距離 d で。選んだ面に接線でつながる
  一定半径の丸めは、外して(削除と同じ仕組み)、尖った形で動かし、同じ半径で丸め直す(丸めが付いてくる)。
  端の壁の外面と内面を一緒に選んだときは、端ごと引き伸ばす(`kernel_face_stretch`)。

**OCCT の成功を信じない**: どちらも、閉じられない形や意図と違う形を、例外も `BRepCheck` 落ちも無く返す。結果を面ごとに
元の面と照らし合わせる関門を通ったときだけ返し、通らなければ `ValueError`(文書には何も触らない)。

計算は常駐の子プロセス(`kernel_worker`)で行い、`compute` は子の中で呼ばれる。依存は kernel_face_edit → kernel の一方向。
戻り値の規律は kernel と同じ(`"shape"` 以外は JSON 化できる素の値)。
"""
from __future__ import annotations

import math
import time
from typing import Any, Iterator, List, Optional, Sequence, Tuple

from OCP.BOPAlgo import BOPAlgo_RemoveFeatures
from OCP.BRepAlgoAPI import BRepAlgoAPI_Section
from OCP.BRep import BRep_Builder, BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy, BRepBuilderAPI_MakeSolid
from OCP.BRepCheck import BRepCheck_Shell, BRepCheck_Status
from OCP.BRepClass import BRepClass_FaceClassifier, BRepClass_FaceExplorer
from OCP.BRepFilletAPI import BRepFilletAPI_MakeFillet
from OCP.BRepLib import BRepLib
from OCP.BRepLProp import BRepLProp_SLProps
from OCP.BRepMesh import BRepMesh_IncrementalMesh
from OCP.BRepOffset import BRepOffset_MakeOffset, BRepOffset_Mode
from OCP.BRepTools import BRepTools, BRepTools_ReShape
from OCP.Bnd import Bnd_Box
from OCP.BRepBndLib import BRepBndLib
from OCP.ChFi3d import ChFi3d
from OCP.Geom import Geom_OffsetSurface, Geom_RectangularTrimmedSurface
from OCP.GeomAbs import GeomAbs_CurveType, GeomAbs_JoinType, GeomAbs_Shape, GeomAbs_SurfaceType
from OCP.GeomAPI import GeomAPI_ProjectPointOnSurf
from OCP.GeomConvert import GeomConvert, GeomConvert_ApproxSurface
from OCP.GeomLProp import GeomLProp_SLProps
from OCP.gp import gp_Pnt, gp_Pnt2d
from OCP.Message import Message_Gravity
from OCP.Precision import Precision
from OCP.ShapeFix import ShapeFix_Face
from OCP.ShapeUpgrade import ShapeUpgrade_UnifySameDomain
from OCP.TopAbs import TopAbs_Orientation, TopAbs_ShapeEnum, TopAbs_State
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS, TopoDS_Face, TopoDS_Iterator
from OCP.TopTools import TopTools_ListOfShape

from . import kernel, kernel_worker

from . import (
    brep_checks as _brep_checks,
    brep_geometry as _brep_geometry,
    brep_history as _brep_history,
    brep_topology as _brep_topology,
)


VERB_DELETE = "delete_faces"
VERB_OFFSET = "offset_faces"

#: 面積がこれ未満の面を「消えたのに位相に残った面」とみなす[mm²]。置いた値(合成形状で MakeOffset が残した面積0の面を拾う)。
#: 退化直前の細長い面は拾えず、元からある正当な微小面を断りうる。
MIN_FACE_AREA = 1e-6
#: 曲面の定義を比べる許容差[mm]と、向きの許容差(|cos| の 1 からのずれ)。置いた値
LINEAR_TOL = 1e-6
ANGULAR_TOL = 1e-9
#: 「残した面の元の範囲」を確かめる標本点の数
_REGION_SAMPLES = 49
#: `BRepLib::ExtendFace` が延ばさずにそのまま返す曲面(解析曲面でも `Geom_BoundedSurface` でもない。OCCT 7.9.3 の General case)。
#: 消す面の隣にあると RemoveFeatures が隙間を閉じられない(docs/FACE_EDIT.md「OCCT の罠」11)
_UNEXTENDABLE = (
    GeomAbs_SurfaceType.GeomAbs_SurfaceOfExtrusion,
    GeomAbs_SurfaceType.GeomAbs_SurfaceOfRevolution,
    GeomAbs_SurfaceType.GeomAbs_OffsetSurface,
)
#: 曲がりの半径を調べる格子の1辺の等間隔の点数(UV の範囲の両端を含む。B-spline の節点の区間ごとの点が加わる)と、最小を詰め直す厳しい標本の数
_CURVATURE_SAMPLES = 33
_CURVATURE_REFINED = 8
#: 解析曲面でない面をずらすとき、`1 + 曲率 × 距離` がこれ未満なら断る。置いた値(詰め直しても届かない局所的な最小の分の余裕)。
#: 0 で尖る: 30×15 の楕円柱(曲がりの半径の最小 7.5)を内へ 7.51 ずらした形は BRepCheck を通った(実測)
_CUSP_MARGIN = 0.01
#: B-spline の丸めを見分けるとき主曲率を見る等間隔の内側の点の数(1方向)と、主曲率から出した曲がりの半径が r から外れてよい差[mm]。
#: 差は置いた値で、これ未満しか半径の変わらない可変半径の丸めは一定半径とみなす。割合でなく差で見るのは、近似のずれが半径によらないから
#: (実測: 楕円柱の縁を半径 0.008〜7 で丸めた面で最大 6.5e-6、割合では r=0.008 で 6.0e-4。歯ブラシ立ての半径 0.4 の丸め 206 面で最大 4.6e-5。
#: 半径が 2.0 から 2.003 へ変わる丸め(断る側)で 1.5e-3)
_BLEND_SAMPLES = 9
_BLEND_RADIUS_TOL = 1e-4
#: 連なりの選択で、丸めの端につながる面を同じ丸めの続き・角の継ぎ面とみなす、曲がりの半径の割合の差。置いた値で、選ぶときにだけ使う
#: (一定半径の保証は `_BLEND_RADIUS_TOL`)。Fusion の STEP の B-spline の丸めは公称 0.5 で 0.468〜0.514、0.2 で 0.185〜0.209
#: (トリムの内側の点でも同じ。実測、docs/FACE_EDIT.md「Fusion の STEP の丸めが消えない」)
_CHAIN_RADIUS_RELATIVE = 0.15
#: 断られた削除の代わりに広げた範囲を探すとき、候補1件を待つ秒数と、探す全体の秒数。置いた値。通った候補は 0.6〜1.7 秒で返った
#: (実測、docs/FACE_EDIT.md「Fusion の STEP の丸めが消えない」)
_WIDER_TIMEOUT_S = 5.0
_WIDER_BUDGET_S = 10.0

_HINT_DELETE = "周りの面を延ばしても閉じない。穴や丸めは、それを作る面(底・段・縁の丸め、つながった丸め)をまとめて選ぶ"
_HINT_COLLAPSE = "消すと残す面が削られる(形がつぶれる)"
_HINT_TOO_FAR = "距離が大きすぎて面が消えるか、形のつながりが変わる"
_HINT_CANNOT_OFFSET = "OCCT がこの距離で面を動かせない。距離の大きさを小さくするか、別の面を動かす(小さくしても、この形では動かす面によらず断ることがある)"
_HINT_TANGENT = "接線でつながる隣の面が丸めでない(円錐・球など)ので、付いてこさせられない"
_HINT_VARIABLE = "接線でつながる隣の面が、一定半径と確かめられない自由曲面か可変半径の丸めなので、付いてこさせられない"
_HINT_NOT_TWO_SUPPORTS = "接線でつながる隣の丸めが、ちょうど2枚の面に挟まれていない(3枚以上の面に接する・端が行き止まり)ので、付いてこさせられない"
_HINT_CORNER = "丸めの角の球の半径が、つながる丸めの半径と違うので、付いてこさせられない"
_HINT_REMOVED = "丸めを外した形が壊れるか、外すと周りの面が分かれるので、付いてこさせられない"
_HINT_NESTED = "丸めが別の丸めの上に乗る形で、外す・丸め直す順番が決まらないので、付いてこさせられない"
_NESTED_NOTE = "丸めの上に別の丸めが乗る形で、上の小さい丸めから外し、下の丸めから戻す順でも通らなかった"
_HINT_CUSP = "内側へずらす距離が面の曲がりの半径に近いか超えていて、面が折り返す"


class FaceEditError(ValueError):
    """関門で断った。`hint` は利用者向けの言い換え(断り文の末尾に付く)。`nested` は、丸めの上に丸めが乗る形で外す・丸め直すを試して断ったこと。"""

    def __init__(self, cause: str, hint: str = "", *, nested: bool = False):
        super().__init__(cause)
        self.cause = cause
        self.hint = hint
        self.nested = nested


# --------------------------------------------------------------------------------------
# 入口(親プロセス)
# --------------------------------------------------------------------------------------
def delete_faces(shape: Any, face_indices: Sequence[int], *, interactive: bool = True) -> dict:
    """`face_indices`(1始まり)の面を消し、周りの面を延ばして閉じ直した**新しい形状**を返す(計算は子プロセス)。

    `interactive` は画面・MCP からの操作(期限 `kernel_worker.INTERACTIVE_TIMEOUT_S`)。ログの再生は False で期限なし。戻り値:
        {"shape": <TopoDS_Shape>, "provenance": {...}, "volume_after": <結果の体積>}
    """
    indices = _checked_indices(shape, face_indices, VERB_DELETE)
    return kernel.remembered(
        VERB_DELETE,
        (shape,),
        (tuple(indices),),
        lambda: kernel_worker.run(VERB_DELETE, shape, {"faces": indices}, timeout=kernel_worker.time_limit(interactive)),
    )


def offset_faces(
    shape: Any,
    face_indices: Sequence[int],
    distance: float,
    *,
    interactive: bool = True,
    stretch: Optional[bool] = None,
) -> dict:
    """`face_indices` の面を外向き法線へ `distance` だけ動かした**新しい形状**を返す(正で太る。計算は子プロセス)。

    `stretch` は端ごと引き伸ばすか(`kernel_face_stretch`。`distance` は端が外へ出る量)。None は選んだ面から子が決め、
    決めた方を由来の `"stretch"` に載せる(ログの再生は記録した方を渡す)。"""
    indices = _checked_indices(shape, face_indices, VERB_OFFSET)
    value = float(distance)
    if not math.isfinite(value) or value == 0.0:
        raise ValueError(f"{VERB_OFFSET}: distance must be finite and not 0, got {distance!r}")
    def remembered(checked: bool, method: Optional[bool], compute) -> dict:
        return kernel.remembered(VERB_OFFSET, (shape,), (tuple(indices), value, checked, method), compute)

    if not interactive:
        # 交差の検査を通った結果は、検査を掛けない再生にもそのまま使える(確定 → undo → redo で計算し直さない)
        try:
            return remembered(True, stretch, _not_remembered)
        except _NotRemembered:
            pass
    result = remembered(
        interactive,
        stretch,
        lambda: kernel_worker.run(
            VERB_OFFSET,
            shape,
            {"faces": indices, "distance": value, "check_crossing": interactive, "stretch": stretch},
            timeout=kernel_worker.time_limit(interactive),
        ),
    )
    if stretch is None:
        # 決めた方の鍵にも覚える(再生は記録した方を渡すので、ここで覚えないと redo で計算し直す)
        remembered(interactive, bool(result["provenance"].get("stretch")), lambda: result)
    return result


class _NotRemembered(Exception):
    """`kernel.remembered` に覚えが無いことを、計算せずに知るための印(失敗は覚えない)。"""


def _not_remembered() -> dict:
    raise _NotRemembered


def wider_deletion(shape: Any, face_indices: Sequence[int]) -> Optional[List[int]]:
    """断られた面の組を広げて閉じる削除範囲: `deletion_candidates` を順に試し、最初に通った組(昇順)。無ければ None。

    1件 `_WIDER_TIMEOUT_S` 秒・合わせて `_WIDER_BUDGET_S` 秒まで。候補が断られるか時間切れなら次の候補へ進み、それ以外の失敗
    (子の異常・取り消し)は探すのをやめてそのまま投げる。通った結果は `kernel.remembered` に残るので、同じ形でその組を消す確定は
    計算し直さない。
    """
    indices = _checked_indices(shape, face_indices, VERB_DELETE)
    deadline = time.monotonic() + _WIDER_BUDGET_S
    for candidate in deletion_candidates(shape, indices):
        limit = min(_WIDER_TIMEOUT_S, deadline - time.monotonic())
        if limit <= 0:
            break
        try:
            kernel.remembered(
                VERB_DELETE,
                (shape,),
                (tuple(candidate),),
                lambda faces=candidate, seconds=limit: kernel_worker.run(VERB_DELETE, shape, {"faces": faces}, timeout=seconds),
            )
        except (kernel_worker.Refused, kernel_worker.TimedOut):
            continue
        return candidate
    return None


def _checked_indices(shape: Any, face_indices: Sequence[int], verb: str) -> List[int]:
    if shape is None or _brep_topology.is_null(shape):
        raise ValueError(f"{verb}: the body is empty")
    indices = [int(index) for index in face_indices]
    if not indices:
        raise ValueError(f"{verb} requires at least one face")
    if len(set(indices)) != len(indices):
        raise ValueError(f"{verb} got the same face twice: {indices}")
    count = _brep_topology.face_count(shape)
    outside = [index for index in indices if not 1 <= index <= count]
    if outside:
        raise ValueError(f"{verb}: face index out of range: {outside} (1..{count})")
    return indices


# --------------------------------------------------------------------------------------
# 計算(子プロセス)
# --------------------------------------------------------------------------------------
def compute(verb: str, shape: Any, arguments: dict) -> dict:
    """子プロセスの入口。断ったら `ValueError`(文は原因と言い換え)。

    `"volume_after"` は関門で積分した結果の体積で、親の `kernel_worker.run` が戻った形の体積として覚える(積分し直さない)。"""
    from . import kernel_face_stretch

    indices = [int(index) for index in arguments["faces"]]
    face_map = _brep_topology._face_map(shape)
    faces = [_brep_topology._face_at(face_map, index) for index in indices]
    try:
        if verb == VERB_DELETE:
            final, table, _ = _delete(shape, faces)
            provenance = {"verb": VERB_DELETE, "faces": indices}
        elif verb == VERB_OFFSET:
            distance = float(arguments["distance"])
            stretch = arguments.get("stretch")
            if stretch is None:
                stretch = kernel_face_stretch.applicable(shape, indices) is not None
            provenance = {"verb": VERB_OFFSET, "faces": indices, "distance": distance}
            if stretch:
                final, table = kernel_face_stretch.stretch(shape, indices, distance)
                provenance["stretch"] = True
            else:
                try:
                    final, table, stretched = _offset_or_stretch_the_cap(shape, faces, indices, distance, arguments)
                    if stretched:
                        provenance["stretch"] = True
                except FaceEditError as error:
                    if arguments.get("stretch") is None:
                        wider = kernel_face_stretch.suggestion(shape, indices)
                        if wider:
                            error.hint = f"{error.hint}。{wider}" if error.hint else wider
                    raise
        else:
            raise ValueError(f"unknown face edit {verb!r}")
    except FaceEditError as error:
        message = f"{verb} refused (faces {indices}): {error.cause}"
        raise ValueError(f"{message}: {error.hint}" if error.hint else message) from error
    successors = {str(key): positions for key, positions in table.items()}
    provenance.update(_brep_topology._face_map_projection(successors, _brep_topology._face_map(final).Extent()))
    return {"shape": final, "provenance": provenance, "volume_after": _brep_geometry.volume(final)}


# --------------------------------------------------------------------------------------
# 削除
# --------------------------------------------------------------------------------------
def _delete(shape: Any, faces: List[Any]):
    work, stand_ins = _with_extendable_neighbours(shape, faces)
    result, algo = _remove_features(work, [_in(stand_ins, face) for face in faces])
    history = algo.History()
    before = _brep_topology._face_map(shape)
    removed, images, stood_in, changed = [], {}, [], set()
    for i in range(1, before.Extent() + 1):
        old = TopoDS.Face_s(before.FindKey(i))
        current = _in(stand_ins, old)
        if any(old.IsSame(face) for face in faces):
            if not history.IsRemoved(current):
                raise FaceEditError(f"face {i} was selected but is not removed", _HINT_DELETE)
            removed.append(i)
            continue
        modified = [TopoDS.Face_s(x) for x in _brep_topology.listed(history.Modified(current))]
        images[i] = modified or ([] if history.IsRemoved(current) else [current])
        replaced = not current.IsSame(old)
        if replaced:
            stood_in.append(i)
        if modified or replaced:
            changed.add(i)
    result = _restore_stand_ins(before, stood_in, result, images)
    _structural_gate(result)
    after = _brep_topology._face_map(result)
    table = {i: [] for i in removed}
    for i, kept_images in images.items():
        positions = _brep_history.positions_in(after, kept_images)
        if not positions:
            raise FaceEditError(f"kept face {i} is lost", _HINT_DELETE)
        table[i] = positions
        if i not in changed:
            continue  # RemoveFeatures が触らなかった面は元の面そのもの(範囲も曲面も同じ)
        old = TopoDS.Face_s(before.FindKey(i))
        kept = [TopoDS.Face_s(after.FindKey(p)) for p in positions]
        if _describe(old) is not None and not all(_lies_on(image, old) for image in kept):
            raise FaceEditError(f"kept face {i} left its own surface", _HINT_DELETE)
        if not _region_kept(old, kept):
            raise FaceEditError(f"kept face {i} lost part of its original region", _HINT_COLLAPSE)
    covered = {p for positions in table.values() for p in positions}
    new = [j for j in range(1, after.Extent() + 1) if j not in covered]
    if new:
        raise FaceEditError(f"faces {new} do not come from any kept face", _HINT_DELETE)
    return result, table, new


def _with_extendable_neighbours(shape: Any, faces: List[Any]):
    """消す面と辺を共有する面(RemoveFeatures が延ばす面)のうち延ばせない曲面(`_UNEXTENDABLE`)の面を、同じ形の B-spline の
    面に置き換えた形と、その置き換えの表。置き換えが要らなければ元の形と空の表。"""
    stand_ins = BRepTools_ReShape()
    edge_faces = _brep_topology._face_edit_edge_faces(shape)
    targets: List[Any] = []
    for face in faces:
        for edge in _brep_topology._face_edit_edges(face):
            for neighbour in _brep_topology.listed(edge_faces.FindFromKey(edge)):
                neighbour = TopoDS.Face_s(neighbour)
                if BRepAdaptor_Surface(neighbour).GetType() in _UNEXTENDABLE and not any(
                    neighbour.IsSame(other) for other in (*faces, *targets)
                ):
                    targets.append(neighbour)
    if not targets:
        return shape, stand_ins
    for face in targets:
        stand_in = _laid_on(face, *_as_bspline(face))
        if not _brep_checks.is_valid(stand_in):
            raise FaceEditError("a neighbouring face could not be rewritten as a B-spline", _HINT_DELETE)
        stand_ins.Replace(face, stand_in)
    return stand_ins.Apply(shape), stand_ins


def _restore_stand_ins(before: Any, stood_in: List[int], result: Any, images: dict) -> Any:
    """置き換えた面(`before` の添字 `stood_in`)の像を元の面の曲面の上に張り直した形(`images` の像も張り直した面へ差し替える)。
    像が元の曲面から外れていれば断る。"""
    if not stood_in:
        return result
    back = BRepTools_ReShape()
    for i in stood_in:
        # 張り替えた B-spline と同じく矩形トリムを外した曲面へ戻す(像はトリムの外へ延びている)
        surface, location = _untrimmed_surface(TopoDS.Face_s(before.FindKey(i)))
        in_world = surface if location.IsIdentity() else surface.Transformed(location.Transformation())
        for image in images[i]:
            if not _points_lie_on(image, in_world):
                raise FaceEditError(f"kept face {i} left its own surface", _HINT_DELETE)
            back.Replace(image, _laid_on(image, surface, location))
    restored = back.Apply(result)
    for i in stood_in:
        images[i] = [_in(back, image) for image in images[i]]
    # B-spline の面に張った 2D 曲線は、元の形と共有する辺にも書き込まれている
    BRepTools.RemoveUnusedPCurves_s(restored)
    return restored


def _in(reshape: Any, face: Any) -> Any:
    return TopoDS.Face_s(reshape.Value(face))


def _untrimmed_surface(face: Any):
    """面の曲面から矩形トリムを外したもの(オフセット面は基底のトリムも外す)と、その世界座標での置き場所。"""
    location = TopLoc_Location()
    return _without_trims(BRep_Tool.Surface_s(face, location)), location


def _without_trims(surface: Any) -> Any:
    if isinstance(surface, Geom_RectangularTrimmedSurface):
        return _without_trims(surface.BasisSurface())
    if isinstance(surface, Geom_OffsetSurface) and isinstance(surface.BasisSurface(), Geom_RectangularTrimmedSurface):
        return Geom_OffsetSurface(_without_trims(surface.BasisSurface()), surface.Offset())
    return surface


def _as_bspline(face: Any):
    """面の曲面を B-spline にしたものと、その世界座標での置き場所。曲面の定義域で切り、無限に延びる向き(押し出しの向き)だけ面の範囲で切る。

    ExtendFace は B-spline を定義域の外へ両端から接線の向きへ外挿で延ばし、閉じた向きは延ばさない。周期の向きは一周で切って
    閉じたままにし、面が一周を覆わなくても周方向へは延ばさない(半周の回転面の端の丸めは断る)。周方向を開くと、面の範囲で
    切れば外挿が元の曲面から外れ、広げて切れば延びた両端どうしが交わって重なった2枚の面を関門をすり抜けて返した。
    有限の向きを面の範囲で切っても外挿が元の曲面からずれた(どれも実測)。"""
    surface, location = _untrimmed_surface(face)
    own, used = surface.Bounds(), BRepTools.UVBounds_s(face)
    trimmed = Geom_RectangularTrimmedSurface(
        surface, *[used[k] if Precision.IsInfinite_s(own[k]) else own[k] for k in range(4)]
    )
    if not isinstance(surface, Geom_OffsetSurface):
        return GeomConvert.SurfaceToBSplineSurface_s(trimmed), location
    # GeomConvert はオフセット面を許容差を選べない近似で変換し、楕円柱の殻の内壁で 2.5e-6 mm ずれた(LINEAR_TOL を超え、
    # 戻すときに断る)。許容差を指定すると 1e-7 に対して 7e-9・3 ms(実測)
    approximation = GeomConvert_ApproxSurface(
        trimmed, Precision.Confusion_s(), GeomAbs_Shape.GeomAbs_C1, GeomAbs_Shape.GeomAbs_C1, 9, 9, 1000, 0
    )
    if not approximation.HasResult() or approximation.MaxError() > Precision.Confusion_s():
        raise FaceEditError("a neighbouring offset face could not be rewritten as a B-spline", _HINT_DELETE)
    return approximation.Surface(), location


def _laid_on(face: Any, surface: Any, location: Any) -> Any:
    """`face` と同じ輪郭(同じ辺)を、`location` に置いた `surface` の上に張った面。辺の 2D 曲線は `ShapeFix_Face` が作る。

    1辺ずつ射影して付け直すと、継ぎ目の辺が分かれた側壁で輪が 2D で閉じず、面の向きが決まらなくなった(楕円筒で実測)。
    `ShapeFix_Face` は輪郭が曲面に乗らなくても辺の許容差を広げて通す(延びた器の壁を矩形トリムの狭い曲面へ戻すと 1.16 mm まで
    広げ、BRepCheck も関門も通って体積が 1.7 % 違った)。正しい形では張り替えでも戻しでも許容差は増えなかったので、増えたら断る(実測)。"""
    edges = _brep_topology._face_edit_edges(face)
    tolerances = [BRep_Tool.Tolerance_s(edge) for edge in edges]
    laid = TopoDS_Face()
    builder = BRep_Builder()
    builder.MakeFace(laid, surface, face.Location().Inverted().Multiplied(location), BRep_Tool.Tolerance_s(face))
    wires = TopoDS_Iterator(face, False, False)
    while wires.More():
        builder.Add(laid, wires.Value())
        wires.Next()
    laid.Location(face.Location())
    laid.Orientation(face.Orientation())
    fix = ShapeFix_Face(laid)
    fix.Perform()
    laid = TopoDS.Face_s(fix.Face())
    for edge in _brep_topology._face_edit_edges(laid):
        before = next((t for e, t in zip(edges, tolerances) if e.IsSame(edge)), 0.0)
        if BRep_Tool.Tolerance_s(edge) > before + LINEAR_TOL:
            raise FaceEditError("an edge does not lie on the surface its face was laid on", _HINT_DELETE)
    return laid


def _remove_features(shape: Any, faces: List[Any]):
    """`BRepAlgoAPI_Defeaturing` の中身を直接使う(OCP の `BRepAlgoAPI_Defeaturing` は警告の問い合わせ口を出していない)。

    **閉じられない面は例外にも失敗にもならず、警告だけ出して元の形(か一部だけ消した形)を返す**(箱の上面で実測)。警告も失敗にする。
    """
    algo = BOPAlgo_RemoveFeatures()
    algo.SetShape(shape)
    to_remove = TopTools_ListOfShape()
    for face in faces:
        to_remove.Append(face)
    algo.AddFacesToRemove(to_remove)
    # 並列でも結果は BinTools のバイト列まで直列と同じで、歯ブラシ立ての丸め8枚が 8.0 → 約 4 s(実測。docs/FACE_EDIT.md)
    algo.SetRunParallel(True)
    algo.SetToFillHistory(True)
    algo.Perform()
    if algo.HasErrors():
        raise FaceEditError("RemoveFeatures failed: " + ", ".join(_alerts(algo, Message_Gravity.Message_Fail)), _HINT_DELETE)
    warnings = _alerts(algo, Message_Gravity.Message_Warning)
    if warnings:
        raise FaceEditError("RemoveFeatures warned: " + ", ".join(warnings), _HINT_DELETE)
    result = algo.Shape()
    if result is None or _brep_topology.is_null(result):
        raise FaceEditError("RemoveFeatures returned an empty shape", _HINT_DELETE)
    return result, algo


def _alerts(algo: Any, gravity: Any) -> List[str]:
    return [alert.GetMessageKey() for alert in algo.GetReport().GetAlerts(gravity)]


def _region_kept(old: Any, images: List[Any]) -> bool:
    """残した面の元の範囲(内部の標本点)が、どれかの像の面の上に残っているか。

    初版の削除は「残す面を延ばすだけで削らない」閉じ方に限る。標本点で確かめるだけで、面全体が残ることの証明ではない
    (標本の間の細い欠けは見逃し、残す面を正当に削る閉じ方は断る)。これが無いと、フィレット1辺の箱の下面と奥面を消したとき
    OCCT が警告なしに返す 214.6 mm³ の破片(元 23785 mm³)を、ほかの検査が全部通した。
    """
    tests = [_point_on_face(image) for image in images]
    for point in _interior_points(old, _REGION_SAMPLES):
        if not any(test(point) for test in tests):
            return False
    return True


def _point_on_face(face: Any):
    """点 `(x, y, z)` が `face` の上(曲面から `LINEAR_TOL` 以内で、面の内側か境界)にあるかを返す関数。"""
    surface = BRep_Tool.Surface_s(face)
    into_period = _face_period(face)
    classify = _classifier(face)

    def test(point: tuple) -> bool:
        projector = GeomAPI_ProjectPointOnSurf(gp_Pnt(*point), surface)
        if projector.NbPoints() == 0 or projector.LowerDistance() > LINEAR_TOL:
            return False
        return classify(*into_period(*projector.LowerDistanceParameters())) in (TopAbs_State.TopAbs_IN, TopAbs_State.TopAbs_ON)

    return test


# --------------------------------------------------------------------------------------
# オフセット
# --------------------------------------------------------------------------------------
def _offset_or_stretch_the_cap(shape: Any, faces: List[Any], indices: List[int], distance: float, arguments: dict):
    """丸めを付いてこさせて動かす。丸めの上に丸めが乗る形で断られ、選んだ面が端面で先に端に付いた面だけがあるなら
    (`kernel_face_stretch.capped`)、端ごと引き伸ばして動かす(どちらも関門を通った結果だけを返す。引き伸ばしも断れば元の断りを投げる)。
    戻り値は (形, 対応表, 引き伸ばしか)。

    外す・丸め直すに限るのは、ほかの断り(可変半径・丸めでない接線の隣)は引き伸ばしで作れても、その断りが決めた契約だから。"""
    from . import kernel_face_stretch

    try:
        final, table, regenerated = _offset_following_blends(shape, faces, distance)
    except FaceEditError as refused:
        if refused.nested and arguments.get("stretch") is None and kernel_face_stretch.capped(shape, indices) is not None:
            try:
                final, table = kernel_face_stretch.stretch(shape, indices, distance)
            except FaceEditError:
                pass
            else:
                return final, table, True
        raise refused
    if arguments.get("check_crossing"):
        moved = sorted({position for index in indices for position in table[index]} | set(regenerated))
        _require_no_crossing(final, moved)
    return final, table, False


def _offset_following_blends(shape: Any, faces: List[Any], distance: float):
    edge_faces = _brep_topology._face_edit_edge_faces(shape)
    if any(_blend_signature(face, edge_faces) is not None for face in faces):
        raise FaceEditError(
            "a selected face is a blend", "丸めの面そのものは動かせない。半径を変えるときは、面の削除で丸めを消してから丸め直す"
        )
    for face in faces:
        if _offset_definition(face, distance) is not None:
            continue
        if BRepAdaptor_Surface(face).GetType() not in _UNEXTENDABLE:
            raise FaceEditError(
                f"a selected face is a {_surface_type(face)}",
                "動かせるのは平面・円筒・球・トーラスと、押し出し・回転・オフセットの面だけ(ずらした位置を確かめられない)",
            )
        _require_no_cusp(face, distance)
    blends, supports = _structural_blends(shape, faces)
    if not blends:
        return _offset(shape, faces, distance)
    return _offset_with_blends(shape, faces, distance, blends, supports)


def _require_no_cusp(face: Any, distance: float) -> None:
    """解析曲面でない面を `distance` ずらしても折り返さないこと。面の UV の範囲の格子(B-spline の節点の区間ごとの点を含む)で
    主曲率を見て、厳しい標本の周りで最小を詰める。等間隔の格子だけでは、楕円の先端が格子の間に来ると見逃し(始点を 0.05 ずらした
    楕円の B-spline で実測)、詰め直しを足しても、節点を密に入れて幅 0.006 の区間だけ曲げた尖りを見逃した(sol の指摘で実測)。
    `BRepLProp` の曲率は曲面の法線の側へ曲がると正なので、外向き法線に対しては面の向きで符号を返す(円柱の側面で実測)。"""
    adaptor = BRepAdaptor_Surface(face)
    sign = -1.0 if face.Orientation() == TopAbs_Orientation.TopAbs_REVERSED else 1.0
    u1, u2, v1, v2 = BRepTools.UVBounds_s(face)

    def margin(u: float, v: float) -> float:
        props = BRepLProp_SLProps(adaptor, min(max(u, u1), u2), min(max(v, v1), v2), 2, 1e-7)
        if not props.IsCurvatureDefined():
            return math.inf  # 回転面の極など。周りの標本が見る
        return min(1.0 - sign * curvature * distance for curvature in (props.MaxCurvature(), props.MinCurvature()))

    us, vs = _sample_grid(adaptor, (u1, u2, v1, v2), _CURVATURE_SAMPLES - 1)
    values = {(i, j): margin(u, v) for i, u in enumerate(us) for j, v in enumerate(vs)}
    worst = min(values.values())
    # 格子の局所的な最小から詰める。押し出し面は曲率が片方向に変わらず同じ値が列に並ぶので、行・列の重ならないものを選ぶ
    minima = sorted(
        (value, i, j)
        for (i, j), value in values.items()
        if all(value <= values.get((i + a, j + b), math.inf) for a in (-1, 0, 1) for b in (-1, 0, 1))
    )
    starts, used_i, used_j = [], set(), set()
    for value, i, j in minima:
        if len(starts) == _CURVATURE_REFINED:
            break
        if i in used_i or j in used_j:
            continue
        starts.append((value, i, j))
        used_i.add(i)
        used_j.add(j)
    for value, i, j in starts:
        u, v = us[i], vs[j]
        du = max(us[min(i + 1, len(us) - 1)] - u, u - us[max(i - 1, 0)])
        dv = max(vs[min(j + 1, len(vs) - 1)] - v, v - vs[max(j - 1, 0)])
        while du > (u2 - u1) * 1e-9 or dv > (v2 - v1) * 1e-9:
            candidates = [(margin(u + a * du, v + b * dv), u + a * du, v + b * dv) for a in (-1, 0, 1) for b in (-1, 0, 1)]
            best = min(candidates)
            if best[0] < value:
                value, u, v = best[0], min(max(best[1], u1), u2), min(max(best[2], v1), v2)
            else:
                du, dv = du / 2, dv / 2
        worst = min(worst, value)
    if worst < _CUSP_MARGIN:
        raise FaceEditError(f"the moved face would fold (1 + curvature * distance = {worst:.3g})", _HINT_CUSP)


def _offset(shape: Any, faces: List[Any], distance: float):
    raw, algo = _make_offset(shape, faces, distance)
    result, unwrapped = _without_zero_offsets(_wrap_checked(raw))
    _structural_gate(result, hint=_HINT_TOO_FAR)
    table = _offset_correspondence(shape, faces, distance, result, lambda old: [unwrapped.Value(x) for x in _brep_topology.listed(algo.Generated(old))])
    return result, table, []


def _make_offset(shape: Any, faces: List[Any], distance: float):
    """全体の距離を 0 にして、選んだ面だけ `distance` だけ法線方向へずらす。

    `Intersection=False`(B0)。`True` は OCCT 7.9.3 の説明で未完成とされる。**接線でつながる面(丸めとその先の面)は
    選んでいなくても一緒にずれる**ので、丸めに接する面は `_offset_with_blends` を通す。結果はシェルで返ることがある。
    """
    algo = BRepOffset_MakeOffset()
    algo.Initialize(
        shape, 0.0, 1e-7, BRepOffset_Mode.BRepOffset_Skin, False, False, GeomAbs_JoinType.GeomAbs_Intersection, False, False
    )
    for face in faces:
        algo.SetOffsetOnFace(face, distance)
    algo.MakeOffsetShape()
    if not algo.IsDone():
        raise FaceEditError(f"MakeOffset failed ({algo.Error()})", _HINT_CANNOT_OFFSET)
    result = algo.Shape()
    if result is None or _brep_topology.is_null(result):
        raise FaceEditError("MakeOffset returned an empty shape", _HINT_CANNOT_OFFSET)
    return result, algo


def _wrap_checked(raw: Any) -> Any:
    """MakeOffset の生の結果を1ソリッドにする。**包む前に**、ソリッド1つか閉じたシェル1つだけで、その外に面も辺も無いことを見る
    (シェルを包むと、外に付いた独立の面や辺が後の検査から見えなくなる)。"""
    solids = _brep_topology._face_edit_solids(raw)
    if solids:
        if len(solids) != 1 or _brep_topology._face_edit_count(raw, "face") != _brep_topology._face_edit_count(solids[0], "face") or _brep_topology._face_edit_count(raw, "edge") != _brep_topology._face_edit_count(solids[0], "edge"):
            raise FaceEditError("raw result is not exactly one solid", _HINT_CANNOT_OFFSET)
        return raw
    shells = _brep_topology.subshapes(raw, TopAbs_ShapeEnum.TopAbs_SHELL)
    if len(shells) != 1 or _brep_topology._face_edit_count(raw, "face") != _brep_topology._face_edit_count(shells[0], "face") or _brep_topology._face_edit_count(raw, "edge") != _brep_topology._face_edit_count(shells[0], "edge"):
        raise FaceEditError("raw result is not exactly one shell", _HINT_CANNOT_OFFSET)
    shell = TopoDS.Shell_s(shells[0])
    if BRepCheck_Shell(shell).Closed() != BRepCheck_Status.BRepCheck_NoError:
        raise FaceEditError("raw shell is not closed", _HINT_CANNOT_OFFSET)
    solid = BRepBuilderAPI_MakeSolid(shell).Solid()
    if not BRepLib.OrientClosedSolid_s(solid):
        raise FaceEditError("could not orient the closed shell", _HINT_CANNOT_OFFSET)
    return solid


def _without_zero_offsets(shape: Any):
    """MakeOffset は動かさない面のうち解析曲面でないもの(押し出し面・B-spline の丸め)を、距離0のオフセット面に包んで返す(実測)。
    包んだままだと曲面の種類が変わり、丸めとも見分けられない。元の曲面へ張り直した形と、その置き換えの表。"""
    reshape = BRepTools_ReShape()
    for face in _brep_topology._face_edit_faces(shape):
        location = TopLoc_Location()
        surface = BRep_Tool.Surface_s(face, location)
        if isinstance(surface, Geom_OffsetSurface) and abs(surface.Offset()) < Precision.Confusion_s():
            reshape.Replace(face, _laid_on(face, surface.BasisSurface(), location))
    return reshape.Apply(shape), reshape


def _offset_correspondence(shape: Any, faces: List[Any], distance: float, result: Any, images_of) -> dict:
    """旧面 → 新面が1対1で全部を覆い、各新面が対応元の曲面(選んだ面ならずらした曲面)に乗る。"""
    before, after = _brep_topology._face_map(shape), _brep_topology._face_map(result)
    table = {}
    for i in range(1, before.Extent() + 1):
        old = TopoDS.Face_s(before.FindKey(i))
        positions = _brep_history.positions_in(after, images_of(old))
        if len(positions) != 1:
            raise FaceEditError(f"face {i} maps to {len(positions)} faces (topology changed)", _HINT_TOO_FAR)
        selected = any(old.IsSame(face) for face in faces)
        if not _lies_on(TopoDS.Face_s(after.FindKey(positions[0])), old, distance if selected else 0.0):
            raise FaceEditError(f"face {i} is not where it should be ({'moved' if selected else 'kept'} face)", _HINT_TOO_FAR)
        table[i] = positions
    covered = sorted(p for positions in table.values() for p in positions)
    if len(set(covered)) != len(covered) or len(covered) != after.Extent():
        raise FaceEditError("old and new faces are not one-to-one", _HINT_TOO_FAR)
    _require_volume_follows(shape, result, distance)
    return table


def _require_volume_follows(shape: Any, result: Any, distance: float) -> None:
    change = _brep_geometry.volume(result) - _brep_geometry.volume(shape)
    if change * distance <= 0:
        raise FaceEditError(f"volume moved the wrong way ({change:+.6g} for distance {distance:+g})", _HINT_TOO_FAR)


# --------------------------------------------------------------------------------------
# 丸めが付いてくる(構造で認識した一定半径の丸めだけ)
# --------------------------------------------------------------------------------------
def _structural_blends(shape: Any, faces: List[Any]):
    """選んだ面に接線でつながる丸めの連なり(角の球を含む)と、各丸めの (半径, 支えの面2枚, 丸めの面)。

    丸めの認識は構造で、半径の大小では決めない(意匠の大きな丸めも丸めとして扱う。設計者がフィレットとして作ったことの証明ではない)。
    丸めと認めない接線の隣があれば断る(MakeOffset の接線伝播へは切り替えない)。連なりの丸めが別の連なりの丸めの上に乗っていてもよい
    (段の分け方は `_blend_levels`)。
    """
    edge_faces = _brep_topology._face_edit_edge_faces(shape)
    blends: List[Any] = []
    supports: List[tuple] = []
    frontier, seen = list(faces), list(faces)
    own_supports: dict = {}
    radius_of: dict = {}
    while frontier:
        current = frontier.pop(0)
        for edge in _brep_topology._face_edit_edges(current):
            other = _other_face(edge_faces, edge, current)
            if other is None or any(other.IsSame(s) for s in seen) or not _tangent(edge, current, other):
                continue
            if any(other.IsSame(s) for s in own_supports.get(id(current), ())):
                continue
            kind = _surface_type(other)
            if kind == "sphere" and any(current.IsSame(b) for b in blends):
                current_radius = radius_of.get(id(current))
                if current_radius is None or abs(_describe(other)[2] - current_radius) > LINEAR_TOL:
                    raise FaceEditError("a sphere next to a blend has a different radius", _HINT_CORNER)
                radius_of[id(other)] = current_radius
                seen.append(other)
                blends.append(other)
                frontier.append(other)
                continue
            signature = _blend_signature(other, edge_faces)
            if signature is None:
                if any(current.IsSame(face) for face in faces) or kind != "plane":
                    cause, hint = _tangent_refusal(other, kind, edge_faces)
                    raise FaceEditError(cause, hint)
                continue  # 丸めの反対側の支えの平面(選んでいない)。たどらない
            seen.append(other)
            blends.append(other)
            supports.append((*signature, other))
            own_supports[id(other)] = signature[1:]
            radius_of[id(other)] = signature[0]
            frontier.append(other)
    for sphere in [b for b in blends if _surface_type(b) == "sphere"]:
        radius = _describe(sphere)[2]
        for edge in _brep_topology._face_edit_edges(sphere):
            other = _other_face(edge_faces, edge, sphere)
            if other is None or not any(other.IsSame(b) for b in blends) or _surface_type(other) == "sphere":
                continue
            signature = _blend_signature(other, edge_faces)
            if signature is None or abs(signature[0] - radius) > LINEAR_TOL:
                raise FaceEditError("a sphere next to a blend has a different radius", _HINT_CORNER)
    return blends, supports


def _tangent_refusal(face: Any, kind: str, edge_faces: Any) -> Tuple[str, str]:
    """選んだ面か丸めに接線でつながる面 `face` を丸めと認められない理由(断り文の原因と言い換え)。

    曲面が一定半径の丸めの形(`_blend_radius`)なのに長手の辺が2枚の面に接していなければ、挟む面の数が合わない。B-spline・ベジエは
    一定半径と確かめられなかった(可変半径の丸めか自由曲面。主曲率は半径の変わり目で乱れるので、この2つは見分けない)。
    それ以外(円錐・球など)は丸めとして扱わない。"""
    if _blend_radius(face) is not None:
        return f"a tangent neighbour ({kind}) does not rest on exactly two faces", _HINT_NOT_TWO_SUPPORTS
    if kind in ("bspline", "bezier"):
        return f"a tangent neighbour ({kind}) is not a constant-radius blend", _HINT_VARIABLE
    return f"a tangent neighbour ({kind}) is not a constant-radius blend", _HINT_TANGENT


def blend_chain(shape: Any, face_index: int) -> List[int]:
    """`face_index`(1始まり)の面が丸めなら、辺を共有してつながる丸めの連なり(角の球を含む)と、その端につながる継ぎ面
    (`_end_faces`)の添字を昇順で。丸めでなければその面だけ。

    丸めどうしは接線でなくてよい(箱の上面4辺の丸めは角で折れて会う)。丸めの認識は `_blend_signature` と同じ構造の規則で、
    互いの支えの面へはたどらない。計算は親で行う(位相をたどるだけで、RemoveFeatures を呼ばない)。
    """
    face_map = _brep_topology._face_map(shape)
    edge_faces = _brep_topology._face_edit_edge_faces(shape)
    signature = _signatures(edge_faces)

    def is_corner_sphere(edge: Any, sphere: Any, blend: Any) -> bool:
        return _surface_type(sphere) == "sphere" and _tangent(edge, sphere, blend)

    start = _brep_topology._face_at(face_map, face_index)
    if signature(face_index, start) is None:
        neighbours = [(e, _other_face(edge_faces, e, start)) for e in _brep_topology._face_edit_edges(start)]
        if not any(
            other is not None and signature(face_map.FindIndex(other), other) is not None and is_corner_sphere(e, start, other)
            for e, other in neighbours
        ):
            return [face_index]
    chain, frontier = {face_index: start}, [face_index]
    while frontier:
        index = frontier.pop()
        current = chain[index]
        own = signature(index, current)
        for edge in _brep_topology._face_edit_edges(current):
            other = _other_face(edge_faces, edge, current)
            if other is None:
                continue
            other_index = face_map.FindIndex(other)
            if other_index in chain or (own is not None and any(other.IsSame(s) for s in own[1:])):
                continue
            found = signature(other_index, other)
            if found is not None:
                if any(current.IsSame(s) for s in found[1:]):
                    continue  # 丸めの上に乗った丸め。支えの側から上の丸めへは広げない
            elif own is None or not is_corner_sphere(edge, other, current):
                continue
            chain[other_index] = other
            frontier.append(other_index)
    return sorted({*chain, *_end_faces(face_map, edge_faces, chain, signature)})


def deletion_candidates(shape: Any, face_indices: Sequence[int]) -> Iterator[List[int]]:
    """断られた面の組を広げた削除範囲の候補を、試す順に1つずつ(添字は昇順で、どれも元の組を含み元の組より広い)。位相をたどるだけ。
    最小の範囲を探すのではない(2 が 1 より狭いこともある)。

    1. 丸めの端に接線でつながる面を、半径によらず足す(半径の違う丸めへ移る継ぎ。`_end_faces`)
    2. 組の面に接線でつながる丸めらしい面を足す(B-spline の丸めの区間を1枚だけ選んだときの、続く区間。`_tangent_blends`)
    """
    face_map = _brep_topology._face_map(shape)
    edge_faces = _brep_topology._face_edit_edge_faces(shape)
    signature = _signatures(edge_faces)
    members = {int(index): _brep_topology._face_at(face_map, int(index)) for index in face_indices}
    offered: List[List[int]] = []
    for widen in (
        lambda: _end_faces(face_map, edge_faces, members, signature, any_radius=True),
        lambda: _tangent_blends(face_map, edge_faces, members, signature),
    ):
        candidate = sorted({*members, *widen()})
        if len(candidate) > len(members) and candidate not in offered:
            offered.append(candidate)
            yield candidate


def _signatures(edge_faces: Any):
    """`_blend_signature` を面の添字ごとに覚えて返す関数 `(添字, 面) -> 署名`。"""
    known: dict = {}

    def signature(index: int, face: Any):
        if index not in known:
            known[index] = _blend_signature(face, edge_faces)
        return known[index]

    return signature


def _tangent_blends(face_map: Any, edge_faces: Any, members: dict, signature: Any) -> dict:
    """`members` の面にどれかの辺で接線でつながる、丸めらしい面(添字 → 面)。選択用の半径(`_blend_like_radius`)が分かり、
    `members` の最大の2倍以下の面に限る(支えの壁を拾わない)。丸めの支えの面と、丸めの上に乗った丸めは入れない。"""
    radii = [radius for radius in (_blend_like_radius(face) for face in members.values()) if radius is not None]
    if not radii:
        return {}
    limit = 2.0 * max(radii)
    found: dict = {}
    for index, face in members.items():
        own = signature(index, face)
        for edge in _brep_topology._face_edit_edges(face):
            if BRep_Tool.Degenerated_s(edge):
                continue
            other = _other_face(edge_faces, edge, face)
            if other is None or _surface_type(other) == "plane":
                continue
            other_index = face_map.FindIndex(other)
            if other_index in members or other_index in found or not _tangent(edge, face, other):
                continue
            if own is not None and any(other.IsSame(s) for s in own[1:]):
                continue
            blend = signature(other_index, other)
            if blend is not None and any(face.IsSame(s) for s in blend[1:]):
                continue
            radius = blend[0] if blend is not None else _blend_like_radius(other)
            if radius is not None and radius <= limit:
                found[other_index] = other
    return found


def _end_faces(face_map: Any, edge_faces: Any, members: dict, signature: Any, *, any_radius: bool = False) -> dict:
    """`members`(添字 → 面)の丸めの端の辺(長手でない辺)に接線でつながる、平面でない面(添字 → 面)。Fusion の STEP では
    丸めの曲がり角と、丸めが会う角が B-spline の継ぎ面で、これを残すと周りの面を延ばしても閉じない。

    半径の違う丸め(選択用の半径 `_blend_like_radius` が `_CHAIN_RADIUS_RELATIVE` を超えて違う)は独立した丸めとみなして入れない
    (`any_radius` なら入れる)。選択用の半径が出ない面(曲率がそろわない継ぎ面のほか、判定できない面も)は入れる。丸めの支えの面と、
    一定半径の丸めとして認識できる乗った丸めは入れない(認識できない B-spline の乗った丸めは見分けられない)。足した面からはその先へ
    広げない。長手の辺を接線の辺で決める B-spline の丸め(`_springs`)からは端の辺が無いので、何も足さない。
    """
    found: dict = {}
    for index, face in members.items():
        own = signature(index, face)
        if own is None:
            continue
        springs = [edge for edge, _ in _springs(face, edge_faces)]
        for edge in _brep_topology._face_edit_edges(face):
            if BRep_Tool.Degenerated_s(edge) or any(edge.IsSame(spring) for spring in springs):
                continue
            other = _other_face(edge_faces, edge, face)
            if other is None or _surface_type(other) == "plane" or any(other.IsSame(s) for s in own[1:]):
                continue
            other_index = face_map.FindIndex(other)
            if other_index in members or other_index in found or not _tangent(edge, face, other):
                continue
            blend = signature(other_index, other)
            if blend is not None and any(face.IsSame(s) for s in blend[1:]):
                continue
            if not any_radius:
                radius = blend[0] if blend is not None else _blend_like_radius(other)
                if radius is not None and abs(radius - own[0]) > _CHAIN_RADIUS_RELATIVE * own[0]:
                    continue
            found[other_index] = other
    return found


def _blend_like_radius(face: Any) -> Optional[float]:
    """選ぶときの丸めらしさ: 面の各点の大きい方の主曲率の半径が、その中央値から割合 `_CHAIN_RADIUS_RELATIVE` 以内にそろえば中央値。
    一定半径の保証ではない(それは `_blend_radius`)。円筒・トーラス・球は定義の半径。"""
    definition = _describe(face)
    if definition is not None:
        position = {"cylinder": 3, "torus": 4, "sphere": 2}.get(definition[0])
        return None if position is None else definition[position]
    adaptor = BRepAdaptor_Surface(face)
    if adaptor.GetType() not in (GeomAbs_SurfaceType.GeomAbs_BSplineSurface, GeomAbs_SurfaceType.GeomAbs_BezierSurface):
        return None
    us, vs = _sample_grid(adaptor, BRepTools.UVBounds_s(face), _BLEND_SAMPLES + 1)
    radii = []
    for u in us:
        for v in vs:
            props = BRepLProp_SLProps(adaptor, u, v, 2, 1e-7)
            if props.IsCurvatureDefined():
                curvature = max(abs(props.MaxCurvature()), abs(props.MinCurvature()))
                if curvature <= 1e-9:
                    return None
                radii.append(1.0 / curvature)
    if not radii:
        return None
    radii.sort()
    middle = radii[len(radii) // 2]
    return middle if all(abs(r - middle) <= _CHAIN_RADIUS_RELATIVE * middle for r in radii) else None


def _blend_signature(face: Any, edge_faces: Any):
    """`face` が一定半径の丸めなら (半径, 支えの面2枚)、でなければ None。

    丸め = 一定半径の丸めの曲面(`_blend_radius`)で、**長手の辺**(`_springs`)が、ちょうど2枚の別の面に G1 で接する。
    """
    radius = _blend_radius(face)
    if radius is None:
        return None
    supports: List[Any] = []
    for edge, other in _springs(face, edge_faces):
        if other is None or other.IsSame(face) or not _tangent(edge, face, other):
            return None
        if not any(other.IsSame(s) for s in supports):
            supports.append(other)
    if len(supports) != 2:
        return None
    return radius, supports[0], supports[1]


def _blend_radius(face: Any) -> Optional[float]:
    """一定半径の丸めの曲面なら半径。円筒・トーラスは定義から。B-spline・ベジエは、片方の主曲率の大きさが面全体で同じ 1/r であること
    (半径 r の球が転がった包絡面)から。楕円などの縁を製品のフィレットで丸めると B-spline の面になる。"""
    definition = _describe(face)
    if definition is not None:
        if definition[0] == "cylinder":
            return definition[3]
        if definition[0] == "torus":
            return definition[4]
        return None
    if BRepAdaptor_Surface(face).GetType() not in (GeomAbs_SurfaceType.GeomAbs_BSplineSurface, GeomAbs_SurfaceType.GeomAbs_BezierSurface):
        return None
    adaptor = BRepAdaptor_Surface(face)
    u1, u2, v1, v2 = BRepTools.UVBounds_s(face)
    us, vs = _sample_grid(adaptor, (u1, u2, v1, v2), _BLEND_SAMPLES + 1)
    samples = []
    for u in us:
        for v in vs:
            props = BRepLProp_SLProps(adaptor, u, v, 2, 1e-7)
            if props.IsCurvatureDefined():
                samples.append((abs(props.MaxCurvature()), abs(props.MinCurvature())))
    if not samples:
        return None
    for candidate in (*samples[len(samples) // 2], *samples[0]):
        if candidate <= 1e-9:
            continue
        matched = [min(pair, key=lambda k: abs(k / candidate - 1.0)) for pair in samples]
        if min(matched) <= 0.0:
            continue
        # 照合は返す半径で行う(候補の半径で照らすと、候補から ±1e-4 の標本の平均が候補からずれ、返す半径からは 1e-4 を超えた。sol の指摘)
        radius = len(matched) / sum(matched)
        if all(abs(1.0 / k - radius) < _BLEND_RADIUS_TOL for k in matched):
            return radius
    return None


def _sample_grid(adaptor: Any, bounds: tuple, intervals: int) -> Tuple[List[float], List[float]]:
    """曲率を見る U・V の位置(`_sample_parameters`)。周期の面は、節点を周期ずつずらして面の範囲へ持ってくる
    (節点が 0.05〜6.33 にある面を U の範囲 [2π, 4π] で張ると、ずらさなければ節点の点が1つも入らない。sol の指摘)。"""
    u1, u2, v1, v2 = bounds
    u_knots, v_knots = _knots(adaptor)
    u_period = adaptor.UPeriod() if adaptor.IsUPeriodic() else 0.0
    v_period = adaptor.VPeriod() if adaptor.IsVPeriodic() else 0.0
    return _sample_parameters(u1, u2, intervals, u_knots, u_period), _sample_parameters(v1, v2, intervals, v_knots, v_period)


def _sample_parameters(low: float, high: float, intervals: int, knots: List[float], period: float) -> List[float]:
    """曲率を見る1方向の位置: 範囲を `intervals` 等分する点(両端を含む)と、範囲にかかる節点の区間ごとの端と中点。
    等間隔の点だけでは、端の 3 % で半径が 2.2 から 2 へ変わる可変半径の丸めを一定半径と見誤った(sol の指摘で実測)。"""
    found = {low + (high - low) * i / intervals for i in range(intervals + 1)}
    if period > 0.0 and knots:
        shifts = range(math.floor((low - knots[-1]) / period), math.ceil((high - knots[0]) / period) + 1)
        knots = sorted({knot + n * period for n in shifts for knot in knots})
    for a, b in zip(knots, knots[1:]):
        a, b = max(a, low), min(b, high)
        if a < b:
            found.update((a, (a + b) / 2))
    return sorted(found)


def _knots(adaptor: Any) -> Tuple[List[float], List[float]]:
    """面の U・V の B-spline の節点。押し出し・回転の面は元の曲線の節点が、押し出しは U・回転は V の向きに出る。"""
    kind = adaptor.GetType()
    if kind == GeomAbs_SurfaceType.GeomAbs_BSplineSurface:
        surface = adaptor.BSpline()
        return [surface.UKnot(i) for i in range(1, surface.NbUKnots() + 1)], [surface.VKnot(i) for i in range(1, surface.NbVKnots() + 1)]
    if kind == GeomAbs_SurfaceType.GeomAbs_OffsetSurface:
        return _knots(adaptor.BasisSurface())
    if kind in (GeomAbs_SurfaceType.GeomAbs_SurfaceOfExtrusion, GeomAbs_SurfaceType.GeomAbs_SurfaceOfRevolution):
        curve = adaptor.BasisCurve()
        knots = []
        if curve.GetType() == GeomAbs_CurveType.GeomAbs_BSplineCurve:
            bspline = curve.BSpline()
            knots = [bspline.Knot(i) for i in range(1, bspline.NbKnots() + 1)]
        return (knots, []) if kind == GeomAbs_SurfaceType.GeomAbs_SurfaceOfExtrusion else ([], knots)
    return [], []


def _springs(face: Any, edge_faces: Any) -> List[tuple]:
    """丸めの長手の辺と、その向こうの面(無ければ None)。円筒・トーラスは定義で(軸に平行な直線、同軸の円)、B-spline の丸めは
    接線でつながる別の面との辺で決める(輪になった丸めの継ぎ目と、端で折れて会う面との辺は入らない)。"""
    definition = _describe(face)
    found = []
    for edge in _brep_topology._face_edit_edges(face):
        if BRep_Tool.Degenerated_s(edge):
            continue
        other = _other_face(edge_faces, edge, face)
        if definition is not None:
            if _is_spring_edge(edge, definition):
                found.append((edge, other))
        elif other is not None and _tangent(edge, face, other):
            found.append((edge, other))
    return found


def _blend_levels(shape: Any, blends: List[Any], supports: List[tuple]) -> List[tuple]:
    """連なりの丸めを、乗り方の段ごとの `(その段の丸めの面, その段の (半径, 支え2枚, 丸め))` に分ける。段 0 は連なりの別の丸めの支えに
    なっていない丸め(外側の小さい丸め)、段 k は段 k-1 の丸めのどれかの支えになっている丸め。外すのは段 0 から、丸め直すのは逆から
    (下の大きい丸めが先で、小さい丸めはその新しい面の上に乗る)。角の球は、つながる丸めと同じ段。乗り方が輪なら断る。
    乗っていなければ1段で、連なり全部を一度に外す。"""
    under = [
        [j for j, other in enumerate(supports) if first.IsSame(other[3]) or second.IsSame(other[3])] for _, first, second, _ in supports
    ]
    depth = [0] * len(supports)
    for _ in range(len(supports) + 1):
        changed = False
        for i, below in enumerate(under):
            for j in below:
                if depth[j] <= depth[i]:
                    depth[j], changed = depth[i] + 1, True
        if not changed:
            break
    else:
        raise FaceEditError("blends rest on each other in a loop", _HINT_NESTED, nested=True)
    if not any(depth):
        return [(blends, supports)]
    edge_faces = _brep_topology._face_edit_edge_faces(shape)

    def entry_of(face: Any) -> Optional[int]:
        return next((k for k, entry in enumerate(supports) if entry[3].IsSame(face)), None)

    faces: List[List[Any]] = [[] for _ in range(max(depth) + 1)]
    for blend in blends:
        k = entry_of(blend)
        if k is not None:
            faces[depth[k]].append(blend)
            continue
        around = set()
        for edge in _brep_topology._face_edit_edges(blend):
            other = _other_face(edge_faces, edge, blend)
            if other is not None and (j := entry_of(other)) is not None:
                around.add(depth[j])
        if len(around) > 1:
            raise FaceEditError("a corner sphere joins blends of different levels", _HINT_NESTED)
        faces[around.pop() if around else 0].append(blend)
    return [(group, [entry for entry, d in zip(supports, depth) if d == level]) for level, group in enumerate(faces)]


def _remove_in_turn(shape: Any, groups: List[List[Any]], supports: List[tuple]):
    """`groups`(`shape` の面の組)を順に外した形と、`shape` の面の添字 → 外した形での位置の表(外した面は空)。
    2組目からの面は、前の組を外した形での像(延ばされた面で、1枚)を外す。"""
    original_map = _brep_topology._face_map(shape)
    current, table = shape, None
    for group in groups:
        members = group
        if table is not None:
            current_map = _brep_topology._face_map(current)
            members = []
            for face in group:
                positions = table[original_map.FindIndex(face)]
                if len(positions) != 1:
                    raise FaceEditError("a blend split while removing the blends on it", _HINT_REMOVED)
                members.append(TopoDS.Face_s(current_map.FindKey(positions[0])))
        try:
            current, step, _ = _delete(current, members)
        except FaceEditError as error:
            raise FaceEditError(error.cause, _removal_hint(shape, supports)) from error
        table = step if table is None else {i: [q for p in positions for q in step[p]] for i, positions in table.items()}
    return current, table


def _offset_with_blends(shape: Any, faces: List[Any], distance: float, blends: List[Any], supports: List[tuple]):
    """丸めを外す → 尖った形で動かす → 支えの面の共有辺を元の半径で丸め直す → 半径・接線・対応を確かめる。

    丸めが別の丸めの上に乗っているときは、外すのは上の小さい丸めから、丸め直すのは下の丸めから(`_blend_levels`)。
    由来: 旧丸めは deleted、丸め直した面は new_faces(旧丸めと新丸めを対応させる根拠を持たない)。
    """
    levels = _blend_levels(shape, blends, supports)
    try:
        return _offset_in_levels(shape, faces, distance, blends, supports, levels)
    except FaceEditError as error:
        if len(levels) == 1 or error.nested:
            raise
        raise FaceEditError(error.cause, f"{error.hint}。{_NESTED_NOTE}" if error.hint else _NESTED_NOTE, nested=True) from error


def _offset_in_levels(shape: Any, faces: List[Any], distance: float, blends: List[Any], supports: List[tuple], levels: List[tuple]):
    # 削除と同じ経路で外す(支えが押し出し面などの延ばせない曲面でも閉じ、削除の関門も通る)
    sharp, removal_table = _remove_in_turn(shape, [group for group, _ in levels], supports)
    original_map, removed_map = _brep_topology._face_map(shape), _brep_topology._face_map(sharp)
    # 外した丸めの境目の頂点が支えの辺に残る。同じ半径で丸め直すとその頂点をわずかに跨ぎ、無効な形になる(楕円柱の上縁 r2 を外すと
    # 壁の継ぎ目が z=28 で2本に分かれ、丸め直しの半径 2.00001 で壁の輪郭が UV で閉じなかった。2.0・1.99999 は有効。実測)。辺をつなぐ
    unifier = ShapeUpgrade_UnifySameDomain(sharp, True, False, True)
    unifier.Build()
    _brep_geometry.forget_volume(sharp)
    unified, unify_history = unifier.Shape(), unifier.History()
    _structural_gate(unified, hint=_HINT_REMOVED)

    def through_removal(face: Any) -> Any:
        positions = removal_table[original_map.FindIndex(face)]
        if len(positions) != 1:
            raise FaceEditError("a face split while removing the blends", _HINT_REMOVED)
        removed = TopoDS.Face_s(removed_map.FindKey(positions[0]))
        images = [TopoDS.Face_s(x) for x in _brep_topology.listed(unify_history.Modified(removed))] or [removed]
        if len(images) != 1:
            raise FaceEditError("a face split while joining edges", _HINT_REMOVED)
        return _as_in(unified, images[0])

    sharp = unified

    moved_faces = [through_removal(face) for face in faces]
    raw, offset = _make_offset(sharp, moved_faces, distance)
    moved, unwrapped = _without_zero_offsets(_wrap_checked(raw))
    _structural_gate(moved, hint=_HINT_TOO_FAR)
    sharp_table = _offset_correspondence(
        sharp, moved_faces, distance, moved, lambda old: [unwrapped.Value(x) for x in _brep_topology.listed(offset.Generated(old))]
    )
    sharp_map, moved_map = _brep_topology._face_map(sharp), _brep_topology._face_map(moved)

    def to_moved(face: Any) -> Any:
        return TopoDS.Face_s(moved_map.FindKey(sharp_table[sharp_map.FindIndex(through_removal(face))][0]))

    before = _brep_topology._face_map(shape)
    blend_positions = {before.FindIndex(blend) for blend in blends}
    # 元の面の添字 → 丸め直している途中の形での面(動かした面・残した面と、丸め直し済みの丸め)
    current = {i: to_moved(TopoDS.Face_s(before.FindKey(i))) for i in range(1, before.Extent() + 1) if i not in blend_positions}

    def image_of(face: Any) -> Any:
        found = current.get(before.FindIndex(face))
        if found is None:
            raise FaceEditError("a blend rests on a blend that is not re-blended yet", _HINT_NESTED)
        return found

    stage, regenerated = moved, []
    for _, rests in reversed(levels):
        edge_faces = _brep_topology._face_edit_edge_faces(stage)
        rebuilt = []
        for radius, first, second, _ in rests:
            a, b = image_of(first), image_of(second)
            common = [
                edge
                for edge in _brep_topology._face_edit_edges(a)
                if (other := _other_face(edge_faces, edge, a)) is not None
                and other.IsSame(b)
                and not any(edge.IsSame(e) for e, *_ in rebuilt)
            ]
            if len(common) != 1:
                raise FaceEditError(f"supports of a blend share {len(common)} edges after the move", _HINT_TOO_FAR)
            rebuilt.append((common[0], radius, a, b))
        maker = BRepFilletAPI_MakeFillet(stage)
        for edge, radius, _, _ in rebuilt:
            maker.Add(radius, edge)
        maker.Build()
        if not maker.IsDone():
            raise FaceEditError("re-blending failed", _HINT_TOO_FAR)
        final = maker.Shape()
        _structural_gate(final, hint=_HINT_TOO_FAR)
        final_map = _brep_topology._face_map(final)
        made = _check_reblended(maker, final, final_map, rebuilt)

        def forward(face: Any) -> List[int]:
            return _brep_history.positions_in(final_map, [TopoDS.Face_s(x) for x in _brep_topology.listed(maker.Modified(face))] or [face])

        for i in list(current):
            positions = forward(current[i])
            if len(positions) != 1:
                raise FaceEditError(f"face {i} does not map to exactly one final face", _HINT_TOO_FAR)
            current[i] = TopoDS.Face_s(final_map.FindKey(positions[0]))
        positions = {p for face in regenerated for p in forward(face)} | set(made)
        regenerated = [TopoDS.Face_s(final_map.FindKey(p)) for p in sorted(positions)]
        for (edge, *_), (_, _, _, blend) in zip(rebuilt, rests):
            produced = sorted({final_map.FindIndex(x) for x in _brep_topology.listed(maker.Generated(edge))} - {0})
            if len(produced) == 1:
                current[before.FindIndex(blend)] = TopoDS.Face_s(final_map.FindKey(produced[0]))
        stage = final

    final, final_map = stage, _brep_topology._face_map(stage)
    table = {}
    for i in range(1, before.Extent() + 1):
        if i in blend_positions:
            table[i] = []
            continue
        old = TopoDS.Face_s(before.FindKey(i))
        positions = _brep_history.positions_in(final_map, [current[i]])
        selected = any(old.IsSame(face) for face in faces)
        if not _lies_on(TopoDS.Face_s(final_map.FindKey(positions[0])), old, distance if selected else 0.0):
            raise FaceEditError(f"face {i} is not where it should be after re-blending", _HINT_TOO_FAR)
        table[i] = positions
    regenerated = sorted(final_map.FindIndex(face) for face in regenerated)
    covered = [p for positions in table.values() for p in positions]
    if len(set(covered)) != len(covered):
        raise FaceEditError("two old faces map to the same final face", _HINT_TOO_FAR)
    if set(covered) & set(regenerated):
        raise FaceEditError("a kept face is also counted as re-blended", _HINT_TOO_FAR)
    stray = [j for j in range(1, final_map.Extent() + 1) if j not in covered and j not in regenerated]
    if stray:
        raise FaceEditError(f"faces {stray} come from nowhere", _HINT_TOO_FAR)
    _require_volume_follows(shape, final, distance)
    return final, table, regenerated


def _removal_hint(shape: Any, supports: List[tuple]) -> str:
    """動かす面に付いてくる丸めを外せなかった理由の言い換え。支えの面が平行な平面の組(長穴の側面と、その間の半円)は、外しても周りの面が
    交わらず閉じない(docs/FACE_EDIT.md「Fusion の STEP の丸めが消えない」の未対応)。"""
    face_map = _brep_topology._face_map(shape)
    for _, first, second, _ in supports:
        a, b = _describe(first), _describe(second)
        if a is not None and b is not None and a[0] == b[0] == "plane" and _parallel(a[2], b[2]):
            return (
                f"丸めの両側の面 {face_map.FindIndex(first)} と {face_map.FindIndex(second)} が平行で、丸めを外しても閉じないので、付いてこさせられない。"
                "押し出し元のスケッチがあれば、その寸法で変える"
            )
    return "丸めを外しても周りの面が閉じないので、付いてこさせられない"


def _check_reblended(maker: Any, final: Any, final_map: Any, rebuilt: list) -> List[int]:
    """丸め直した面が、その辺の半径の丸めの曲面(`_blend_radius`)で、長手の辺で支えの面の像の**両方**に G1 で接すること。
    角は辺でなく頂点から生まれる(全辺丸めの上面で実測)ので、頂点から生まれた面は同じ半径の球であること。"""
    final_edge_faces = _brep_topology._face_edit_edge_faces(final)
    regenerated: List[int] = []
    for edge, radius, first, second in rebuilt:
        made = sorted({final_map.FindIndex(x) for x in _brep_topology.listed(maker.Generated(edge))} - {0})
        if not made:
            raise FaceEditError("re-blending produced no face for an edge", _HINT_TOO_FAR)
        support_a = _brep_topology.listed(maker.Modified(first)) or [first]
        support_b = _brep_topology.listed(maker.Modified(second)) or [second]
        for position in made:
            face = TopoDS.Face_s(final_map.FindKey(position))
            made_radius = _blend_radius(face)
            if made_radius is None:
                raise FaceEditError("a re-blended face is not a constant-radius blend", _HINT_TOO_FAR)
            # B-spline の丸めの半径は主曲率から出すので、近似の分だけ定義の照合より緩める
            if abs(made_radius - radius) > _BLEND_RADIUS_TOL:
                raise FaceEditError("a re-blended face has the radius of another blend", _HINT_TOO_FAR)
            touched_a = touched_b = False
            for spring, neighbour in _springs(face, final_edge_faces):
                on_a = neighbour is not None and any(neighbour.IsSame(x) for x in support_a)
                on_b = neighbour is not None and any(neighbour.IsSame(x) for x in support_b)
                if not (on_a or on_b) or not _tangent(spring, face, neighbour):
                    raise FaceEditError("a re-blended face is not tangent to its supports", _HINT_TOO_FAR)
                touched_a, touched_b = touched_a or on_a, touched_b or on_b
            if not (touched_a and touched_b):
                raise FaceEditError("a re-blended face does not rest on both supports", _HINT_TOO_FAR)
        regenerated += made
        for vertex in _brep_topology.subshapes(edge, TopAbs_ShapeEnum.TopAbs_VERTEX):
            for position in sorted({final_map.FindIndex(x) for x in _brep_topology.listed(maker.Generated(vertex))} - {0}):
                definition = _describe(TopoDS.Face_s(final_map.FindKey(position)))
                if definition is None or definition[0] != "sphere" or abs(definition[2] - radius) > LINEAR_TOL:
                    raise FaceEditError("a corner made by re-blending is not a sphere of the blend radius", _HINT_TOO_FAR)
                regenerated.append(position)
    return sorted(set(regenerated))


def _as_in(shape: Any, face: Any) -> Any:
    """`shape` の中での向きのまま `face` を引く(履歴の像は向きを持たず、MakeOffset に渡すと外向きを取り違える)。"""
    for occurrence in _brep_topology.subshapes(shape, TopAbs_ShapeEnum.TopAbs_FACE):
        if occurrence.IsSame(face):
            return TopoDS.Face_s(occurrence)
    raise FaceEditError("a face is not in the shape after removing the blends", _HINT_REMOVED)


# --------------------------------------------------------------------------------------
# 構造の関門(削除・オフセット共通)
# --------------------------------------------------------------------------------------
def _structural_gate(result: Any, *, hint: str = _HINT_DELETE) -> None:
    """結果全体がちょうど1ソリッドで、外に面が無く、壊れておらず、面積0の面を残していない。"""
    solids = _brep_topology._face_edit_solids(result)
    if len(solids) != 1:
        raise FaceEditError(f"result has {len(solids)} solids", hint)
    if _brep_topology._face_edit_count(result, "face") != _brep_topology._face_edit_count(solids[0], "face"):
        raise FaceEditError("result has faces outside its solid", hint)
    if not _brep_checks.is_valid(result):
        raise FaceEditError("result is invalid (BRepCheck)", hint)
    if _brep_checks._face_edit_free_edge_count(result):
        raise FaceEditError("result has free edges", hint)
    if not _brep_geometry.volume(result) > 0:
        raise FaceEditError("result has no volume", hint)
    tiny = [face for face in _brep_topology._face_edit_faces(result) if _brep_geometry._face_edit_face_area(face) < MIN_FACE_AREA]
    if tiny:
        raise FaceEditError(f"{len(tiny)} face(s) vanished but stayed in the shape (area < {MIN_FACE_AREA:g})", hint)


def _require_no_crossing(result: Any, moved: List[int]) -> None:
    """動かした面(結果の位置 `moved`)とその隣の面が、辺を共有しない別の面を突き抜けていないこと。止まり穴の底を反対側の面より先へ
    動かすと、壁が向こうの面を貫いた形が BRepCheck も体積・対応の関門も通る(`BRepAlgoAPI_Check` だけが落とす)。形全体の自己干渉
    検査は大きいボディで期限(20 秒)を超えるので、動いた面の側だけを箱で絞って面の対ごとに交線を求める。
    """
    faces_map = _brep_topology._face_map(result)
    faces = [TopoDS.Face_s(faces_map.FindKey(i)) for i in range(1, faces_map.Extent() + 1)]
    edge_faces = _brep_topology._face_edit_edge_faces(result)

    def sharing_an_edge(position: int) -> set:
        found = set()
        for edge in _brep_topology._face_edit_edges(faces[position - 1]):
            index = edge_faces.FindIndex(edge)
            if index:
                found.update(faces_map.FindIndex(other) for other in _brep_topology.listed(edge_faces.FindFromIndex(index)))
        return found

    near = set(moved).union(*(sharing_an_edge(position) for position in moved))
    boxes = {}

    def box_of(position: int) -> Bnd_Box:
        if position not in boxes:
            boxes[position] = Bnd_Box()
            BRepBndLib.Add_s(faces[position - 1], boxes[position])
        return boxes[position]

    for a in sorted(near):
        joined = sharing_an_edge(a)
        for b in range(1, len(faces) + 1):
            if b in joined or (b in near and b <= a) or box_of(a).IsOut(box_of(b)):
                continue
            section = BRepAlgoAPI_Section(faces[a - 1], faces[b - 1], False)
            section.Build()
            if section.IsDone() and _brep_topology.subshapes(section.Shape(), TopAbs_ShapeEnum.TopAbs_EDGE):
                raise FaceEditError(
                    f"faces {a} and {b} cross without sharing an edge (the moved faces pass through a face)",
                    f"動かすと面 {a} と面 {b} が辺でつながらないまま交わり、形が壊れる。距離の大きさを小さくして、反対側の面に届かない範囲にする",
                )


# --------------------------------------------------------------------------------------
# 曲面の定義の比較
# --------------------------------------------------------------------------------------
def _describe(face: Any):
    """解析曲面の定義(世界座標)。自由曲面は None。"""
    adaptor = BRepAdaptor_Surface(face)
    kind = adaptor.GetType()
    if kind == GeomAbs_SurfaceType.GeomAbs_Plane:
        plane = adaptor.Plane()
        return ("plane", _vec(plane.Location()), _vec(plane.Axis().Direction()))
    if kind == GeomAbs_SurfaceType.GeomAbs_Cylinder:
        cylinder = adaptor.Cylinder()
        return ("cylinder", *_axis(cylinder.Axis()), cylinder.Radius())
    if kind == GeomAbs_SurfaceType.GeomAbs_Cone:
        cone = adaptor.Cone()
        return ("cone", _vec(cone.Apex()), _vec(cone.Axis().Direction()), cone.SemiAngle())
    if kind == GeomAbs_SurfaceType.GeomAbs_Sphere:
        sphere = adaptor.Sphere()
        return ("sphere", _vec(sphere.Location()), sphere.Radius())
    if kind == GeomAbs_SurfaceType.GeomAbs_Torus:
        torus = adaptor.Torus()
        return ("torus", *_axis(torus.Axis()), torus.MajorRadius(), torus.MinorRadius())
    return None


def _same_surface(a: Optional[tuple], b: Optional[tuple]) -> bool:
    if a is None or b is None or a[0] != b[0]:
        return False
    kind = a[0]
    if kind == "plane":
        return _parallel(a[2], b[2]) and abs(_dot(_sub(b[1], a[1]), a[2])) < LINEAR_TOL
    if kind == "cylinder":
        return _parallel(a[2], b[2]) and _point_line_distance(b[1], a[1], a[2]) < LINEAR_TOL and abs(a[3] - b[3]) < LINEAR_TOL
    if kind == "cone":
        return _parallel(a[2], b[2]) and math.dist(a[1], b[1]) < LINEAR_TOL and abs(abs(a[3]) - abs(b[3])) < ANGULAR_TOL
    if kind == "sphere":
        return math.dist(a[1], b[1]) < LINEAR_TOL and abs(a[2] - b[2]) < LINEAR_TOL
    if kind == "torus":
        return (
            _parallel(a[2], b[2])
            and math.dist(a[1], b[1]) < LINEAR_TOL
            and abs(a[3] - b[3]) < LINEAR_TOL
            and abs(a[4] - b[4]) < LINEAR_TOL
        )
    return False


def _offset_definition(face: Any, distance: float) -> Optional[tuple]:
    """外向き法線へ `distance` ずらした曲面の定義。円錐(ずらすと頂点が動く)と自由曲面は None。"""
    definition = _describe(face)
    if definition is None:
        return None
    kind = definition[0]
    if kind == "plane":
        normal = _brep_geometry._face_edit_face_normal(face)
        return ("plane", tuple(definition[1][i] + normal[i] * distance for i in range(3)), definition[2])
    if kind == "cylinder":
        return ("cylinder", definition[1], definition[2], definition[3] + _convexity(face, definition) * distance)
    if kind == "sphere":
        return ("sphere", definition[1], definition[2] + _convexity(face, definition) * distance)
    if kind == "torus":
        return ("torus", definition[1], definition[2], definition[3], definition[4] + _convexity(face, definition) * distance)
    return None


def _convexity(face: Any, definition: tuple) -> float:
    """外向き法線が中心(軸)から離れる向きなら +1(凸。太ると半径が増える)、近づく向きなら −1(穴)。"""
    point = _interior_points(face, 1)[0]
    normal = _brep_geometry._face_edit_face_normal(face)
    kind = definition[0]
    if kind == "sphere":
        radial = _sub(point, definition[1])
    else:
        origin, direction = definition[1], definition[2]
        v = _sub(point, origin)
        along = _dot(v, direction)
        radial = tuple(v[i] - along * direction[i] for i in range(3))
        if kind == "torus":
            length = math.sqrt(_dot(radial, radial)) or 1.0
            ring = tuple(origin[i] + radial[i] / length * definition[3] for i in range(3))
            radial = _sub(point, ring)
    return 1.0 if _dot(radial, normal) > 0 else -1.0


def _lies_on(face: Any, source: Any, distance: float = 0.0) -> bool:
    """`face` が `source`(を `distance` ずらした曲面)に乗っているか。解析曲面は定義の照合、自由曲面は内部の最大9点の射影
    (曲面の同一性の証明ではない)。"""
    expected = _offset_definition(source, distance) if distance else _describe(source)
    if expected is not None:
        return _same_surface(expected, _describe(face))
    if distance:
        return _points_offset_from(face, source, distance)
    return _points_lie_on(face, BRep_Tool.Surface_s(source))


def _points_offset_from(face: Any, source: Any, distance: float) -> bool:
    """`face` の内部の最大9点が、`source` の曲面の最寄りの点から外向き法線へ `distance` の位置(`LINEAR_TOL` 以内)にあるか。
    最寄りの点が足になるのは、ずらしが折り返さないとき(`_require_no_cusp`)。"""
    surface = BRep_Tool.Surface_s(source)
    sign = -1.0 if source.Orientation() == TopAbs_Orientation.TopAbs_REVERSED else 1.0
    for point in _interior_points(face, 9):
        projector = GeomAPI_ProjectPointOnSurf(gp_Pnt(*point), surface)
        if projector.NbPoints() == 0:
            return False
        props = GeomLProp_SLProps(surface, *projector.LowerDistanceParameters(), 1, 1e-7)
        if not props.IsNormalDefined():
            return False
        foot, normal = props.Value(), props.Normal()
        expected = tuple(getattr(foot, a)() + sign * distance * getattr(normal, a)() for a in ("X", "Y", "Z"))
        if math.dist(point, expected) > LINEAR_TOL:
            return False
    return True


def _points_lie_on(face: Any, surface: Any) -> bool:
    """`face` の内部の最大9点が、世界座標の `surface` から `LINEAR_TOL` 以内か。"""
    for point in _interior_points(face, 9):
        projector = GeomAPI_ProjectPointOnSurf(gp_Pnt(*point), surface)
        if projector.NbPoints() == 0 or projector.LowerDistance() > LINEAR_TOL:
            return False
    return True


def _interior_points(face: Any, count: int) -> List[tuple]:
    """面の内側の点を最大 `count` 個、**面全体から均等に間引いて**返す
    (格子の先頭から取ると UV の片側に寄り、段の削除で面の上半分が消えたのを見逃した)。"""
    u1, u2, v1, v2 = BRepTools.UVBounds_s(face)
    adaptor = BRepAdaptor_Surface(face)
    classify = _classifier(face)
    found = []
    steps = max(3, int(math.ceil(math.sqrt(count * 4))))
    for i in range(1, steps):
        for j in range(1, steps):
            u = u1 + (u2 - u1) * i / steps
            v = v1 + (v2 - v1) * j / steps
            if classify(u, v) == TopAbs_State.TopAbs_IN:
                point = adaptor.Value(u, v)
                found.append((point.X(), point.Y(), point.Z()))
    if not found:
        found = _points_from_mesh(face)
    if not found:
        raise FaceEditError("could not find an interior point of a face", "細い帯状の面は確かめられないので断る")
    if len(found) <= count:
        return found
    return [found[round(k * (len(found) - 1) / max(1, count - 1))] for k in range(count)]


def _points_from_mesh(face: Any) -> List[tuple]:
    """細い帯状の面では UV の格子が内側を1点も拾えない(PC ケースの実物で実測)。面の写しを三角形に分け、
    三角形の重心を面の曲面へ射影して、面の内側にあるものを使う(写すのは、三角形分割が面に書き込まれるため)。"""
    copy = TopoDS.Face_s(BRepBuilderAPI_Copy(face).Shape())
    box = Bnd_Box()
    BRepBndLib.Add_s(copy, box)
    xmin, ymin, zmin, xmax, ymax, zmax = box.Get()
    BRepMesh_IncrementalMesh(copy, max(xmax - xmin, ymax - ymin, zmax - zmin, 1e-3) / 50.0, False, 0.2, True)
    location = TopLoc_Location()
    triangulation = BRep_Tool.Triangulation_s(copy, location)
    if triangulation is None:
        return []
    transform = location.Transformation()
    surface = BRep_Tool.Surface_s(face)
    into_period = _face_period(face)
    classify = _classifier(face)
    found = []
    for t in range(1, triangulation.NbTriangles() + 1):
        corners = [triangulation.Node(k).Transformed(transform) for k in triangulation.Triangle(t).Get()]
        centre = gp_Pnt(*(sum(getattr(p, axis)() for p in corners) / 3 for axis in ("X", "Y", "Z")))
        projector = GeomAPI_ProjectPointOnSurf(centre, surface)
        if projector.NbPoints() == 0:
            continue
        if classify(*into_period(*projector.LowerDistanceParameters())) == TopAbs_State.TopAbs_IN:
            point = projector.NearestPoint()
            found.append((point.X(), point.Y(), point.Z()))
    return found


def _face_period(face: Any):
    """`(u, v)` を `face` の UV の範囲の周期へ寄せる関数。周期面では、射影の角度が面の持つ範囲から一周ずれて返ることがある
    (寄せないと面の内側の点を「外」と判定し、実物の STEP の穴・丸めの正しい削除を断った)。"""
    u1, _, v1, _ = BRepTools.UVBounds_s(face)
    adaptor = BRepAdaptor_Surface(face)
    u_period = adaptor.UPeriod() if adaptor.IsUPeriodic() else None
    v_period = adaptor.VPeriod() if adaptor.IsVPeriodic() else None

    def into_period(u: float, v: float):
        if u_period is not None:
            u = u1 + math.fmod(math.fmod(u - u1, u_period) + u_period, u_period)
        if v_period is not None:
            v = v1 + math.fmod(math.fmod(v - v1, v_period) + v_period, v_period)
        return u, v

    return into_period


def _classifier(face: Any):
    """`(u, v)` の `face` に対する位置(`TopAbs_State`。許容差 1e-7)を返す関数。面から作る `BRepClass_FaceClassifier` と同じ判定。

    OCCT 7.9.3 の面から作る分類は、点ごとに探索器を作り直して面の UV の範囲を測り直す(穴 384 個の平面で1点 0.25 ms、
    分類全体の約2割)。探索器に持ち越されるのはその範囲だけで(辺の走査・線の選び直しは点ごとに初めから)、判定は変わらない。"""
    explorer = BRepClass_FaceExplorer(face)

    def classify(u: float, v: float):
        return BRepClass_FaceClassifier(explorer, gp_Pnt2d(u, v), 1e-7).State()

    return classify


# --------------------------------------------------------------------------------------
# 小道具
# --------------------------------------------------------------------------------------
_SURFACE_NAMES = {
    GeomAbs_SurfaceType.GeomAbs_Plane: "plane",
    GeomAbs_SurfaceType.GeomAbs_Cylinder: "cylinder",
    GeomAbs_SurfaceType.GeomAbs_Cone: "cone",
    GeomAbs_SurfaceType.GeomAbs_Sphere: "sphere",
    GeomAbs_SurfaceType.GeomAbs_Torus: "torus",
    GeomAbs_SurfaceType.GeomAbs_BSplineSurface: "bspline",
    GeomAbs_SurfaceType.GeomAbs_BezierSurface: "bezier",
}


def _surface_type(face: Any) -> str:
    return _SURFACE_NAMES.get(BRepAdaptor_Surface(face).GetType(), "other")


def _other_face(edge_faces: Any, edge: Any, face: Any) -> Optional[Any]:
    index = edge_faces.FindIndex(edge)
    if index == 0:
        return None
    others = [TopoDS.Face_s(f) for f in _brep_topology.listed(edge_faces.FindFromIndex(index)) if not f.IsSame(face)]
    return others[0] if len(others) == 1 else None


def _tangent(edge: Any, a: Any, b: Any) -> bool:
    return ChFi3d.IsTangentFaces_s(edge, a, b, GeomAbs_Shape.GeomAbs_G1)


def _is_spring_edge(edge: Any, definition: tuple) -> bool:
    """丸めの長手の辺(円筒なら軸に平行な直線、トーラスなら軸と同軸の円)か。"""
    curve = BRepAdaptor_Curve(edge)
    kind = definition[0]
    if kind == "cylinder" and curve.GetType() == GeomAbs_CurveType.GeomAbs_Line:
        return _parallel(_vec(curve.Line().Direction()), definition[2])
    if kind == "torus" and curve.GetType() == GeomAbs_CurveType.GeomAbs_Circle:
        circle = curve.Circle()
        return _parallel(_vec(circle.Axis().Direction()), definition[2]) and (
            _point_line_distance(_vec(circle.Location()), definition[1], definition[2]) < LINEAR_TOL
        )
    return False


def _vec(d: Any) -> tuple:
    return (d.X(), d.Y(), d.Z())


def _axis(axis: Any) -> tuple:
    return _vec(axis.Location()), _vec(axis.Direction())


def _sub(a: tuple, b: tuple) -> tuple:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _dot(a: tuple, b: tuple) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _parallel(a: tuple, b: tuple) -> bool:
    return abs(abs(_dot(a, b)) - 1.0) < ANGULAR_TOL


def _point_line_distance(point: tuple, origin: tuple, direction: tuple) -> float:
    v = _sub(point, origin)
    along = _dot(v, direction)
    return math.sqrt(max(0.0, _dot(v, v) - along * along))

"""スケッチ。

**座標はスケッチ平面上の2D**(u, v)。基準平面のときは (x, y) / (x, z) / (y, z) に対応する。
`sketch_create` の `plane` は基準平面の名前("XY"/"XZ"/"YZ")か、`face_plane(body_id,
face_index)` が返す既存ソリッドの**平面状の**面への参照(平面でない面は ValueError)。

**verbの戻り値の流儀**: 新しいものを作るverbは新しいIDを返し、既存の形状を変えるverbは `Operation` を返す。
**`import_svg` はどちらでもない**(既存のスケッチへ図形を足すだけなので、戻り値は追加した entity_id のリスト)。

**OCP / build123d を直接importしない**。領域検出の幾何は `duocad.region` 経由で
`duocad.kernel_sketch` が持つ。
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from . import datum, kernel_sketch
from . import naming
from .document import BodyId, Document, new_id, unknown_id_message
from .oplog import Operation, register_verb
from . import selection
from .entry import entry

SketchId = str
EntityId = str
PatternId = str


def new_entity_id(doc: Document) -> EntityId:
    """新しい図形のID。番号は文書全体で1本(スケッチごとではない): スケッチを書き違えた参照は、別の図形を指さずに見つからない。"""
    return new_id(doc, "entity")


BASE_PLANES = ("XY", "XZ", "YZ")

PATTERN_KINDS = ("rectangular", "circular")


def circular_pattern_step(count: int, total_angle: float) -> float:
    """円形反復の刻み角[度]。全周(`total_angle == 360`)は `360/count`、全周未満は端点を含むので
    `total_angle/(count-1)`(全周を `count-1` で割ると最後の複製が最初と重なる)。`count == 1` は0除算を避けて 0。
    画面の幽霊(`web/src/entityKinds.ts`)が同じ規則を持つ。"""
    if count == 1:
        return 0.0
    if total_angle == 360:
        return 360.0 / count
    return total_angle / (count - 1)


# --------------------------------------------------------------------------------------
# 図形種別ごとの純幾何演算(表)
# --------------------------------------------------------------------------------------
# **図形種別ごとに1行**(`EntityKindOps`)。OCPに依存する処理(辺の生成・2D bbox)は import境界のためここに置けず、
# `kernel_sketch.py` に姉妹の表がある。新しい種別を足すときに触るのは「ここ」と「kernel_sketch.py」の各1行と、TS側の
# `entityKinds.ts` の表・`selectionInfoText.ts` の名前(どれも漏れると `tests/test_entity_kind_tables.py` か型検査が落ちる)。
# **表に無い種別は即時 ValueError**(`entity_kind_ops`)。silent defaultは無い。
def _validate_point(params: Dict[str, float]) -> None:
    """点は位置だけを持つので、座標が有限であればよい(有限かは `require_valid_params` が見る)。"""


def _validate_line(params: Dict[str, float]) -> None:
    if (params["x0"], params["y0"]) == (params["x1"], params["y1"]):
        raise ValueError("line endpoints must differ (長さ0の線分は領域を割らない)")


def _validate_circle(params: Dict[str, float]) -> None:
    if not params["diameter"] > 0:
        raise ValueError(f"circle diameter must be positive, got {params['diameter']!r}")


def _validate_ellipse(params: Dict[str, float]) -> None:
    if not (params["width"] > 0 and params["height"] > 0):
        raise ValueError(
            f"ellipse width/height must be positive, got "
            f"{params['width']!r} x {params['height']!r}"
        )


def _validate_rectangle(params: Dict[str, float]) -> None:
    if not (params["width"] > 0 and params["height"] > 0):
        raise ValueError(
            f"rectangle width/height must be positive, got "
            f"{params['width']!r} x {params['height']!r}"
        )


#: 円弧の掃引角の下限[度]。実測した限界ではなく置いた値(実測では 1e-8 度の掃引が全周の円になる)。
#: 0→360 のようにちょうど 360 の倍数の掃引は誤差ではなく全周の指定として通す。
ARC_MIN_SWEEP_DEG = 1e-6


def arc_sweep_is_degenerate(start_deg: float, end_deg: float) -> bool:
    """掃引が 0 ではないのに `ARC_MIN_SWEEP_DEG` 未満(カーネルが全周の円にしてしまう)。360 の倍数ちょうどは含めない。

    引き算の丸め誤差(360 の倍数のつもりが 1e-13 度ほど残る)は全周の指定として通すため、`ulp` 数個ぶんより下も含めない。
    これを通すのは角度の差が 0 でない 360 の倍数のそばのときだけで、差そのものが誤差ほど(0 → 1e-14)なら断る。
    """
    difference = end_deg - start_deg
    sweep = difference % 360.0
    if not 0.0 < sweep < ARC_MIN_SWEEP_DEG:
        return False
    noise = 4.0 * math.ulp(max(360.0, abs(start_deg), abs(end_deg)))
    return abs(difference) < 180.0 or sweep > noise


def _validate_arc(params: Dict[str, float]) -> None:
    if not params["radius"] > 0:
        raise ValueError(f"arc radius must be positive, got {params['radius']!r}")
    if params["start_deg"] == params["end_deg"]:
        raise ValueError("arc start_deg and end_deg must differ (角度0の円弧は辺にならない)")


def require_new_arc_sweep(start_deg: float, end_deg: float) -> None:
    """誤差ほどの掃引を断る。**新しい操作の入口(円弧を足す・角度を書き換える)だけが呼ぶ**。
    `_validate_arc` に入れると、この断りより前に作った文書の再生・取り消し・やり直しが失敗する。
    """
    if arc_sweep_is_degenerate(start_deg, end_deg):
        raise ValueError(
            f"arc sweep must be at least {ARC_MIN_SWEEP_DEG:g} degrees "
            f"(掃引が誤差ほどの円弧は全周の円になる。start_deg={start_deg!r}, end_deg={end_deg!r})"
        )


def _validate_bezier(params: Dict[str, float]) -> None:
    """3次ベジエ。**始点と終点が一致していてよい**(閉じた1本の曲線はSVGに普通にある)。
    弾くのは制御点4つが1点に潰れた場合だけ(長さ0の辺になり以後 `regions()` が毎回失敗する)。
    """
    points = _bezier_points(params)
    if all(point == points[0] for point in points[1:]):
        raise ValueError("bezier control points must not all coincide (長さ0の曲線は辺にならない)")


def _translate_line(params: Dict[str, float], dx: float, dy: float) -> Dict[str, float]:
    return {
        "x0": params["x0"] + dx,
        "y0": params["y0"] + dy,
        "x1": params["x1"] + dx,
        "y1": params["y1"] + dy,
    }


def _translate_cxcy(params: Dict[str, float], dx: float, dy: float) -> Dict[str, float]:
    """中心 `cx`/`cy` だけで位置が決まる種別(点・円・楕円・円弧)の平行移動。"""
    moved = dict(params)
    moved["cx"] = params["cx"] + dx
    moved["cy"] = params["cy"] + dy
    return moved


def _translate_rectangle(params: Dict[str, float], dx: float, dy: float) -> Dict[str, float]:
    moved = dict(params)
    moved["x"] = params["x"] + dx
    moved["y"] = params["y"] + dy
    return moved


def _translate_bezier(params: Dict[str, float], dx: float, dy: float) -> Dict[str, float]:
    return _bezier_params(
        [(px + dx, py + dy) for px, py in _bezier_points(params)]
    )


def rotate_point(x: float, y: float, cx: float, cy: float, angle_deg: float) -> Tuple[float, float]:
    """点 (x, y) を中心 (cx, cy) まわりに angle_deg 度だけ反時計回りに回す。

    **2D回転の式はこの1本だけ**(`EntityKindOps.rotate` も `move_sketch_entities` もここを使う。別に書くと
    円形反復と移動で符号・度/ラジアンが食い違う)。画面側は `web/src/entityKinds.ts` の `rotatePoint`。
    """
    rad = math.radians(angle_deg)
    cos_a = math.cos(rad)
    sin_a = math.sin(rad)
    dx = x - cx
    dy = y - cy
    return (cx + dx * cos_a - dy * sin_a, cy + dx * sin_a + dy * cos_a)


def _rotate_line(
    params: Dict[str, float], cx: float, cy: float, angle_deg: float, rotate_copies: bool
) -> Dict[str, float]:
    if rotate_copies:
        x0, y0 = rotate_point(params["x0"], params["y0"], cx, cy, angle_deg)
        x1, y1 = rotate_point(params["x1"], params["y1"], cx, cy, angle_deg)
        return {"x0": x0, "y0": y0, "x1": x1, "y1": y1}
    mx = (params["x0"] + params["x1"]) / 2.0
    my = (params["y0"] + params["y1"]) / 2.0
    nmx, nmy = rotate_point(mx, my, cx, cy, angle_deg)
    return _translate_line(params, nmx - mx, nmy - my)


def _rotate_circle(
    params: Dict[str, float], cx: float, cy: float, angle_deg: float, rotate_copies: bool
) -> Dict[str, float]:
    nx, ny = rotate_point(params["cx"], params["cy"], cx, cy, angle_deg)
    turned = dict(params)
    turned["cx"] = nx
    turned["cy"] = ny
    return turned


def _rotate_ellipse(
    params: Dict[str, float], cx: float, cy: float, angle_deg: float, rotate_copies: bool
) -> Dict[str, float]:
    """`rotate_copies` が偽なら向きを保って中心だけ回す(長方形と同じ)。"""
    turned = _rotate_circle(params, cx, cy, angle_deg, rotate_copies)
    if rotate_copies:
        turned["angle"] = params["angle"] + angle_deg
    return turned


def _rotate_arc(
    params: Dict[str, float], cx: float, cy: float, angle_deg: float, rotate_copies: bool
) -> Dict[str, float]:
    nx, ny = rotate_point(params["cx"], params["cy"], cx, cy, angle_deg)
    start_deg = params["start_deg"]
    end_deg = params["end_deg"]
    if rotate_copies:
        start_deg = start_deg + angle_deg
        end_deg = end_deg + angle_deg
    return {
        "cx": nx,
        "cy": ny,
        "radius": params["radius"],
        "start_deg": start_deg,
        "end_deg": end_deg,
    }


def _rotate_rectangle(
    params: Dict[str, float], cx: float, cy: float, angle_deg: float, rotate_copies: bool
) -> Dict[str, float]:
    if rotate_copies:
        nx, ny = rotate_point(params["x"], params["y"], cx, cy, angle_deg)
        turned = dict(params)
        turned["x"] = nx
        turned["y"] = ny
        turned["angle"] = kernel_sketch.rectangle_angle(params) + angle_deg
        return turned
    ecx, ecy = _center_rectangle(params)
    ncx, ncy = rotate_point(ecx, ecy, cx, cy, angle_deg)
    return _translate_rectangle(params, ncx - ecx, ncy - ecy)


def _rotate_bezier(
    params: Dict[str, float], cx: float, cy: float, angle_deg: float, rotate_copies: bool
) -> Dict[str, float]:
    """**ベジエはアフィン不変**なので、制御点を回すだけで曲線が厳密に回る。"""
    if rotate_copies:
        rotated = [rotate_point(px, py, cx, cy, angle_deg) for px, py in _bezier_points(params)]
        return _bezier_params(rotated)
    mx, my = _center_bezier(params)
    nmx, nmy = rotate_point(mx, my, cx, cy, angle_deg)
    return _translate_bezier(params, nmx - mx, nmy - my)


def _mirror_point(
    x: float, y: float, ax: float, ay: float, ux: float, uy: float
) -> Tuple[float, float]:
    """点 (x, y) を、点 (ax, ay) を通り単位方向 (ux, uy) の直線に対して鏡映する。"""
    t = (x - ax) * ux + (y - ay) * uy
    foot_x = ax + t * ux
    foot_y = ay + t * uy
    return (2.0 * foot_x - x, 2.0 * foot_y - y)


def _mirror_line(
    params: Dict[str, float], ax: float, ay: float, ux: float, uy: float
) -> Dict[str, float]:
    x0, y0 = _mirror_point(params["x0"], params["y0"], ax, ay, ux, uy)
    x1, y1 = _mirror_point(params["x1"], params["y1"], ax, ay, ux, uy)
    return {"x0": x0, "y0": y0, "x1": x1, "y1": y1}


def _mirror_circle(
    params: Dict[str, float], ax: float, ay: float, ux: float, uy: float
) -> Dict[str, float]:
    cx, cy = _mirror_point(params["cx"], params["cy"], ax, ay, ux, uy)
    mirrored = dict(params)
    mirrored["cx"] = cx
    mirrored["cy"] = cy
    return mirrored


def _mirror_ellipse(
    params: Dict[str, float], ax: float, ay: float, ux: float, uy: float
) -> Dict[str, float]:
    """楕円は自分の軸について対称なので、`width` 側の軸の向きを映すだけでよい(`2φ - angle`)。"""
    mirrored = _mirror_circle(params, ax, ay, ux, uy)
    mirrored["angle"] = 2.0 * math.degrees(math.atan2(uy, ux)) - params["angle"]
    return mirrored


def _mirror_arc(
    params: Dict[str, float], ax: float, ay: float, ux: float, uy: float
) -> Dict[str, float]:
    """円弧の鏡映。鏡映は向きを反転するので、始点・終点を入れ替えてから角度を映す(CCWの掃引量を保つ)。"""
    cx, cy = _mirror_point(params["cx"], params["cy"], ax, ay, ux, uy)
    axis_angle_deg = math.degrees(math.atan2(uy, ux))
    start_deg = 2.0 * axis_angle_deg - params["end_deg"]
    end_deg = 2.0 * axis_angle_deg - params["start_deg"]
    return {
        "cx": cx,
        "cy": cy,
        "radius": params["radius"],
        "start_deg": start_deg,
        "end_deg": end_deg,
    }


def _mirror_rectangle(
    params: Dict[str, float], ax: float, ay: float, ux: float, uy: float
) -> Dict[str, float]:
    """長方形の鏡映。軸の角度を φ とすると向きは `2φ - angle` になる。
    **新しい基準の角は元の「height 側の隣の角」の鏡像**(元の基準の角のままだと `width`/`height` が負の側へ伸びる)。
    """
    corners = kernel_sketch.rectangle_corners(params)
    bx, by = _mirror_point(corners[3][0], corners[3][1], ax, ay, ux, uy)
    axis_angle_deg = math.degrees(math.atan2(uy, ux))
    mirrored = dict(params)
    mirrored["x"] = bx
    mirrored["y"] = by
    mirrored["angle"] = 2.0 * axis_angle_deg - kernel_sketch.rectangle_angle(params)
    return mirrored


def _mirror_bezier(
    params: Dict[str, float], ax: float, ay: float, ux: float, uy: float
) -> Dict[str, float]:
    """**ベジエはアフィン不変**なので、制御点を鏡映するだけで厳密に鏡映される(`_rotate_bezier` と同じ)。"""
    mirrored = [_mirror_point(px, py, ax, ay, ux, uy) for px, py in _bezier_points(params)]
    return _bezier_params(mirrored)


def _center_line(params: Dict[str, float]) -> Tuple[float, float]:
    return ((params["x0"] + params["x1"]) / 2.0, (params["y0"] + params["y1"]) / 2.0)


def _center_cxcy(params: Dict[str, float]) -> Tuple[float, float]:
    return (float(params["cx"]), float(params["cy"]))


def _center_rectangle(params: Dict[str, float]) -> Tuple[float, float]:
    corners = kernel_sketch.rectangle_corners(params)
    return (
        (corners[0][0] + corners[2][0]) / 2.0,
        (corners[0][1] + corners[2][1]) / 2.0,
    )


def _center_bezier(params: Dict[str, float]) -> Tuple[float, float]:
    """**制御点4つの重心**(曲線上の点ではないが、平行移動・回転の基準として一貫していればよい)。"""
    points = _bezier_points(params)
    return (
        sum(point[0] for point in points) / 4.0,
        sum(point[1] for point in points) / 4.0,
    )


#: 3次ベジエの `params` のキー(**始点・制御点1・制御点2・終点の順**)。正は `kernel_sketch.BEZIER_POINT_KEYS`。
BEZIER_KEYS = tuple(key for pair in kernel_sketch.BEZIER_POINT_KEYS for key in pair)


def _bezier_points(params: Dict[str, float]) -> List[Tuple[float, float]]:
    """`params` を制御点4つの (x, y) へ。"""
    return [(float(params[key_x]), float(params[key_y])) for key_x, key_y in kernel_sketch.BEZIER_POINT_KEYS]


def _bezier_params(points: List[Tuple[float, float]]) -> Dict[str, float]:
    """制御点4つの (x, y) を `params` へ(`_bezier_points` の逆)。"""
    flat = [value for point in points for value in point]
    return {key: float(value) for key, value in zip(BEZIER_KEYS, flat)}


@dataclass(frozen=True)
class EntityKindOps:
    """図形1種別ぶんの純幾何演算(OCPなし)。**表の1行 = その種別の全処理**。`translate` / `rotate` / `mirror` は
    どれも同じ種別の `params` 1つを返す。

    `points` は**動かせる点**の (xキー, yキー)(`move_sketch_entities` の「点」の定義)。寸法(半径・幅高さ・角度)は
    点ではない。長方形は基準の角1つだけで、残り3隅は `width`/`height`/`angle` から導出される。
    閉曲線(`path`)は動かせる点を持たない(1点だけ動かすと1周が開く)。指せるだけの点は `entity_point_position` が引く。
    """

    validate: Callable[[Dict[str, float]], None]
    translate: Callable[[Dict[str, float], float, float], Dict[str, float]]
    rotate: Callable[[Dict[str, float], float, float, float, bool], Dict[str, float]]
    center_2d: Callable[[Dict[str, float]], Tuple[float, float]]
    mirror: Callable[[Dict[str, float], float, float, float, float], Dict[str, float]]
    #: 動かせる点の (xキー, yキー)。**xキーがその点の名前**(選択の参照が持つ値)。
    points: Tuple[Tuple[str, str], ...] = ()
    #: `params` の数値のキー(述語 `param_eq` が名前を検査する。`Entity` の説明の一覧と同じ)。
    params: Tuple[str, ...] = ()


# --------------------------------------------------------------------------------------
# 閉曲線(`path`) —— 区間ごとに、元の種別の処理を呼ぶ
# --------------------------------------------------------------------------------------
def _each_segment(params: Dict[str, Any], apply: Callable[[EntityKindOps, Dict[str, float]], Dict[str, float]]) -> Dict[str, Any]:
    """全部の区間に `apply` を掛けた新しい `params`。元の `segments` は書き換えない(写しどうしが同じ列を共有する)。"""
    return {
        "segments": [
            {"kind": seg["kind"], "params": {**seg["params"], **apply(entity_kind_ops(seg["kind"]), dict(seg["params"]))}}
            for seg in params["segments"]
        ]
    }


def _validate_path(params: Dict[str, Any]) -> None:
    segments = params["segments"]
    if len(segments) < 2:
        raise ValueError(f"path needs at least 2 segments, got {len(segments)}")
    for seg in segments:
        if seg["kind"] not in kernel_sketch.PATH_SEGMENT_KINDS:
            raise ValueError(f"path segment kind must be one of {list(kernel_sketch.PATH_SEGMENT_KINDS)}, got {seg['kind']!r}")
        require_valid_params(seg["kind"], seg["params"])


def _translate_path(params: Dict[str, Any], dx: float, dy: float) -> Dict[str, Any]:
    return _each_segment(params, lambda ops, seg: ops.translate(seg, dx, dy))


def _rotate_path(params: Dict[str, Any], cx: float, cy: float, angle_deg: float, rotate_copies: bool) -> Dict[str, Any]:
    """`rotate_copies=False`(向きを保つ)は全体の中心だけを回す。区間ごとに回すと、区間がばらばらの場所へ行って1周が開く。"""
    if rotate_copies:
        return _each_segment(params, lambda ops, seg: ops.rotate(seg, cx, cy, angle_deg, True))
    mx, my = _center_path(params)
    nmx, nmy = rotate_point(mx, my, cx, cy, angle_deg)
    return _translate_path(params, nmx - mx, nmy - my)


def _center_path(params: Dict[str, Any]) -> Tuple[float, float]:
    u_min, u_max, v_min, v_max = kernel_sketch.entities_extent_2d(params["segments"])
    return ((u_min + u_max) / 2.0, (v_min + v_max) / 2.0)


def _mirror_path(params: Dict[str, Any], ax: float, ay: float, ux: float, uy: float) -> Dict[str, Any]:
    return _each_segment(params, lambda ops, seg: ops.mirror(seg, ax, ay, ux, uy))


_ENTITY_KIND_TABLE: Dict[str, EntityKindOps] = {
    # 点は円と同じく `cx`/`cy` だけで位置が決まる(回転・鏡映も円の式がそのまま使える)
    "point": EntityKindOps(
        _validate_point, _translate_cxcy, _rotate_circle, _center_cxcy, _mirror_circle,
        points=(("cx", "cy"),), params=("cx", "cy"),
    ),
    "line": EntityKindOps(
        _validate_line, _translate_line, _rotate_line, _center_line, _mirror_line,
        points=(("x0", "y0"), ("x1", "y1")), params=("x0", "y0", "x1", "y1"),
    ),
    "circle": EntityKindOps(
        _validate_circle, _translate_cxcy, _rotate_circle, _center_cxcy, _mirror_circle,
        points=(("cx", "cy"),), params=("cx", "cy", "diameter"),
    ),
    "ellipse": EntityKindOps(
        _validate_ellipse, _translate_cxcy, _rotate_ellipse, _center_cxcy, _mirror_ellipse,
        points=(("cx", "cy"),), params=("cx", "cy", "width", "height", "angle"),
    ),
    "rectangle": EntityKindOps(
        _validate_rectangle, _translate_rectangle, _rotate_rectangle, _center_rectangle,
        _mirror_rectangle,
        points=(("x", "y"),), params=("x", "y", "width", "height", "angle"),
    ),
    "arc": EntityKindOps(
        _validate_arc, _translate_cxcy, _rotate_arc, _center_cxcy, _mirror_arc,
        points=(("cx", "cy"),), params=("cx", "cy", "radius", "start_deg", "end_deg"),
    ),
    "bezier": EntityKindOps(
        _validate_bezier, _translate_bezier, _rotate_bezier, _center_bezier, _mirror_bezier,
        points=kernel_sketch.BEZIER_POINT_KEYS, params=BEZIER_KEYS,
    ),
    "path": EntityKindOps(_validate_path, _translate_path, _rotate_path, _center_path, _mirror_path),
}

ENTITY_KINDS = tuple(_ENTITY_KIND_TABLE.keys())


def entity_kind_ops(kind: str) -> EntityKindOps:
    """種別ごとの純幾何演算を引く。表に無い種別は**その場で ValueError**(defaultへ落とすと「反復だけ位置がずれる」静かなバグになる)。"""
    try:
        return _ENTITY_KIND_TABLE[kind]
    except KeyError:
        raise ValueError(f"unknown entity kind: {kind!r} (one of {list(ENTITY_KINDS)})") from None


def entity_param_keys(kind: str) -> Tuple[str, ...]:
    """その種別の `params` の数値のキー(文書に保存する名前)。表に無い種別は ValueError。"""
    return entity_kind_ops(kind).params


def entity_segment_count(kind: str, params: Dict[str, Any]) -> int:
    """図形が持つ区間の数(`path` のほかは1)。図形の数で重さを見積もる所が、閉曲線を1つと数えて見誤らないために使う。"""
    return len(params["segments"]) if kind == "path" else 1


def normalized_params(kind: str, params: Dict[str, Any]) -> Dict[str, Any]:
    """`params` の写し。数値は float に揃える(保存ファイルの JSON には整数が混ざる)。"""
    if kind == "path":
        return {
            "segments": [
                {"kind": seg["kind"], "params": normalized_params(seg["kind"], seg["params"])} for seg in params["segments"]
            ]
        }
    return {key: float(value) for key, value in params.items()}


def entity_ai_params(kind: str, params: Dict[str, Any]) -> Dict[str, float]:
    """AI に見せる名前の値(`describe_document` の表の列と、述語 `param_eq` の名前)。保存した `params` と違うのは2つ:
    長方形は基準の角 `x`,`y` の代わりに中心 `cx`,`cy` を持つ(円・楕円と同じ表し方。角は表に出さない)。
    閉曲線は区間の値を並べず、区間の数と範囲だけを持つ(区間の値は `measure` が返す)。"""
    if kind == "path":
        u_min, u_max, v_min, v_max = kernel_sketch.entities_extent_2d(params["segments"])
        return {"segments": len(params["segments"]), "x_min": u_min, "y_min": v_min, "x_max": u_max, "y_max": v_max}
    if kind != "rectangle":
        return params
    cx, cy = kernel_sketch.rectangle_center(params)
    return {"cx": cx, "cy": cy, **{key: value for key, value in params.items() if key not in ("x", "y")}}


def entity_param_names(kind: str) -> Tuple[str, ...]:
    """述語 `param_eq` に書ける名前。AI に見せる名前(`entity_ai_params`)の後に、保存した `params` のキーを足したもの
    (`x`,`y` で長方形を指す既存の述語を断らない)。表に無い種別は ValueError。"""
    keys = entity_param_keys(kind)
    if kind != "rectangle":
        return keys
    return ("cx", "cy", *(key for key in keys if key not in ("x", "y")), "x", "y")


def entity_param_value(kind: str, params: Dict[str, float], name: str) -> Optional[float]:
    """述語 `param_eq` が読む値。保存した `params` のキーでも、AI に見せる名前でも引ける。その名前を持たなければ None。"""
    if name not in entity_param_names(kind):
        return None
    if name in params:
        return params[name]
    return entity_ai_params(kind, params).get(name)


def entity_point_keys(kind: str) -> Tuple[Tuple[str, str], ...]:
    """その種別が持つ**動かせる点**の (xキー, yキー)。表に無い種別は ValueError。
    y は必ずこの表から引く(選択参照に2つ書くと片方だけ書き換わった参照が作れる)。
    """
    return entity_kind_ops(kind).points


def entity_point_pair(kind: str, point: str) -> Tuple[str, str]:
    """点の名前(xキー)から (xキー, yキー) を引く。その種別に無い名前は ValueError。"""
    for x_key, y_key in entity_point_keys(kind):
        if x_key == point:
            return (x_key, y_key)
    if kind == "path":
        raise ValueError(
            f"path has no movable point (got {point!r}): select the whole entity "
            "(閉曲線は1点だけ動かすと開くので、図形全体でしか動かせない)"
        )
    raise ValueError(
        f"{kind} has no movable point {point!r} "
        f"(one of {[x for x, _ in entity_point_keys(kind)]})"
    )


#: 閉曲線の区間で指せる点の名前。画面の `web/src/entityKinds.ts` の `PATH_SEGMENT_POINTS` と同じでなければならない。
#: ベジエの制御点は入れない: 曲線の上に無く、画面にも描かないので、見えない点に吸い付く。
PATH_SEGMENT_POINTS = {"line": ("x0", "x1"), "arc": ("cx",), "bezier": ("x0", "x1")}


def entity_point_position(kind: str, params: Dict[str, Any], point: str) -> Tuple[float, float]:
    """図形の点の座標 (u, v)。**指せる点**(測定・ロフト・回転の中心・吸着)を引く口で、その種別に無い名前は ValueError。

    動かせる点(`entity_point_keys`)に加えて、閉曲線の区間の点を `"<区間の番号>.<区間の点の名前>"`(例: `"3.x0"`。番号は
    `segments` の 0 始まりの添字、名前は `PATH_SEGMENT_POINTS`)で指せる。
    """
    if kind == "path":
        index, dot, name = point.partition(".")
        segments = params["segments"]
        # 番号の書き方は1通りにする("00.x0" を通すと、同じ点が別の参照として2つ選べる)
        if not (dot and index in map(str, range(len(segments)))):
            raise ValueError(
                f'path has no point {point!r} (write "<segment index>.<point>" like "0.x0"; '
                f"segment index is 0 to {len(segments) - 1})"
            )
        seg = segments[int(index)]
        if name not in PATH_SEGMENT_POINTS[seg["kind"]]:
            raise ValueError(
                f"path segment {index} is a {seg['kind']} and has no point {name!r} "
                f"(must be one of {list(PATH_SEGMENT_POINTS[seg['kind']])})"
            )
        return entity_point_position(seg["kind"], seg["params"], name)
    x_key, y_key = entity_point_pair(kind, point)
    return (float(params[x_key]), float(params[y_key]))


def get_entity(sketch: "Sketch", entity_id: EntityId) -> "Entity":
    """スケッチの図形をIDで引く。無ければ KeyError(黙って None を返さない)。"""
    for entity in sketch.entities:
        if entity.id == entity_id:
            return entity
    raise KeyError(
        unknown_id_message(
            "entity",
            entity_id,
            [e.id for e in sketch.entities],
            where=f"sketch {sketch.id!r}",
        )
    )


VERB_SKETCH_CREATE = "sketch_create"
VERB_SKETCH_CREATE_OFFSET = "sketch_create_offset"
VERB_ADD_POINT = "add_point"
VERB_ADD_LINE = "add_line"
VERB_ADD_CIRCLE = "add_circle"
VERB_ADD_ELLIPSE = "add_ellipse"
VERB_ADD_RECTANGLE = "add_rectangle"
VERB_ADD_ARC = "add_arc"


# PlaneRef — スケッチを貼る平面への参照
def base_plane(name: str) -> dict:
    """基準平面への参照。`{"kind": "base", "name": "XY"}`(JSON化できる素のdict。操作ログの `args` に入る)。"""
    if name not in BASE_PLANES:
        raise ValueError(f"unknown base plane: {name!r} (one of {list(BASE_PLANES)})")
    return {"kind": "base", "name": name}


def face_plane(body_id: BodyId, face_index: int) -> dict:
    """既存ソリッドの面への参照。`{"kind": "face", "body":.., "index":..}`。

    **`sketch_create` へ渡す引数の形**で、スケッチが持つ形ではない。`resolve_plane` を通すと解決済みの姿勢(`frame`)が
    足され、以後**幾何の正はその枠**(`body`/`index` は由来表示だけ。面の添字は形状変更で静かにずれる)。
    """
    return {
        "kind": "face",
        "body": body_id,
        "index": int(face_index),
    }


def sketch_plane(sketch_id: SketchId) -> dict:
    """既存スケッチの平面への参照。`{"kind": "sketch", "sketch": <SketchId>}`。

    `resolve_plane` を通すと、そのスケッチが**いま持っている姿勢**(`frame`)が焼き付く。参照先が面やオフセット平面に
    貼ったスケッチでも、解き直すのは参照先のスケッチ自身の枠で、その面・基準を辿り直さない。
    """
    return {"kind": "sketch", "sketch": str(sketch_id)}


def offset_plane(base: Any, distance: float) -> dict:
    """基準平面(base)から法線方向に `distance` だけ離れたオフセット平面への参照。

    `{"kind": "offset", "base": <base|face|sketch のPlaneRef>, "distance": float}`。
    **`sketch_create` へ渡す引数の形**で姿勢は `resolve_plane` が焼き付ける。`base` は `resolve_plane` に渡せる形なら
    何でもよい(ここでは正規化しない)。**`base` は "base"・"face"・"sketch" だけ**(offsetのoffsetは `resolve_plane` が弾く。
    多段の入れ子は「どの段がどの向きか」の負担が増えるだけ。オフセット平面のスケッチを基準にするときは "sketch" で指す)。
    """
    return {
        "kind": "offset",
        "base": base,
        "distance": float(distance),
    }


def plane_log_args(plane_ref: dict) -> dict:
    """PlaneRef から**操作ログへ載せる形**(解決済みの姿勢を落とした素の参照)を作る。姿勢は再生のたびに
    `_do_sketch_create` が解き直す。
    """
    return {key: value for key, value in plane_ref.items() if key != "frame"}


# データモデル
@dataclass
class Entity:
    """スケッチ上の1図形。

    `params` は**その図形が自分で持つ数値**(float。`path` だけは区間の列)。**拘束ソルバは持たない** —— 図形どうしの関係は解かず、
    値を名前で共有することもない。写しを返すのは `entity_params()`。

    キーは図形ごとに固定する(スカラー1個ずつ平らに持つ):

        point     : cx, cy                               (辺を持たない。領域を割らない)
        line      : x0, y0, x1, y1
        circle    : cx, cy, diameter
        ellipse   : cx, cy, width, height, angle         (width は angle 方向の直径、height はそれに直交する直径)
        rectangle : x, y, width, height, angle           (度・反時計回り。基準の角 (x,y) まわり)
        arc       : cx, cy, radius, start_deg, end_deg   (度・反時計回り・X軸から。0度をまたいでよい)
        bezier    : x0, y0, cx1, cy1, cx2, cy2, x1, y1   (始点・制御点1・制御点2・終点)
        path      : segments = [{"kind", "params"}, ...]  (閉曲線1本。区間は line・arc・bezier で、1周の順に並ぶ)

    `path` の区間の始点・終点の向きは、1周をたどる向きとそろっていない(円弧は常に反時計回り)。`segments` の列は
    `dict(entity.params)` の写しどうしが共有するので書き換えず、変えるときは新しい列を作る。
    """

    id: EntityId
    kind: str
    params: Dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.kind not in ENTITY_KINDS:
            raise ValueError(
                f"kind must be one of {list(ENTITY_KINDS)!r}, got {self.kind!r}"
            )
        # 写しを持つ(渡した dict が操作ログの args でも共有しない)。
        self.params = normalized_params(self.kind, self.params)


@dataclass
class Pattern:
    """図形の反復。**1つの反復は1つのオブジェクト**で、nx×ny 個へ展開して持たない(個数や間隔を後から変えられなくなる)。
    展開は幾何を作るときだけ。`params` のキーは `dx` / `dy` / `nx` / `ny`(円形は `cx` / `cy` / `count` / `total_angle`)の数値。
    格子は (0,0) を含み、そこが `sources` の元の位置。
    """

    id: PatternId
    sources: List[EntityId] = field(default_factory=list)
    params: Dict[str, float] = field(default_factory=dict)
    kind: str = "rectangular"
    #: 寸法ではない設定(例: 円形反復の `rotate_copies`)。**`params` に混ぜない**(`params` は数値だけの置き場)。
    options: Dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.kind not in PATTERN_KINDS:
            raise ValueError(
                f"kind must be one of {list(PATTERN_KINDS)!r}, got {self.kind!r}"
            )
        self.params = {key: float(value) for key, value in self.params.items()}


@dataclass
class Sketch:
    """1つのスケッチ。`plane` は PlaneRef、`entities` は追加順の図形。
    **領域(`Region`)は持たない**(計算されるもの。正は `duocad.region.regions(doc, sketch_id)`)。`patterns` は反復のリスト。
    """

    id: SketchId
    plane: dict
    entities: List[Entity] = field(default_factory=list)
    patterns: List["Pattern"] = field(default_factory=list)
    #: 表示/非表示。`Body.visible` と同じく選択機構の一部で、操作ログに載らず保存もされず undo でも戻らない
    #: (`duocad.selection.set_sketch_visible`)。
    visible: bool = True
    #: 表示名。作成時に通し番号(`duocad/naming.py`)、変えるのは `rename`。古いログのスケッチは None。
    name: Optional[str] = None


def get_sketch(doc: Document, sketch_id: SketchId) -> Sketch:
    """IDでスケッチを引く。存在しなければ KeyError(黙って None を返さない)。"""
    for sketch in doc.sketches:
        if sketch.id == sketch_id:
            return sketch
    raise KeyError(
        unknown_id_message("sketch", sketch_id, [s.id for s in doc.sketches])
    )


# verb
def sketch_create(doc: Document, plane: Any, *, verb: str = VERB_SKETCH_CREATE) -> SketchId:
    """スケッチを作って SketchId を返す。

    面を指定する場合、その面が**平面でなければ ValueError**(以後の領域検出が意味を失う)。失敗時は `doc.sketches` にもログにも残さない。

    **`verb` はログへ積む名前だけを差し替える**。`sketch_create_offset` は貼る先の解決が違うだけで do/undo の実体は共有する
    (UI側のEnter要否は verb 名ごとに1つ(`tests/test_ui_command_wiring.py`)なので、`sketch_create` に引数を足すと即適用だった挙動が変わる)。
    """
    plane_ref = resolve_plane(doc, plane)
    sketch_id = new_id(doc, "sketch")
    number = naming.allocate(doc, naming.SKETCH)
    # モデルとログには別のdictを渡す(共有すると、由来スロットを後から埋めた瞬間に唯一の正であるログが書き換わる)。
    # モデルは解決済みの姿勢つき、ログは素の参照だけ(`plane_log_args`)。
    doc.sketches.append(
        Sketch(id=sketch_id, plane=dict(plane_ref), name=naming.label(naming.SKETCH, number))
    )
    doc.log.append(
        verb,
        {"sketch_id": sketch_id, "plane": plane_log_args(plane_ref), "number": number},
    )
    return sketch_id


def point_2d(value: Any, what: str) -> Tuple[float, float]:
    """スケッチ平面の点 `[u, v]` を読む。**数がちょうど2つの配列だけ**を受ける: 長さの違う配列(3次元の `[x, y, z]` の z を
    黙って捨てない)・数でない要素(文字列 "1.5"、bool、null)・非有限の数は ValueError(`IndexError` / `TypeError` が
    internal の封筒になって「直せる誤り」に見えなくなるのを避ける)。
    """
    if isinstance(value, (str, bytes)) or not isinstance(value, (list, tuple)) or len(value) != 2:
        raise ValueError(f"{what} must be two numbers [u, v], got {value!r}")
    for item in value:
        if isinstance(item, bool) or not isinstance(item, (int, float)):
            raise ValueError(f"{what} must be two numbers [u, v], got {value!r}")
    u, v = float(value[0]), float(value[1])
    if not (math.isfinite(u) and math.isfinite(v)):
        raise ValueError(f"{what} must be two finite numbers [u, v], got {value!r}")
    return u, v


def add_point(doc: Document, sketch_id: SketchId, point: Any) -> EntityId:
    """スケッチ平面上の `point` に点の図形を足して EntityId を返す。"""
    cx, cy = point_2d(point, "point")
    return _add_entity(doc, sketch_id, "point", {"cx": cx, "cy": cy}, VERB_ADD_POINT)


def add_line(doc: Document, sketch_id: SketchId, p0: Any, p1: Any) -> EntityId:
    """スケッチ平面上の2点 `p0`/`p1` を結ぶ線分を足して EntityId を返す。"""
    x0, y0 = point_2d(p0, "p0")
    x1, y1 = point_2d(p1, "p1")
    params = {"x0": x0, "y0": y0, "x1": x1, "y1": y1}
    return _add_entity(doc, sketch_id, "line", params, VERB_ADD_LINE)


def add_circle(
    doc: Document, sketch_id: SketchId, center: Any, diameter: float
) -> EntityId:
    """スケッチ平面上の `center` を中心とする直径 `diameter` の円を足して EntityId を返す。"""
    cx, cy = point_2d(center, "center")
    params = {"cx": cx, "cy": cy, "diameter": float(diameter)}
    return _add_entity(doc, sketch_id, "circle", params, VERB_ADD_CIRCLE)


def add_ellipse(
    doc: Document,
    sketch_id: SketchId,
    center: Any,
    width: float,
    height: float,
    angle: float = 0.0,
) -> EntityId:
    """`center` を中心とし、`angle` 度(反時計回り・X軸から)の向きに直径 `width`、それに直交する向きに直径 `height` の
    楕円を足して EntityId を返す。どちらが長くてもよい(長軸・短軸の意味は持たせない)。
    """
    cx, cy = point_2d(center, "center")
    params = {"cx": cx, "cy": cy, "width": float(width), "height": float(height), "angle": float(angle)}
    return _add_entity(doc, sketch_id, "ellipse", params, VERB_ADD_ELLIPSE)


def add_rectangle(
    doc: Document,
    sketch_id: SketchId,
    corner: Any,
    width: float,
    height: float,
    angle: float = 0.0,
    *,
    anchor: str = "corner",
    center: Any = None,
) -> EntityId:
    """幅 `width`・高さ `height` の長方形を足して EntityId を返す。位置は `anchor` で指定の仕方を選ぶ:
    "corner" は基準の角 `corner`(`angle` はその角まわり)、"center" は中心 `center`(`angle` は中心まわり)。
    選んでいない方の点を渡すと ValueError。図形とログに持つのは、どちらでも基準の角。
    """
    if anchor == "corner":
        if corner is None or center is not None:
            raise ValueError(
                'anchor "corner"(省略時)は corner を渡し、center は渡さない。中心で指定するなら anchor="center" と center を渡す'
            )
        x, y = point_2d(corner, "corner")
    elif anchor == "center":
        if center is None or corner is not None:
            raise ValueError('anchor "center" は center を渡し、corner は渡さない')
        x, y = kernel_sketch.rectangle_corner_from_center(
            point_2d(center, "center"), float(width), float(height), float(angle)
        )
    else:
        raise ValueError(f'anchor は "corner" か "center": {anchor!r}')
    params = {
        "x": x,
        "y": y,
        "width": float(width),
        "height": float(height),
        "angle": float(angle),
    }
    return _add_entity(doc, sketch_id, "rectangle", params, VERB_ADD_RECTANGLE)


def add_arc(
    doc: Document,
    sketch_id: SketchId,
    center: Any,
    radius: float,
    start_deg: float,
    end_deg: float,
) -> EntityId:
    """円弧を足して EntityId を返す。

    **中心・半径・角度で持つ**。キーは `cx` / `cy` / `radius` /
    `start_deg` / `end_deg`。角度は度・反時計回り・X軸から。**0度をまたいでよい**(`start_deg=350, end_deg=10` は20度の円弧。
    掃引量は `(end_deg - start_deg) % 360`。`kernel_sketch` 側の実装)。
    """
    cx, cy = point_2d(center, "center")
    params = {
        "cx": cx,
        "cy": cy,
        "radius": float(radius),
        "start_deg": float(start_deg),
        "end_deg": float(end_deg),
    }
    return _add_entity(doc, sketch_id, "arc", params, VERB_ADD_ARC)


def entity_params(
    doc: Document, sketch_id: SketchId, entity_id: EntityId
) -> Dict[str, float]:
    """図形の数値パラメータの写しを返す。"""
    sketch = get_sketch(doc, sketch_id)
    for entity in sketch.entities:
        if entity.id == entity_id:
            return dict(entity.params)
    raise KeyError(
        unknown_id_message(
            "entity",
            entity_id,
            [e.id for e in sketch.entities],
            where=f"sketch {sketch_id!r}",
        )
    )


def resolve_plane(doc: Document, plane: Any) -> dict:
    """引数の平面指定を PlaneRef のdictへ正規化する。失敗時は文書を触らない。

    **面参照・スケッチ参照・offset参照はここで姿勢まで解決して `frame` に焼き付ける**(`kernel_sketch.face_frame` /
    `offset_plane_frame`)。「姿勢をライブに引き直さない」の唯一の入口で、offset参照は `base` を再帰的に解決する。
    `doc` は**いまこの瞬間の形状**から解決するため: 再生(`_do_sketch_create`)では履歴時点の形状に対して解き直すので、
    スケッチ作成**より後**の面取り・フィレットには動かされない。
    """
    if isinstance(plane, str):
        return base_plane(plane)
    if isinstance(plane, dict) and plane.get("kind") == "base":
        return base_plane(plane["name"])
    if isinstance(plane, dict) and plane.get("kind") == "face":
        body_id = plane["body"]
        face_index = int(plane["index"])
        body = doc.get_body(body_id)
        if body.mesh is not None:
            from . import meshbody

            meshbody.reject(body, "スケッチを貼る面にする")
        if body.shape is None:
            raise ValueError(f"body {body_id!r} has no shape")
        return {
            "kind": "face",
            "body": body_id,
            "index": face_index,
            "frame": kernel_sketch.face_frame(body.shape, face_index),
        }
    if isinstance(plane, dict) and plane.get("kind") == "sketch":
        source = get_sketch(doc, plane["sketch"])
        return {
            "kind": "sketch",
            "sketch": source.id,
            "frame": kernel_sketch.sketch_plane_frame(source.plane),
        }
    if isinstance(plane, dict) and plane.get("kind") == "offset":
        base_ref = resolve_plane(doc, plane["base"])
        if base_ref.get("kind") == "offset":
            # 多段のoffsetは作らせない(`offset_plane` のdocstring)。
            raise ValueError("offset plane base must not itself be an offset plane")
        distance = float(plane["distance"])
        frame = kernel_sketch.offset_plane_frame(kernel_sketch.sketch_plane_frame(base_ref), distance)
        return {
            "kind": "offset",
            "base": {key: value for key, value in base_ref.items() if key != "frame"},
            "distance": distance,
            "frame": frame,
        }
    raise ValueError(f"invalid sketch plane: {plane!r}")


def _add_entity(
    doc: Document,
    sketch_id: SketchId,
    kind: str,
    params: Dict[str, float],
    verb: str,
) -> EntityId:
    """図形を1つ足してログに積む(3つの add_* で共有)。

    **数値は先に検査する**。非有限値・半径0以下・長さ0の線分・辺0の長方形はその場で `ValueError` にし、文書にもログにも残さない
    (通すと `regions()` が毎回失敗するか、NaN が同じスケッチの正常な領域まで消し、`OpLog.to_json()` が裸の NaN を吐く。
    図形の削除verbが無いのでundo以外に復旧手段が無い)。

    **モデルとログには別のdictを渡す**(共有すると、図形を動かした瞬間に唯一の正であるログが書き換わる)。
    **`entity_id` もログの `args` に記録する**(再生で振り直すと番号が進んでいて別のIDになり、後の操作や保存した選択集合が指す先を失う)。
    """
    require_valid_params(kind, params)
    sketch = get_sketch(doc, sketch_id)
    entity_id = new_entity_id(doc)
    sketch.entities.append(Entity(id=entity_id, kind=kind, params=params))
    doc.log.append(
        verb,
        {
            "sketch_id": sketch_id,
            "entity_id": entity_id,
            "kind": kind,
            "params": dict(params),
        },
    )
    return entity_id


def require_valid_params(kind: str, params: Dict[str, float]) -> None:
    """図形の数値が使える値かを検査する。作る口(追加・複製・移動)はどれもここを通す(通さないと半径0やNaNが入る)。"""
    if kind != "path":  # 閉曲線の数値は区間ごとに `_validate_path` がここを通す
        for name, value in params.items():
            if not math.isfinite(value):
                raise ValueError(f"{kind}.{name} must be a finite number, got {value!r}")
    entity_kind_ops(kind).validate(params)


# verbの登録
def _do_sketch_create(document: Document, operation: Operation) -> None:
    """redo / replay: 記録された SketchId と平面でスケッチを作り直す。

    同じIDが既にあるなら `ValueError`(重複すると `get_sketch` がどちらを返すかで指す先が静かに決まる)。
    **平面は `resolve_plane` で解き直す**: 再生は履歴を頭から進めるので、後の面取り・フィレットはまだ適用されていない
    (「作成時点で固定する」の実体)。
    """
    args = operation.args
    sketch_id = args["sketch_id"]
    if any(sketch.id == sketch_id for sketch in document.sketches):
        raise ValueError(f"sketch id already exists: {sketch_id!r}")
    plane_ref = resolve_plane(document, args["plane"])
    name = naming.recorded(document, naming.SKETCH, args.get("number"), None)
    document.sketches.append(Sketch(id=sketch_id, plane=dict(plane_ref), name=name))


def _undo_sketch_create(document: Document, operation: Operation) -> None:
    sketch_id = operation.args["sketch_id"]
    document.sketches = [s for s in document.sketches if s.id != sketch_id]


def add_entities(document: Document, planned: Sequence[tuple]) -> List[EntityId]:
    """図形を足す。`planned` は `(Sketch, EntityId, 種別, params)` の並びで、作った ID の並びを返す。
    **全部の ID を先に検査してから**足す(足しながら検査すると、2件目で重複したとき1件目だけ書いた文書が残る)。
    """
    seen: set = set()
    for sketch, entity_id, _kind, _values in planned:
        if entity_id in seen or any(existing.id == entity_id for existing in sketch.entities):
            raise ValueError(f"entity id already exists: {entity_id!r}")
        seen.add(entity_id)
    created: List[EntityId] = []
    for sketch, entity_id, kind, values in planned:
        sketch.entities.append(Entity(id=entity_id, kind=kind, params=values))
        created.append(entity_id)
    return created


def remove_entities(document: Document, entity_ids, *, sketch_id: Optional[SketchId] = None) -> None:
    """図形を取り除く。`sketch_id` があればそのスケッチだけ(無ければ KeyError)。"""
    wanted = set(entity_ids)
    sketches = document.sketches if sketch_id is None else [get_sketch(document, sketch_id)]
    for sketch in sketches:
        sketch.entities = [entity for entity in sketch.entities if entity.id not in wanted]


def _do_add_entity(document: Document, operation: Operation) -> None:
    """3つの図形追加verbで共有する再適用。"""
    args = operation.args
    sketch = get_sketch(document, args["sketch_id"])
    add_entities(document, [(sketch, args["entity_id"], args["kind"], dict(args["params"]))])


def _undo_add_entity(document: Document, operation: Operation) -> None:
    args = operation.args
    remove_entities(document, [args["entity_id"]], sketch_id=args["sketch_id"])


register_verb(VERB_SKETCH_CREATE, do=_do_sketch_create, undo=_undo_sketch_create)
# `sketch_create_offset` は do/undoの実体が `plane["kind"]` を見ない(`sketch_create` のdocstring)。
register_verb(VERB_SKETCH_CREATE_OFFSET, do=_do_sketch_create, undo=_undo_sketch_create)
for _verb in (VERB_ADD_POINT, VERB_ADD_LINE, VERB_ADD_CIRCLE, VERB_ADD_ELLIPSE, VERB_ADD_RECTANGLE, VERB_ADD_ARC):
    # do/undo の実体は args["kind"] で分かれない。verb名を分けているのは操作ログとMCPの粒度のため。
    register_verb(_verb, do=_do_add_entity, undo=_undo_add_entity)
del _verb


# 入口(`duocad/entry.py`)
def plane_from_selection(document: Document, base_plane: Any) -> Any:
    """貼る先の平面。`base_plane`(XY/XZ/YZ)があればそれ、無ければ**選択の面**か**選択の原点の平面**か
    **選択のスケッチの平面**(合わせてちょうど1つ。2つ以上なら `SelectionAmbiguous`)。平面も選択も無ければエラー
    (既定で XY に貼ると図形が静かに別の場所に出る)。

    スケッチは、そのスケッチの領域か図形(点・辺)を選んで指す。同じスケッチの項目がいくつあっても1つと数える。
    """
    if base_plane is not None:
        return str(base_plane)
    planes = [
        item["datum"]
        for item in selection.selected_items(document, kind=selection.DATUM_KIND)
        if datum.kind_of(item["datum"]) == datum.PLANE
    ]
    faces = selection.selected_items(document, kind="face")
    sketch_ids = list(
        dict.fromkeys(
            item["sketch"]
            for kind in (selection.REGION_KIND, selection.SKETCH_ENTITY_KIND)
            for item in selection.selected_items(document, kind=kind)
        )
    )
    if (planes or sketch_ids) and len(planes) + len(faces) + len(sketch_ids) > 1:
        raise selection.SelectionAmbiguous(
            "exactly one face, datum plane or sketch required, got "
            f"{len(faces)} face(s), {len(planes)} datum plane(s) and {len(sketch_ids)} sketch(es)",
            "face",
        )
    if planes:
        return planes[0]
    if sketch_ids:
        return sketch_plane(sketch_ids[0])
    face = selection.require_selected(document, "face", exactly_one=True)[0]
    return face_plane(face["body"], face["index"])


def _created(document: Document, sketch_id: SketchId) -> dict:
    """作ったスケッチの応答。`frame` は追加の往復なしで座標系を知らせる(`catalog._SKETCH_FRAME_HELP`。面に貼ると原点も向きも面ごとに違う)。"""
    frame = kernel_sketch.sketch_plane_frame(get_sketch(document, sketch_id).plane)
    return {"sketch_id": sketch_id, "frame": frame}


@entry(VERB_SKETCH_CREATE)
def _enter_sketch_create(document: Document, base_plane: Optional[str] = None) -> dict:
    return _created(document, sketch_create(document, plane_from_selection(document, base_plane)))


#: オフセット平面の距離の絶対値の上限[mm]。実測した限界ではなく置いた値(実測では 1e6 は通り、1e12 で図形の追加が失敗し、
#: 1e100 は通る: 境目が一定でない)。1 km は実用の寸法をはるかに超える。
MAX_OFFSET_DISTANCE = 1e6


@entry(VERB_SKETCH_CREATE_OFFSET)
def _enter_sketch_create_offset(
    document: Document, distance: float, base_plane: Optional[str] = None
) -> dict:
    if abs(distance) > MAX_OFFSET_DISTANCE:
        raise ValueError(
            f"sketch_create_offset: 距離の絶対値は {MAX_OFFSET_DISTANCE:g} mm 以下(distance={distance!r})"
        )
    plane =offset_plane(plane_from_selection(document, base_plane), distance)
    return _created(document, sketch_create(document, plane, verb=VERB_SKETCH_CREATE_OFFSET))


def _drawable(document: Document, sketch_id: str) -> str:
    """図形を足す新しい操作の入口が通す門(隠したスケッチへは足せない。`verbs._common.editable_sketch`。redo / 再生は通らない)。"""
    from .verbs._common import editable_sketch

    editable_sketch(document, sketch_id)
    return sketch_id


@entry(VERB_ADD_POINT)
def _enter_add_point(document: Document, sketch_id: str, point: Any) -> dict:
    return {"entity_id": add_point(document, _drawable(document, sketch_id), point)}


@entry(VERB_ADD_LINE)
def _enter_add_line(document: Document, sketch_id: str, p0: Any, p1: Any) -> dict:
    return {"entity_id": add_line(document, _drawable(document, sketch_id), p0, p1)}


@entry(VERB_ADD_CIRCLE)
def _enter_add_circle(document: Document, sketch_id: str, center: Any, diameter: float) -> dict:
    return {"entity_id": add_circle(document, _drawable(document, sketch_id), center, diameter)}


@entry(VERB_ADD_ELLIPSE)
def _enter_add_ellipse(
    document: Document, sketch_id: str, center: Any, width: float, height: float, angle: float = 0.0
) -> dict:
    return {"entity_id": add_ellipse(document, _drawable(document, sketch_id), center, width, height, angle)}


@entry(VERB_ADD_RECTANGLE)
def _enter_add_rectangle(
    document: Document,
    sketch_id: str,
    *,
    width: float,
    height: float,
    corner: Any = None,
    angle: float = 0.0,
    anchor: str = "corner",
    center: Any = None,
) -> dict:
    sketch = _drawable(document, sketch_id)
    return {"entity_id": add_rectangle(document, sketch, corner, width, height, angle, anchor=anchor, center=center)}


# `corner` は省略できるのに `width`・`height` より前に渡すので、`Session.add_rectangle` の位置引数の並びを宣言する
_enter_add_rectangle.positional = ("sketch_id", "corner", "width", "height", "angle")


@entry(VERB_ADD_ARC)
def _enter_add_arc(
    document: Document, sketch_id: str, center: Any, radius: float, start_deg: float, end_deg: float
) -> dict:
    require_new_arc_sweep(float(start_deg), float(end_deg))
    return {"entity_id": add_arc(document, _drawable(document, sketch_id), center, radius, start_deg, end_deg)}

"""述語による選択 — **AIが引数を作る側の経路**(人のクリックは `selection.modify_selection` が参照を検査する)。

表現形式は**構造化(JSON)**。DSL文字列ではない:

    {"kind": "edge",
     "body": "part-3",                       # 省略可。省略時は**可視Body全部**
     "where": [{"op": "parallel_to", "axis": "Z"},
               {"op": "length_gt", "value": 20}]}

構造化引数なら**MCPのスキーマ検証が効き**、書式違いはその場で落ちる。文字列DSLは、
パースに成功して意味が違う失敗(黙って別の辺を丸める)を作りうる。

`where` は**AND**(全条件を満たすものだけ)。空リストはその種別の全部を意味する。ORが要るときは
`modify_selection(add_predicate=...)` で足し、「〜以外」は `remove_predicate` で外す —— 述語言語に論理演算子を
持ち込まない。

`kind: "entity"` はスケッチの図形を選ぶ。`body` の代わりに `sketch` で絞り(省略時は**可視スケッチ全部**)、
座標はスケッチの座標(X が x、Y が y)。

**失敗と0件は別物**:

- **一致0件はエラーではない**。空のリストを返し、件数は呼び出し元が数えられる
  (`Selection.to_dict()` の `count`)。
- **不正な述語は ValueError**(未知の `op`・型違い・`kind` に無い `op`)。`set_selection` は
  これを捕まえず、**選択を変更しないまま**落とす。黙って空集合にすると2つが区別できなくなる。

**不可視Bodyは走査しない**。`body` を明示して不可視Bodyを指した場合も ValueError
(`selection._visible_body` と同じ契約)。

幾何は `query.py` 越しに取る(**build123d も OCP も import しない**)。**添字は kernel の
数え方に揃っている** —— ずれると「選んだ辺と違う辺が丸まる」事故が例外も出ずに起きる。
"""
from __future__ import annotations

import math
from typing import List, Sequence, Tuple

from . import meshbody, query
from .document import Document
from .selection import selectable_bodies

from . import (
    brep_geometry as _brep_geometry,
    brep_topology as _brep_topology,
    kernel_sketch as _kernel_sketch,
    sketch as _sketch,
)

#: 述語が対象にできる種別(`entity` はスケッチの図形。領域の述語は持たない)
PREDICATE_KINDS = ("face", "edge", "entity")

#: 述語に書けるキー(`body` は面・辺だけ、`sketch` は図形だけ)
PREDICATE_KEYS = ("kind", "body", "sketch", "where")

#: 面の述語で使える `op`
FACE_OPS = ("normal_dot_gt", "area_gt", "kind_is", "within")

#: 面との関係で辺を選ぶ**関係述語** → その面の辺の添字を返す関数。
_FACE_EDGES = {
    "on_boundary_of_face": query.boundary_edges_of_face,
    "on_outer_boundary_of_face": query.edges_of_face,
}

#: 辺の述語で使える `op`
#:
#: 関係述語(`_FACE_EDGES`)の `face` は**Body局所の1始まり添字**。可視Bodyが複数あるときは
#: `body` の指定が要る(無ければ ValueError)。ちょうど1つなら省略してよい。
EDGE_OPS = ("parallel_to", "length_gt", "length_lt", "kind_is", *_FACE_EDGES, "within")

#: スケッチの図形の述語で使える `op`
ENTITY_OPS = ("kind_is", "param_eq", "within")

#: `axis` に書ける名前(3要素のベクトルを直接書いてもよい)
AXES = {"X": (1.0, 0.0, 0.0), "Y": (0.0, 1.0, 0.0), "Z": (0.0, 0.0, 1.0)}

#: `parallel_to` の許容(辺の単位方向と軸の内積の絶対値が 1 からずれてよい量。角度では約0.08度)。
#: 実測(2026-11-06): 回転した箱を STEP に書き、点と方向を小数3桁に丸めて読み直した平行な辺のずれは最大 2.1e-7
#: (小数2桁でも 1.4e-5)。その約5倍を置いた。傾き 1度の辺は 1.5e-4 なので外れる。
PARALLEL_TOLERANCE = 1e-6

#: `*_gt` / `*_lt` で、境界との差がこれ以下の値は境界の上とみなし、満たさない。AI への応答の数は小数9桁に丸めてあり
#: (`net/wire.for_ai`。ずれは 5e-10 以下)、応答の値を境界に写し返したときに、その値を持つ面・辺がどちら側に入るかを
#: 丸めの向きで変えないため(層をまたぐ契約)。
BOUNDARY_TOLERANCE = 1e-9

#: `within` で、範囲の外へはみ出してよい量[mm]。AI への応答の数は小数9桁に丸めてあり(`net/wire.for_ai`)、応答の座標を
#: min=max に写し返しても平面の上の面・辺を外さないため(層をまたぐ契約)。OCCT の箱が内部許容差ぶん膨らむ場合
#: (`brep_geometry._bounding_box_extents`)も吸う。1e-6 は置いた値。
WITHIN_TOLERANCE = 1e-6

#: `param_eq` で等しいとみなす差。AI への応答の数は小数9桁に丸めてあり(`net/wire.for_ai`)、表の値を写し返しても
#: 一致させるための幅。1e-6 は置いた値。
PARAM_TOLERANCE = 1e-6

_OPS_BY_KIND = {"face": FACE_OPS, "edge": EDGE_OPS, "entity": ENTITY_OPS}

#: 種別ごとに使えるキー(`body` を図形に、`sketch` を面・辺に書いたら断る。黙って無視すると全部が対象のまま成功する)
_SCOPE_KEY = {"face": "body", "edge": "body", "entity": "sketch"}


def validate(predicate: dict) -> dict:
    """述語を検査して正規化した写しを返す。不正なら ValueError(黙って通さない)。

    検査するもの: `kind` が `PREDICATE_KINDS` にある / `where` がリスト /
    各条件が `op` を持つ / `op` がその `kind` で使える / `op` ごとの引数の型と有無。

    **評価より前に全条件を検査する**(途中で落ちても選択を変えないため)。
    """
    if not isinstance(predicate, dict):
        raise ValueError(f"predicate must be a dict, got {type(predicate).__name__}")
    # 知らないキーを黙って捨てない(`body_id` を無視すると全ボディの辺が選ばれたまま成功する)。
    unknown = sorted(set(predicate) - set(PREDICATE_KEYS))
    if unknown:
        # 実測(2026-12-07、Haiku 5.5): `remove_predicate` に条件1つ({"op": ...})をそのまま渡し、断られてから包み直した。
        wrap = (
            '; this looks like one where condition: wrap it as {"kind": ..., "where": [condition]}'
            if "op" in predicate
            else ""
        )
        raise ValueError(f"unknown predicate key(s): {unknown} (allowed: {', '.join(PREDICATE_KEYS)}){wrap}")
    if "kind" not in predicate:
        raise ValueError("predicate is missing 'kind'")
    kind = predicate["kind"]
    if kind not in PREDICATE_KINDS:
        # 実測で、スケッチの領域を述語で選ぼうとして `kind: "region"` を繰り返す。選び方を返す。
        raise ValueError(
            f"unknown predicate kind: {kind!r} (a predicate selects {' or '.join(PREDICATE_KINDS)}; "
            'a sketch region is selected with refs=[{"sketch": sketch_id, "index": 1}])'
        )
    if "where" not in predicate:
        # 実測で、「全部の辺」を選ぶときに `where` を省く書き方が繰り返し出る。直し方を返す。
        raise ValueError(f'predicate is missing \'where\' (use "where": [] to select every {kind})')
    where = predicate["where"]
    if not isinstance(where, list):
        raise ValueError(f"'where' must be a list, got {type(where).__name__}")

    wrong_scope = "sketch" if _SCOPE_KEY[kind] == "body" else "body"
    if wrong_scope in predicate:
        raise ValueError(
            f"'{wrong_scope}' is not a key for kind {kind!r} (use '{_SCOPE_KEY[kind]}')"
        )

    normalized_where = [_normalize_condition(kind, condition) for condition in where]
    if kind == "entity":
        _check_param_names(normalized_where)
    result = {"kind": kind, "where": normalized_where}
    scope = _SCOPE_KEY[kind]
    if scope in predicate:
        result[scope] = predicate[scope]
    return result


def evaluate(doc: Document, predicate: dict) -> List[dict]:
    """述語に一致する ShapeRef のリストを返す(0件なら空リスト。**エラーにしない**)。

    順序は「`doc.bodies` の順 × 添字の昇順」。
    """
    normalized = validate(predicate)
    kind = normalized["kind"]
    if kind == "entity":
        return _match_entities(doc, normalized.get("sketch"), normalized["where"])
    bodies = _target_bodies(doc, normalized.get("body"), normalized["where"])
    matched: List[dict] = []
    for body in bodies:
        if kind == "face":
            matched.extend(_match_faces(body, normalized["where"]))
        else:
            matched.extend(_match_edges(body, normalized["where"]))
    return matched


def describe_ops() -> dict:
    """MCPのツールスキーマへそのまま出せる形の一覧を返す。

    `{"face": [{"op":.., "args": {..}, "doc": ..}, ..], "edge": [...], "entity": [...]}`。
    opの定義はここ1箇所を正にする(二重管理だと片方だけ増えたopが黙って通る)。
    """
    return {
        "face": [
            {
                "op": "normal_dot_gt",
                "args": {"axis": "X|Y|Z|[x,y,z]", "value": "number"},
                "doc": "面の外向き法線と軸の内積が value より大きい(曲面は面の中央での法線。平面だけにしたいときは kind_is plane と併用。value との差が 1e-9 以下は満たさない)",
            },
            {
                "op": "area_gt",
                "args": {"value": "number"},
                "doc": "面積が value より大きい(境界は含まない。value との差が 1e-9 以下は境界とみなす。応答の値をそのまま境界にしてよい)",
            },
            {
                "op": "kind_is",
                "args": {"value": "|".join(_brep_geometry.FACE_KINDS)},
                "doc": "面の種別が value と一致する(kernel.classify_face)",
            },
            _WITHIN_DOC,
        ],
        "edge": [
            {
                "op": "parallel_to",
                "args": {"axis": "X|Y|Z|[x,y,z]"},
                "doc": "直線の辺が軸に平行(単位方向の内積の絶対値が 1±PARALLEL_TOLERANCE)。円弧・B-spline など直線でない辺は対象外",
            },
            {
                "op": "length_gt",
                "args": {"value": "number"},
                "doc": "長さが value より大きい(境界は含まない。value との差が 1e-9 以下は境界とみなす。応答の値をそのまま境界にしてよい)",
            },
            {
                "op": "length_lt",
                "args": {"value": "number"},
                "doc": "長さが value より小さい(境界は含まない。value との差が 1e-9 以下は境界とみなす。応答の値をそのまま境界にしてよい)",
            },
            {
                "op": "kind_is",
                "args": {"value": "|".join(_brep_geometry.EDGE_KINDS)},
                "doc": "辺の種別が value と一致する(kernel.classify_edge)",
            },
            {
                "op": "on_boundary_of_face",
                "args": {"face": "int (Body局所・1始まり)"},
                "doc": "指定面の縁の辺すべて。面に空いた穴の縁も含む",
            },
            {
                "op": "on_outer_boundary_of_face",
                "args": {"face": "int (Body局所・1始まり)"},
                "doc": "指定面の外周(outer wire)の辺だけ。穴の縁は含まない",
            },
            _WITHIN_DOC,
        ],
        "entity": [
            {
                "op": "kind_is",
                "args": {"value": "|".join(_sketch.ENTITY_KINDS)},
                "doc": "図形の種別が value と一致する",
            },
            {
                "op": "param_eq",
                "args": {"name": "str (diameter / width / cx など、表の列名)", "value": "number"},
                "doc": "図形の値 name が value と等しい(差が 1e-6 以下)。長方形の位置は中心 cx,cy(基準の角 x,y でも指せる)。そのキーを持たない図形は対象外。kind_is と併用したときはその種別のキーでなければ断る",
            },
            {
                "op": "within",
                "args": {"axis": "X|Y (スケッチの座標)", "min": "number", "max": "number"},
                "doc": "図形がその軸で min〜max に収まる(端は含む。min・max の片方は省ける)",
            },
        ],
    }


_WITHIN_DOC = {
    "op": "within",
    "args": {"axis": "X|Y|Z", "min": "number", "max": "number"},
    "doc": "その軸で min〜max に収まる(端は含み、1e-6 まではみ出してよい。min・max の片方は省ける。平面 Z=c の上なら min=max=c)",
}


# --------------------------------------------------------------------------------------
def _normalize_condition(kind: str, condition: dict) -> dict:
    if not isinstance(condition, dict):
        raise ValueError(f"where condition must be a dict, got {type(condition).__name__}")
    if "op" not in condition:
        raise ValueError("where condition is missing 'op'")
    op = condition["op"]
    allowed = _OPS_BY_KIND[kind]
    if op not in allowed:
        raise ValueError(f"op {op!r} is not valid for kind {kind!r}")

    if op == "normal_dot_gt":
        if "axis" not in condition:
            raise ValueError("condition is missing 'axis'")
        axis = _normalize_axis(condition["axis"])
        value = _require_number(condition, "value")
        return {"op": op, "axis": list(axis), "value": value}
    if op == "area_gt":
        return {"op": op, "value": _require_number(condition, "value")}
    if op == "kind_is":
        if "value" not in condition:
            raise ValueError("condition is missing 'value'")
        value = condition["value"]
        if not isinstance(value, str):
            raise ValueError(f"'value' for kind_is must be a str, got {type(value).__name__}")
        known = {
            "face": _brep_geometry.FACE_KINDS,
            "edge": _brep_geometry.EDGE_KINDS,
            "entity": _sketch.ENTITY_KINDS,
        }[kind]
        if value not in known:
            raise ValueError(f"unknown kind value: {value!r}")
        return {"op": op, "value": value}
    if op == "parallel_to":
        if "axis" not in condition:
            raise ValueError("condition is missing 'axis'")
        axis = _normalize_axis(condition["axis"])
        return {"op": op, "axis": list(axis)}
    if op in ("length_gt", "length_lt"):
        return {"op": op, "value": _require_number(condition, "value")}
    if op == "within":
        return _normalize_within(kind, condition)
    if op == "param_eq":
        name = condition.get("name")
        if not isinstance(name, str):
            raise ValueError(f"param_eq needs 'name' as a str, got {type(name).__name__}")
        known = sorted({key for entity_kind in _sketch.ENTITY_KINDS for key in _sketch.entity_param_names(entity_kind)})
        if name not in known:
            raise ValueError(f"unknown param name: {name!r} (one of {known})")
        return {"op": op, "name": name, "value": _require_number(condition, "value")}
    if op in _FACE_EDGES:
        if "face" not in condition:
            raise ValueError(f"{op} is missing 'face'")
        face = condition["face"]
        if isinstance(face, bool) or not isinstance(face, int):
            raise ValueError(f"'face' must be an int, got {type(face).__name__}")
        return {"op": op, "face": int(face)}
    raise ValueError(f"unhandled op: {op!r}")


def _normalize_within(kind: str, condition: dict) -> dict:
    axes = ("X", "Y") if kind == "entity" else ("X", "Y", "Z")
    axis = condition.get("axis")
    if axis not in axes:
        where = " (a sketch entity is 2D: X and Y are the sketch's own x and y)" if kind == "entity" else ""
        raise ValueError(f"within needs 'axis' as one of {list(axes)}, got {axis!r}{where}")
    if "min" not in condition and "max" not in condition:
        raise ValueError("within needs 'min', 'max' or both")
    normalized = {"op": "within", "axis": axis}
    for bound in ("min", "max"):
        if bound in condition:
            normalized[bound] = _finite_number(condition[bound], f"'{bound}'")
    if "min" in normalized and "max" in normalized and normalized["min"] > normalized["max"]:
        raise ValueError(f"within has min > max: {normalized['min']} > {normalized['max']}")
    return normalized


def _check_param_names(where: Sequence[dict]) -> None:
    """`kind_is` と `param_eq` を併せたとき、その種別に無いキーを断る(円の `radius` は黙って0件になる。円は `diameter`)。"""
    kinds = {condition["value"] for condition in where if condition["op"] == "kind_is"}
    if len(kinds) != 1:
        return
    (entity_kind,) = kinds
    keys = _sketch.entity_param_names(entity_kind)
    for condition in where:
        if condition["op"] == "param_eq" and condition["name"] not in keys:
            raise ValueError(f"{entity_kind} has no param {condition['name']!r} (one of {list(keys)})")


def _require_number(condition: dict, name: str) -> float:
    if name not in condition:
        raise ValueError(f"condition is missing '{name}'")
    return _finite_number(condition[name], f"'{name}'")


def _finite_number(value, what: str) -> float:
    """真偽値・文字列でない有限の数だけを通す(`float()` 任せだと `"1"`・`True` が数として通り、`inf`・`nan` は比較が常に偽/真になる)。"""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{what} must be a number, got {type(value).__name__}")
    try:
        number = float(value)
    except OverflowError:
        raise ValueError(f"{what} is too large to be a number: {value!r}") from None
    if not math.isfinite(number):
        raise ValueError(f"{what} must be finite, got {value!r}")
    return number


def _normalize_axis(axis) -> Tuple[float, float, float]:
    if isinstance(axis, str):
        if axis not in AXES:
            raise ValueError(f"unknown axis: {axis!r}")
        return AXES[axis]
    if isinstance(axis, (list, tuple)) and len(axis) == 3:
        vector = tuple(_finite_number(component, "axis component") for component in axis)
        # 2乗の和は 1e154 を超える成分で溢れる(OverflowError)。`hypot` は溢れない。
        magnitude = math.hypot(*vector)
        if magnitude <= 0:
            raise ValueError("axis vector must be non-zero")
        if not math.isfinite(magnitude):
            raise ValueError(f"axis vector is too large to normalize: {axis!r}")
        return (vector[0] / magnitude, vector[1] / magnitude, vector[2] / magnitude)
    raise ValueError(f"axis must be X/Y/Z or a 3-vector, got {axis!r}")


def _target_bodies(doc: Document, body_id, where: Sequence[dict]) -> list:
    """走査対象のBody列。不可視は除外。明示指定の契約は `_visible_body` と同じ。

    **メッシュボディは「名指ししたら断る / 導出した集合からは黙って外す」**。

    - `body` を明示されたら断る(`meshbody.reject`)。黙って0件を返すと、AIは「条件に合う辺が
      無かった」と読んで条件を緩める側へ動く(実際には辺という概念が無い)。
    - `body` を省略されたら黙って外す。走査集合は導出で、断ると最適化結果のメッシュが
      1つあるだけで述語による選択が丸ごと使えなくなる。
    """
    from .selection import _visible_body

    if body_id is not None:
        body = _visible_body(doc, body_id)
        if body.mesh is not None:
            meshbody.reject(body, "述語で面や辺を絞る")
        return [body]

    # メッシュボディを先に外してから単一Body検査へ掛ける(後だと可視メッシュ1つで断られる)。
    mesh_ids = {body.id for body in doc.bodies if body.mesh is not None}
    visible_ids = [
        candidate for candidate in selectable_bodies(doc) if candidate not in mesh_ids
    ]
    relation = next((condition["op"] for condition in where if condition["op"] in _FACE_EDGES), None)
    if relation is not None and len(visible_ids) != 1:
        # 0件と複数件で言うことを変える(0件は `body` を明示しても解決しない)。
        raise ValueError(
            f"{relation} needs a visible body to count faces on, "
            "but no body is visible (set_visible で表示してから選ぶこと)"
            if not visible_ids
            else f"{relation} needs an explicit 'body' when multiple bodies are "
            f"visible (visible: {visible_ids})"
        )
    id_set = set(visible_ids)
    return [body for body in doc.bodies if body.id in id_set]


def _within(low: float, high: float, condition: dict) -> bool:
    if "min" in condition and low < condition["min"] - WITHIN_TOLERANCE:
        return False
    if "max" in condition and high > condition["max"] + WITHIN_TOLERANCE:
        return False
    return True


def _attach_bounds(items: list, shape, kind: str, where: Sequence[dict]) -> None:
    """`within` があるときだけ、各項目へ境界箱 `bounds` を足す(箱は全面・全辺を測るので、要らなければ取らない)。"""
    if not any(condition["op"] == "within" for condition in where):
        return
    for item, bounds in zip(items, query.subshape_bounds(shape, kind)):
        item["bounds"] = bounds


def _shape_within(item: dict, condition: dict) -> bool:
    bounds = item["bounds"]
    if bounds is None:
        return False
    axis = "XYZ".index(condition["axis"])
    return _within(bounds[axis], bounds[axis + 3], condition)


def _match_faces(body, where: Sequence[dict]) -> List[dict]:
    faces = query.describe_faces(body.shape)
    _attach_bounds(faces, body.shape, "face", where)
    matched = []
    for face in faces:
        if all(_face_matches(face, condition) for condition in where):
            matched.append(
                {
                    "body": body.id,
                    "kind": "face",
                    "index": face["index"],
                }
            )
    return matched


def _match_edges(body, where: Sequence[dict]) -> List[dict]:
    edges = query.describe_edges(body.shape)
    _attach_bounds(edges, body.shape, "edge", where)
    boundary_sets = _boundary_sets(body, where)
    matched = []
    for edge in edges:
        if all(_edge_matches(edge, condition, boundary_sets) for condition in where):
            matched.append(
                {
                    "body": body.id,
                    "kind": "edge",
                    "index": edge["index"],
                }
            )
    return matched


def _boundary_sets(body, where: Sequence[dict]) -> dict:
    """関係述語の (op, 面添字) → 辺の集合。評価前に全件を解決して範囲外を落とす。"""
    resolved = {}
    for condition in where:
        op = condition["op"]
        if op not in _FACE_EDGES:
            continue
        face_index = condition["face"]
        try:
            resolved[op, face_index] = set(_FACE_EDGES[op](body.shape, face_index))
        except ValueError as error:
            # 有効な範囲まで言う(`selection._select_shape` と揃える)。
            raise ValueError(
                f"{op} face out of range: {face_index} "
                f"(1..{_brep_topology.face_count(body.shape)} on body {body.id!r})"
            ) from error
    return resolved


def _face_matches(face: dict, condition: dict) -> bool:
    op = condition["op"]
    if op == "normal_dot_gt":
        axis = condition["axis"]
        normal = face["normal"]
        return (
            normal[0] * axis[0] + normal[1] * axis[1] + normal[2] * axis[2]
            > condition["value"] + BOUNDARY_TOLERANCE
        )
    if op == "area_gt":
        return face["area"] > condition["value"] + BOUNDARY_TOLERANCE
    if op == "kind_is":
        return face["kind"] == condition["value"]
    if op == "within":
        return _shape_within(face, condition)
    raise ValueError(f"unhandled face op: {op!r}")


def _edge_matches(edge: dict, condition: dict, boundary_sets: dict) -> bool:
    op = condition["op"]
    if op == "parallel_to":
        return _is_parallel(edge, condition["axis"])
    if op == "length_gt":
        return edge["length"] > condition["value"] + BOUNDARY_TOLERANCE
    if op == "length_lt":
        return edge["length"] < condition["value"] - BOUNDARY_TOLERANCE
    if op == "kind_is":
        return edge["kind"] == condition["value"]
    if op in _FACE_EDGES:
        return edge["index"] in boundary_sets[op, condition["face"]]
    if op == "within":
        return _shape_within(edge, condition)
    raise ValueError(f"unhandled edge op: {op!r}")


def _match_entities(doc: Document, sketch_id, where: Sequence[dict]) -> List[dict]:
    """図形の述語。順序は「`doc.sketches` の順 × スケッチの中の並び(作成順)」。参照は `select_sketch_entity` で作る
    (点の図形は `point: "cx"` を指す。画面のクリックと同じ形にしないと、同じ点が別の項目として2度入る)。"""
    from .selection import _visible_sketch, select_sketch_entity

    if sketch_id is not None:
        sketches = [_visible_sketch(doc, sketch_id)]
    else:
        sketches = [sketch for sketch in doc.sketches if sketch.visible]
    matched = []
    for sketch in sketches:
        for entity in sketch.entities:
            if all(_entity_matches(entity, condition) for condition in where):
                matched.append(select_sketch_entity(doc, sketch.id, entity.id))
    return matched


def _entity_matches(entity, condition: dict) -> bool:
    op = condition["op"]
    if op == "kind_is":
        return entity.kind == condition["value"]
    if op == "param_eq":
        value = _sketch.entity_param_value(entity.kind, entity.params, condition["name"])
        return value is not None and abs(value - condition["value"]) <= PARAM_TOLERANCE
    if op == "within":
        u_min, u_max, v_min, v_max = _kernel_sketch.entities_extent_2d(
            [{"kind": entity.kind, "params": entity.params}]
        )
        if condition["axis"] == "X":
            return _within(u_min, u_max, condition)
        return _within(v_min, v_max, condition)
    raise ValueError(f"unhandled entity op: {op!r}")


def _is_parallel(edge: dict, axis: Sequence[float]) -> bool:
    # 弦(始点→終点)は直線のときだけ辺の向き。半円・アーチは弦が軸に揃っても直線の辺ではない。
    if edge["kind"] != "line":
        return False
    start, end = edge["start"], edge["end"]
    direction = (end[0] - start[0], end[1] - start[1], end[2] - start[2])
    magnitude = math.sqrt(direction[0] ** 2 + direction[1] ** 2 + direction[2] ** 2)
    if magnitude <= 0:
        return False
    unit = (direction[0] / magnitude, direction[1] / magnitude, direction[2] / magnitude)
    dot = abs(unit[0] * axis[0] + unit[1] * axis[1] + unit[2] * axis[2])
    return abs(dot - 1.0) <= PARALLEL_TOLERANCE

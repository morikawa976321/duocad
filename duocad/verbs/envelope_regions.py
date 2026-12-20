"""verb `envelope_regions` — 選択した複数の領域を、へこみに沿って包む**単一の閉じた領域線**をスケッチに描く。

結果 = D(offset)( D(-radius)( D(radius)(選択領域の和集合) ) )。D(r) は半径 r の円との
ミンコフスキー和(負は縮小)。前半の D(-radius)∘D(radius) はクロージングで、幅 2*radius 未満の
隙間とへこみを埋め、それより広いへこみには沿う(凸包ではない)。`offset` は正で外へ・負で内へ。
幾何は `kernel_envelope.envelope_faces`。楕円・ベジエの辺は、先に誤差 `kernel_envelope.FIT_TOLERANCE` 以下の円弧の列に直して
から包むので、出力の辺は線分と円弧だけになる(形の変わらなかった楕円は元の楕円に戻し、R = d = 0 なら元の辺のまま)。
2辺以上の1周は、閉曲線の図形(`path`)1つにまとめる。穴のある結果は、外周と穴で別々の図形になる。

- 結果の面がちょうど1枚のときだけ成功する。内側に穴を持つ1枚も単一とみなす。2枚以上は分裂
  として、何個に分かれたかを添えて ValueError。**必要な radius・offset の最小値は求めない**。
- 空になったら(offset < 0 が大きすぎる)別の文で ValueError。
- 描き足す先は選択領域が属する**同じスケッチ**で、元の領域の線は残す。複数のスケッチにまたがる
  選択は ValueError(領域はスケッチごとに別平面で、包む平面が決まらない)。
- **ログには解決済みの図形の数値を載せる**。redo / replay は領域を引き直さず、記録した図形を
  記録した ID でそのまま足す(領域の添字は後の編集で指す先が変わりうるため。`mirror_sketch` と同じ)。

**OCP / build123d を直接importしない**。
"""
from __future__ import annotations

import math
from typing import List, Sequence, Tuple

from .. import kernel_envelope, kernel_sketch
from ..document import Document
from ..oplog import Operation, register_verb
from .. import selection
from ..entry import entry
from ..region import RegionRef, _regions_detailed
from ._common import editable_sketch
from ..sketch import (
    add_entities,
    get_sketch,
    new_entity_id,
    remove_entities,
    require_valid_params,
)

VERB_ENVELOPE_REGIONS = "envelope_regions"

#: `radius` と `offset` の絶対値の上限[mm]。OCCT の2Dオフセットは距離に比例して重く(2026-10-18 実測: 1e6 で約 1.7 秒、
#: 1e7 で約 17〜28 秒、1e8 は 70 秒でも戻らない)、`radius` が 2 の冪の巨大値(2^49・2^50・2^51・2^53)だと
#: `BRepOffsetAPI_MakeOffset` が access violation でプロセスごと落ちる。100 km は実用の寸法をはるかに超える。
MAX_DISTANCE = 1e5


def boundary_entities(
    doc: Document, sketch_id: str, piece: object, fitted_centers: Sequence[Tuple[float, float]]
) -> List[dict]:
    """包んだ面1枚の境界のスケッチ図形。閉曲線1本(外周・穴)につき1つで、2辺以上なら閉曲線の図形(`path`)にする。
    `approximated` は、曲線を直した円弧(中心が `fitted_centers` にある)などの近似した区間の数。スケッチの楕円と一致する
    1周は、その楕円に戻す(R だけで d=0 のときに形の変わらなかった楕円など)。"""
    sketch = get_sketch(doc, sketch_id)
    ellipses = [dict(entity.params) for entity in sketch.entities if entity.kind == "ellipse"]
    entities: List[dict] = []
    for loop in kernel_sketch.face_boundary_loops(sketch.plane, piece, ellipses):
        approximated = sum(1 for entity in loop if entity.get("approximated") or _is_fitted(entity, fitted_centers))
        plain = [{"kind": entity["kind"], "params": dict(entity["params"])} for entity in loop]
        made = plain[0] if len(plain) == 1 else {"kind": "path", "params": {"segments": plain}}
        entities.append({**made, "approximated": approximated})
    return entities


def _is_fitted(entity: dict, fitted_centers: Sequence[Tuple[float, float]]) -> bool:
    if entity["kind"] != "arc":
        return False
    center = (entity["params"]["cx"], entity["params"]["cy"])
    return any(math.dist(center, fitted) < 1.0e-6 for fitted in fitted_centers)


def envelope_pieces(
    doc: Document,
    regions: Sequence[RegionRef],
    radius: float = 0.0,
    offset: float = 0.0,
) -> Tuple[str, kernel_envelope.Envelope]:
    """`regions` を包んだ結果と、それが属するスケッチIDを返す。文書は変えない。

    面の数は判定しない(分裂・消失の判定は呼び出し側。プレビューは分裂した形も見せる)。
    """
    radius, offset = float(radius), float(offset)
    if not (math.isfinite(radius) and math.isfinite(offset)):
        raise ValueError(f"envelope_regions: radius と offset は有限の数値(radius={radius!r}, offset={offset!r})")
    if radius < 0.0:
        raise ValueError(f"envelope_regions: radius は 0 以上(追従半径。got {radius!r})")
    if radius > MAX_DISTANCE or abs(offset) > MAX_DISTANCE:
        raise ValueError(
            f"envelope_regions: radius と offset の絶対値は {MAX_DISTANCE:g} mm 以下(radius={radius!r}, offset={offset!r})"
        )
    refs = list(regions)
    if not refs:
        raise ValueError("envelope_regions requires at least one region")
    sketch_ids = sorted({ref.sketch for ref in refs})
    if len(sketch_ids) > 1:
        raise ValueError(
            f"envelope_regions takes regions of a single sketch, got {sketch_ids!r} "
            "(選択が複数のスケッチにまたがっている。包む領域は同じスケッチのものだけ)"
        )
    sketch_id = sketch_ids[0]
    editable_sketch(doc, sketch_id)

    detailed = _regions_detailed(doc, sketch_id)
    faces: List = []
    for index in sorted({ref.index for ref in refs}):
        match = next((item for item in detailed if item["index"] == index), None)
        if match is None:
            raise ValueError(f"region index out of range: {index} (sketch {sketch_id!r})")
        faces.append(match["face"])

    sketch = get_sketch(doc, sketch_id)
    return sketch_id, kernel_envelope.envelope_faces(sketch.plane, faces, radius, offset)


def envelope_regions(
    doc: Document,
    regions: Sequence[RegionRef],
    radius: float = 0.0,
    offset: float = 0.0,
) -> Operation:
    """`regions`(1つのスケッチの領域)を包んだ単一の領域線を、同じスケッチへ足す。

    失敗したときは文書にもログにも何も残さない。
    """
    radius, offset = float(radius), float(offset)
    refs = list(regions)
    sketch_id, envelope = envelope_pieces(doc, refs, radius, offset)
    pieces = envelope.pieces
    if not pieces:
        raise ValueError("オフセットで領域が消えます。d を 0 に近づけてください")
    if len(pieces) > 1:
        raise ValueError(f"{len(pieces)} 個に分かれます。R か d を大きくしてください")

    sketch = get_sketch(doc, sketch_id)
    entities = boundary_entities(doc, sketch_id, pieces[0], envelope.fitted_centers)
    for entity in entities:
        require_valid_params(entity["kind"], entity["params"])
    created = add_entities(
        doc,
        [(sketch, new_entity_id(doc), entity["kind"], dict(entity["params"])) for entity in entities],
    )

    return doc.log.append(
        VERB_ENVELOPE_REGIONS,
        {
            "sketch_id": sketch_id,
            "regions": [ref.to_dict() for ref in refs],
            "radius": radius,
            "offset": offset,
            "entities": [{"kind": e["kind"], "params": dict(e["params"])} for e in entities],
            "created": created,
            "approximated": sum(e["approximated"] for e in entities),
        },
    )


def _do_envelope_regions(document: Document, operation: Operation) -> None:
    """redo / replay: 記録された図形を、記録されたIDで足し直す(ログには触らない)。"""
    args = operation.args
    sketch = get_sketch(document, args["sketch_id"])
    add_entities(
        document,
        [
            (sketch, entity_id, entity["kind"], dict(entity["params"]))
            for entity_id, entity in zip(args["created"], args["entities"])
        ],
    )


def _undo_envelope_regions(document: Document, operation: Operation) -> None:
    """undo: 足した図形だけを消す(元の領域の線は触らない)。"""
    remove_entities(document, operation.args["created"], sketch_id=operation.args["sketch_id"])


register_verb(
    VERB_ENVELOPE_REGIONS,
    do=_do_envelope_regions,
    undo=_undo_envelope_regions,
)


# --------------------------------------------------------------------------------------
# 入口(`duocad/entry.py`) —— 対象を選択から取り、上の verb を掛け、応答に載せるものを返す
# --------------------------------------------------------------------------------------
def selected_regions(document: Document) -> List[RegionRef]:
    """選択の領域(確定とプレビューが同じ取り方をする)。"""
    return [RegionRef.from_dict(item) for item in selection.require_selected(document, "region")]


@entry(VERB_ENVELOPE_REGIONS)
def _enter_envelope_regions(document: Document, radius: float = 0.0, offset: float = 0.0) -> dict:
    args = envelope_regions(document, selected_regions(document), float(radius), float(offset)).args
    return {
        "radius": args["radius"],
        "offset": args["offset"],
        "created": list(args["created"]),
        "sketch_ids": [args["sketch_id"]],
        "approximated": args["approximated"],
    }

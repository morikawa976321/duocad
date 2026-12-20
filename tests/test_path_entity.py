"""閉曲線の図形 `path` の契約 —— 線・円弧・ベジエの1周を1つの図形として持ち、区間をばらばらの図形として足したときと同じ形を作る。"""
from __future__ import annotations

import copy
import json
import math

import pytest

from duocad import brep_topology, kernel, kernel_sketch, predicates, selection, sketch
from duocad.document import Document
from duocad.mcp_server import DocumentTools
from duocad.oplog import OpLog, verb_handler
from duocad.region import expanded_entities, region_ref, regions
from duocad.server import Session
from duocad.verbs import (
    envelope_regions,
    extrude,
    loft,
    mirror_sketch_entities,
    move_sketch_entities,
    pattern_circular,
    pattern_rectangular,
    project_outline,
    revolve,
)
from document_support import replay_through_json
from session_support import select as _select


def _arc(cx: float, cy: float, start: float) -> dict:
    return {"kind": "arc", "params": {"cx": cx, "cy": cy, "radius": 2.0, "start_deg": start, "end_deg": start + 90.0}}


def _line(x0: float, y0: float, x1: float, y1: float) -> dict:
    return {"kind": "line", "params": {"x0": x0, "y0": y0, "x1": x1, "y1": y1}}


#: 角の1つだけ丸めず、1辺をふくらんだベジエにした 20×10 の枠(対称でないので、向きや中心の取り違えが形に出る)。
SEGMENTS = [
    _line(2.0, 0.0, 20.0, 0.0),
    _line(20.0, 0.0, 20.0, 8.0),
    _arc(18.0, 8.0, 0.0),
    {"kind": "bezier", "params": {"x0": 18.0, "y0": 10.0, "cx1": 12.0, "cy1": 14.0, "cx2": 8.0, "cy2": 14.0, "x1": 2.0, "y1": 10.0}},
    _arc(2.0, 8.0, 90.0),
    _line(0.0, 8.0, 0.0, 2.0),
    _arc(2.0, 2.0, 180.0),
]


def _document(*entities: dict) -> tuple:
    doc = Document()
    sketch_id = sketch.sketch_create(doc, "XY")
    for index, entity in enumerate(entities):
        sketch.get_sketch(doc, sketch_id).entities.append(
            sketch.Entity(id=f"e{index}", kind=entity["kind"], params=copy.deepcopy(entity["params"]))
        )
    return doc, sketch_id


def _path(segments=SEGMENTS) -> dict:
    return {"kind": "path", "params": {"segments": segments}}


def _areas(doc: Document, sketch_id: str) -> list:
    return [region.area for region in regions(doc, sketch_id)]


def _entities(doc: Document, sketch_id: str) -> list:
    return [(entity.id, entity.kind, copy.deepcopy(entity.params)) for entity in sketch.get_sketch(doc, sketch_id).entities]


# --------------------------------------------------------------------------- envelope_regions が作る形
def _enveloped(session: Session, radius: float, offset: float, *, ring: bool = False) -> tuple:
    sketch_id = session.sketch_create("XY")["sketch_id"]
    if ring:  # 穴は R で埋まらない大きさ。枠の方が穴より広いので、領域の1番は枠
        session.add_rectangle(sketch_id, [0.0, 0.0], 30.0, 20.0)
        session.add_rectangle(sketch_id, [5.0, 5.0], 20.0, 10.0)
    else:
        session.add_rectangle(sketch_id, [0.0, 0.0], 10.0, 10.0)
        session.add_rectangle(sketch_id, [12.0, 3.0], 10.0, 10.0)
    count = 1 if ring else 2
    _select(session, [{"sketch": sketch_id, "index": index} for index in range(1, count + 1)])
    applied = session.envelope_regions(radius, offset)
    made = [entity for entity in sketch.get_sketch(session.document, sketch_id).entities if entity.id in applied["created"]]
    return sketch_id, applied, made


def test_one_closed_curve_is_one_path(session: Session) -> None:
    """落ちたら、包んだ線がまた辺の数だけの図形に戻り、1回のクリックで選べない。"""
    _, applied, made = _enveloped(session, 2.0, 1.5)
    assert [entity.kind for entity in made] == ["path"]
    assert applied["created"] == [made[0].id] and applied["approximated"] == 0
    segments = made[0].params["segments"]
    assert len(segments) > 4 and {seg["kind"] for seg in segments} == {"line", "arc"}


def test_a_hole_is_a_path_of_its_own(session: Session) -> None:
    """落ちたら、外周と穴が1つの図形に混ざり、穴だけを消せない。"""
    sketch_id, _, made = _enveloped(session, 1.0, 1.0, ring=True)
    assert [entity.kind for entity in made] == ["path", "path"]
    alone = kernel_sketch.sketch_regions({"kind": "base", "name": "XY"}, [{"kind": e.kind, "params": e.params} for e in made])
    assert len(alone) == 2, "外周と穴で、枠と中の2領域"


def test_an_old_log_with_separate_entities_replays_as_it_was(session: Session) -> None:
    """落ちたら、ばらばらの図形を足していた保存ファイルが別の図形で開く(後ろの操作が指す ID が無くなる)。"""
    sketch_id, applied, made = _enveloped(session, 2.0, 1.5)
    log = json.loads(session.document.log.to_json())
    (entry,) = [item for item in log["operations"] if item["verb"] == "envelope_regions"]
    flat = copy.deepcopy(made[0].params["segments"])
    entry["args"]["entities"] = flat
    entry["args"]["created"] = [f"old-{index}" for index in range(len(flat))]
    restored = Document()
    restored.log = OpLog.from_json(json.dumps(log))
    restored.log.replay(restored)
    old = [entity for entity in sketch.get_sketch(restored, sketch_id).entities if entity.id.startswith("old-")]
    assert [{"kind": entity.kind, "params": entity.params} for entity in old] == flat
    assert _areas(restored, sketch_id) == pytest.approx(_areas(session.document, sketch_id))


def test_the_outline_projection_still_gives_separate_entities(session: Session) -> None:
    """落ちたら、包む verb のためのまとめ方が、輪郭の投影の結果まで変えている。"""
    sketch_id = session.sketch_create("XY")["sketch_id"]
    session.add_rectangle(sketch_id, [0.0, 0.0], 10.0, 6.0)
    body_id = extrude(session.document, [region_ref(sketch_id, 1)], 5.0, mode="new").args["body_id"]
    other = session.sketch_create("XY")["sketch_id"]
    project_outline(session.document, other, [body_id])
    assert [entity.kind for entity in sketch.get_sketch(session.document, other).entities] == ["line"] * 4


# --------------------------------------------------------------------------- ばらばらの図形と同じ形
def test_a_path_makes_the_same_region_and_solid_as_its_segments() -> None:
    """落ちたら、同じ線を1つにまとめただけで領域の面積か、押し出した面・辺・頂点の数が変わる。"""
    counts = []
    for entities in ([_path()], SEGMENTS):
        doc, sketch_id = _document(*entities)
        (area,) = _areas(doc, sketch_id)
        extrude(doc, [region_ref(sketch_id, 1)], 5.0, mode="new")
        shape = doc.bodies[0].shape
        counts.append((area, *(len(brep_topology._subshape_map(shape, kind)) for kind in ("face", "edge", "vertex"))))
    assert counts[0] == pytest.approx(counts[1], abs=1e-9)


def test_the_bounds_are_tight_for_people_and_unchanged_for_region_detection() -> None:
    """落ちたら、AI に見せる範囲が円弧の円全体・ベジエの制御点まで広いか、領域検出の箱がばらばらの図形と違う。"""
    assert kernel_sketch.entities_extent_2d([_path()]) == pytest.approx(kernel_sketch.entities_extent_2d(SEGMENTS))
    assert kernel_sketch.entities_extent_2d([_path()]) == pytest.approx((0.0, 20.0, 0.0, 13.0))
    assert kernel_sketch._entities_bbox_2d([_path()]) == kernel_sketch._entities_bbox_2d(SEGMENTS)


# --------------------------------------------------------------------------- 編集
def _edit_translate(doc, sketch_id):
    move_sketch_entities(doc, [{"sketch": sketch_id, "entity": "e0"}], 30.0, -4.0)


def _edit_rotate(doc, sketch_id):
    move_sketch_entities(doc, [{"sketch": sketch_id, "entity": "e0"}], mode="rotate", angle=25.0, center=[3.0, 1.0])


def _edit_copy(doc, sketch_id):
    move_sketch_entities(doc, [{"sketch": sketch_id, "entity": "e0"}], 30.0, 0.0, copy=True)


def _edit_mirror(doc, sketch_id):
    mirror_sketch_entities(doc, [{"sketch": sketch_id, "entity": "e0"}], {"sketch": sketch_id, "entity": "axis"})


def _edit_rectangular(doc, sketch_id):
    pattern_rectangular(doc, sketch_id, ["e0"], 30.0, 30.0, 2, 2)


def _edit_circular(doc, sketch_id):
    pattern_circular(doc, sketch_id, ["e0"], (60.0, 0.0), 4)


def _edit_circular_keeping_orientation(doc, sketch_id):
    pattern_circular(doc, sketch_id, ["e0"], (60.0, 0.0), 4, rotate_copies=False)


@pytest.mark.parametrize(
    ("edit", "closed"),
    [(_edit_translate, 1), (_edit_rotate, 1), (_edit_copy, 2), (_edit_mirror, 2), (_edit_rectangular, 4), (_edit_circular, 4),
     (_edit_circular_keeping_orientation, 4)],
    ids=lambda value: value.__name__[6:] if callable(value) else "",
)
def test_every_edit_keeps_the_curve_closed_and_survives_undo_and_replay(session: Session, edit, closed: int) -> None:
    """落ちたら、編集した閉曲線が開く(領域が減る)か、undo → redo・再生で違う形になる。"""
    doc = session.document
    sketch_id = session.sketch_create("XY")["sketch_id"]
    sk = sketch.get_sketch(doc, sketch_id)

    def seed(target):
        target.entities[:0] = [
            sketch.Entity(id="e0", kind="path", params=copy.deepcopy(_path()["params"])),
            sketch.Entity(id="axis", kind="line", params={"x0": -10.0, "y0": -50.0, "x1": -10.0, "y1": 50.0}),
        ]

    seed(sk)
    before = _entities(doc, sketch_id)
    (area,) = _areas(doc, sketch_id)
    edit(doc, sketch_id)
    after = _entities(doc, sketch_id)
    assert _areas(doc, sketch_id) == pytest.approx([area] * closed), "どの閉曲線も閉じたまま、面積も同じ"

    session.undo()
    assert _entities(doc, sketch_id) == before
    session.redo()
    assert _entities(doc, sketch_id) == after

    # 題材はログに載らないので、スケッチを作る操作だけ再生してから置く
    restored = Document()
    create, *edits = OpLog.from_json(doc.log.to_json()).entries
    verb_handler(create.verb).do(restored, create)
    seed(sketch.get_sketch(restored, sketch_id))
    for operation in edits:
        verb_handler(operation.verb).do(restored, operation)
    assert len(edits) == 1 and _entities(restored, sketch_id) == after


def test_the_edits_of_an_envelope_survive_replay_and_reopening(session: Session) -> None:
    """落ちたら、包んだ線を動かした文書を保存して開き直すと、形か図形の ID が変わる。"""
    sketch_id, _, (made,) = _enveloped(session, 2.0, 1.5)
    target = {"sketch": sketch_id, "entity": made.id, "point": None}
    _select(session, [target])
    session.move_sketch_entities(mode="rotate", angle=20.0, center=[1.0, 2.0])
    pattern_circular(session.document, sketch_id, [made.id], (80.0, 0.0), 3, rotate_copies=False)
    _select(session, [target])
    session.delete()
    expected = _entities(session.document, sketch_id)
    assert [kind for _, kind, _ in expected] == ["rectangle", "rectangle", "path", "path"]
    assert _entities(replay_through_json(session.document), sketch_id) == expected

    session.save_document("path.json")
    session.new_document()
    session.open_document("path.json")
    assert _entities(session.document, sketch_id) == expected


def test_a_copy_does_not_share_its_segments_with_the_original() -> None:
    """落ちたら、複製を動かすと元の閉曲線まで動く。"""
    doc, sketch_id = _document(_path())
    _edit_copy(doc, sketch_id)
    original, made = sketch.get_sketch(doc, sketch_id).entities
    move_sketch_entities(doc, [{"sketch": sketch_id, "entity": made.id}], 5.0, 5.0)
    assert original.params == _path()["params"]


def test_the_copy_limit_counts_segments() -> None:
    """落ちたら、閉曲線を1つと数えて、反復の上限が区間の数だけ緩む。"""
    doc, sketch_id = _document(_path())
    with pytest.raises(ValueError, match="多すぎる"):
        pattern_rectangular(doc, sketch_id, ["e0"], 30.0, 30.0, 20, 20)


#: 対称の中心。格子に乗らない値にする(座標の誤差が出る)。
PIVOT = (13.7, -4.21)


def _symmetric_ring(count: int, kind: str) -> tuple:
    """`PIVOT` のまわりに並べた `count` 個の図形を包んだ、`count` 回対称の閉曲線だけのスケッチ(1個は +Y の側)。"""
    ring = 20.0 if kind == "circle" else 8.0 + count
    sources = []
    for index in range(count):
        angle = 90.0 + 360.0 * index / count
        u, v = PIVOT[0] + ring * math.cos(math.radians(angle)), PIVOT[1] + ring * math.sin(math.radians(angle))
        if kind == "circle":
            sources.append({"kind": "circle", "params": {"cx": u, "cy": v, "diameter": 10.0}})
        else:
            sources.append({"kind": "ellipse", "params": {"cx": u, "cy": v, "width": 14.0, "height": 8.0, "angle": angle + 90.0}})
    doc, sketch_id = _document(*[{"kind": s["kind"], "params": s["params"]} for s in sources])
    entities = sketch.get_sketch(doc, sketch_id).entities
    for index, entity in enumerate(entities):
        entity.id = f"source{index}"
    envelope_regions(doc, [region_ref(sketch_id, index + 1) for index in range(count)], radius=40.0, offset=2.0)
    entities[:] = entities[count:]
    (made,) = entities
    assert made.kind == "path"
    return doc, sketch_id, made.id


@pytest.mark.parametrize("count, kind", [(3, "circle"), (4, "circle"), (5, "circle"), (6, "circle"), (4, "ellipse"), (6, "ellipse")])
def test_a_copy_onto_the_same_curve_is_refused(count: int, kind: str) -> None:
    """落ちたら、対称な閉曲線を自分の上へ重ねて複製でき、同じ線が黙って何本も重なる。"""
    doc, sketch_id, ring = _symmetric_ring(count, kind)
    target = [{"sketch": sketch_id, "entity": ring}]
    step = 360.0 / count
    with pytest.raises(ValueError, match="coincide"):
        pattern_circular(doc, sketch_id, [ring], PIVOT, count)
    with pytest.raises(ValueError, match="重なる"):
        move_sketch_entities(doc, target, mode="rotate", angle=step, center=list(PIVOT), copy=True)
    sketch.get_sketch(doc, sketch_id).entities.append(
        sketch.Entity(id="axis", kind="line", params={"x0": PIVOT[0], "y0": PIVOT[1], "x1": PIVOT[0], "y1": PIVOT[1] + 50.0})
    )
    with pytest.raises(ValueError):
        mirror_sketch_entities(doc, target, {"sketch": sketch_id, "entity": "axis"})
    assert len(sketch.get_sketch(doc, sketch_id).entities) == 2
    # 対称の角度からずれた複製は、重なりではない
    move_sketch_entities(doc, target, mode="rotate", angle=step + 1.0, center=list(PIVOT), copy=True)
    assert len(sketch.get_sketch(doc, sketch_id).entities) == 3


# --------------------------------------------------------------------------- 点
def test_a_point_of_a_path_can_be_measured_but_not_moved(session: Session) -> None:
    """落ちたら、閉曲線を1点だけ引っぱって開けるか、逆に端の位置を測れない。"""
    sketch_id, _, (made,) = _enveloped(session, 2.0, 1.5)
    index, line = next((i, seg) for i, seg in enumerate(made.params["segments"]) if seg["kind"] == "line")
    ends = [{"sketch": sketch_id, "entity": made.id, "point": f"{index}.{name}"} for name in ("x0", "x1")]
    _select(session, ends)
    p = line["params"]
    measured = session.measure()
    assert [item["position"] for item in measured["items"]] == [[p["x0"], p["y0"]], [p["x1"], p["y1"]]]
    assert measured["between"]["distance"] == pytest.approx(math.hypot(p["x1"] - p["x0"], p["y1"] - p["y0"]))

    before = _entities(session.document, sketch_id)
    for args in ({"dx": 1.0, "dy": 0.0}, {"mode": "rotate", "angle": 10.0, "center": [0.0, 0.0]}):
        with pytest.raises(ValueError, match="図形全体でしか動かせない"):
            session.move_sketch_entities(**args)
    assert _entities(session.document, sketch_id) == before


@pytest.mark.parametrize("point", ["x0", "0", "7.x0", "-1.x0", "0.y0", "0.cx", "2.radius", "3.cx1", "0.0.x0", "00.x0", "².x0", ""])
def test_a_point_name_that_is_not_on_the_path_is_refused(point: str) -> None:
    """落ちたら、無い区間・寸法・ベジエの制御点を点として受け、別の場所を測る。"""
    doc, sketch_id = _document(_path())
    with pytest.raises(ValueError):
        selection.select_sketch_entity(doc, sketch_id, "e0", point)


def test_the_points_of_a_path_serve_as_a_rotation_center_and_a_loft_tip() -> None:
    """落ちたら、閉曲線の端や円弧の中心を、回転の中心・ロフトの先端として指せない。"""
    doc, sketch_id = _document(_path(), _line(0.0, 0.0, 1.0, 0.0))
    center = {"sketch": sketch_id, "entity": "e0", "point": "2.cx"}
    move_sketch_entities(doc, [{"sketch": sketch_id, "entity": "e1"}], mode="rotate", angle=180.0, center_entity=center)
    assert sketch.entity_params(doc, sketch_id, "e1") == pytest.approx({"x0": 36.0, "y0": 16.0, "x1": 35.0, "y1": 16.0})
    with pytest.raises(ValueError, match="no default center"):
        move_sketch_entities(
            doc, [{"sketch": sketch_id, "entity": "e1"}], mode="rotate", angle=90.0, center_entity={"sketch": sketch_id, "entity": "e0"}
        )

    above = sketch.sketch_create(doc, {"kind": "offset", "base": {"kind": "base", "name": "XY"}, "distance": 10.0})
    sketch.get_sketch(doc, above).entities.append(sketch.Entity(id="tip", kind="path", params=copy.deepcopy(_path()["params"])))
    loft(doc, [region_ref(sketch_id, 1)], mode="new", end_point={"sketch": above, "entity": "tip", "point": "0.x0"})
    assert kernel.bounding_box(doc.bodies[0].shape)["max"][2] == pytest.approx(10.0)


def test_a_straight_segment_of_a_path_is_not_an_axis() -> None:
    """落ちたら、閉曲線を軸に指したとき、線を別に引けばよいことが断り文から分からない。"""
    doc, sketch_id = _document(_path(), _line(40.0, 0.0, 41.0, 0.0))
    axis = {"sketch": sketch_id, "entity": "e0"}
    with pytest.raises(ValueError, match="線分を別に引く"):
        mirror_sketch_entities(doc, [{"sketch": sketch_id, "entity": "e1"}], axis)
    with pytest.raises(ValueError, match="線分を別に引く"):
        revolve(doc, [region_ref(sketch_id, 1)], axis, 360.0)


# --------------------------------------------------------------------------- AI への応答
def test_the_ai_sees_one_row_per_path_and_reads_the_segments_by_measuring(session: Session) -> None:
    """落ちたら、閉曲線の区間が `describe_document` に並んで応答が膨らむか、区間の値を読む手が無い。"""
    sketch_id, _, (made,) = _enveloped(session, 2.0, 1.5)
    tools = DocumentTools(session)
    (listed,) = tools.describe_document()["sketches"]
    assert listed["entity_count"] == 3 and listed["by_kind"] == {"rectangle": 2, "path": 1}
    table = tools.describe_document(sketch_id=sketch_id, kinds=["path"])["entities"]["path"]
    assert table["cols"] == ["entity_id", "segments", "x_min", "y_min", "x_max", "y_max"]
    (row,) = table["rows"]
    assert row[:2] == [made.id, len(made.params["segments"])]
    assert row[2:] == pytest.approx([-1.5, -1.5, 23.5, 14.5])

    _select(session, [{"sketch": sketch_id, "entity": made.id, "point": None}])
    assert session.inspect_selection()["params"] == made.params


def test_a_path_is_selected_by_kind_and_extent_but_has_no_numbers_to_compare() -> None:
    """落ちたら、述語で閉曲線を選べないか、区間の列を数値と比べて落ちる。"""
    doc, sketch_id = _document(_path(), _line(0.0, 30.0, 1.0, 30.0))

    def ids(*where: dict) -> list:
        return [item["entity"] for item in predicates.evaluate(doc, {"kind": "entity", "where": list(where)})]

    assert ids({"op": "kind_is", "value": "path"}) == ["e0"]
    assert ids({"op": "within", "axis": "Y", "min": -1.0, "max": 13.5}) == ["e0"]
    assert ids({"op": "within", "axis": "Y", "min": -1.0, "max": 12.5}) == [], "ベジエのふくらみまで範囲に入る"
    assert ids({"op": "param_eq", "name": "x0", "value": 0.0}) == ["e1"]


# --------------------------------------------------------------------------- 不正な値
@pytest.mark.parametrize(
    "segments",
    [
        [],
        SEGMENTS[:1],
        [SEGMENTS[0], {"kind": "circle", "params": {"cx": 0.0, "cy": 0.0, "diameter": 1.0}}],
        [SEGMENTS[0], _path()],
        [SEGMENTS[0], _line(0.0, 0.0, math.inf, 0.0)],
        [SEGMENTS[0], _line(1.0, 1.0, 1.0, 1.0)],
    ],
    ids=["空", "1区間", "円", "入れ子", "無限大", "長さ0"],
)
def test_a_malformed_path_is_refused(segments: list) -> None:
    """落ちたら、壊れた区間を持つ閉曲線が文書に入り、描くか押し出すところで初めて落ちる。"""
    with pytest.raises(ValueError):
        sketch.require_valid_params("path", {"segments": segments})


def test_the_expanded_entities_carry_the_path_itself() -> None:
    """落ちたら、画面へ配る図形(`drawn`)で閉曲線が欠けるか、ばらける。"""
    doc, sketch_id = _document(_path())
    assert [(item["kind"], item["params"]) for item in expanded_entities(doc, sketch_id)] == [("path", _path()["params"])]

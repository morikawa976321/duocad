"""ボディ・スケッチ・図形の ID(`duocad/document.py` の `new_id`)。落ちたら、文書の中で同じ ID が2度振られるか、
undo・保存・開き直しのどこかで ID が振り直されている。"""
from __future__ import annotations

import json

from duocad.document import Document, new_body_id, note_ids_in_use
from duocad.optimization import OptimizationRun
from duocad.server import Session
from duocad.verbs import add_mesh_body
from session_support import pad, select


def _entity_ids(session: Session) -> list:
    return [entity.id for sketch in session.document.sketches for entity in sketch.entities]


def test_ids_count_per_kind_across_the_document(session: Session) -> None:
    pad(session, 10.0, 10.0, 5.0)
    pad(session, 10.0, 10.0, 5.0, corner=(20.0, 0.0))

    assert [body.id for body in session.document.bodies] == ["b1", "b2"]
    assert [sketch.id for sketch in session.document.sketches] == ["s1", "s2"]
    assert _entity_ids(session) == ["e1", "e2"]


def test_an_undone_id_is_not_reused_even_after_reopening(session: Session) -> None:
    sketch_id = session.sketch_create("XY")["sketch_id"]
    session.add_rectangle(sketch_id, [0.0, 0.0], 10.0, 10.0)
    session.undo()
    session.add_rectangle(sketch_id, [0.0, 0.0], 10.0, 10.0)
    session.save_document("ids.json")

    session.open_document("ids.json")
    session.add_circle(sketch_id, [30.0, 0.0], 4.0)

    assert _entity_ids(session) == ["e2", "e3"]


def test_a_file_saved_without_the_counters_does_not_hand_out_an_id_again(session: Session) -> None:
    """番号の欄を落とす保存(手で書いたファイル・番号を知らない版)を開いても、文書にある ID と重ならない。"""
    pad(session, 10.0, 10.0, 5.0)
    session.save_document("bare.json")
    path = session.models_dir / "bare.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload.pop("numbering")
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    session.open_document("bare.json")
    pad(session, 10.0, 10.0, 5.0, corner=(20.0, 0.0))

    assert [body.id for body in session.document.bodies] == ["b1", "b2"]
    assert _entity_ids(session) == ["e1", "e2"]


def test_a_deleted_id_that_undo_brings_back_is_not_handed_out_again(session: Session) -> None:
    """番号の欄を落とした保存で、開いたときに消えている図形の番号も使用済みにする(消したことを undo すると戻る)。"""
    sketch_id = session.sketch_create("XY")["sketch_id"]
    session.add_circle(sketch_id, [0.0, 0.0], 4.0)
    select(session, [{"sketch": sketch_id, "entity": _entity_ids(session)[0], "point": None}])
    session.delete()
    session.save_document("deleted.json")
    path = session.models_dir / "deleted.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload.pop("numbering")
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    session.open_document("deleted.json")
    session.undo()
    session.add_circle(sketch_id, [10.0, 0.0], 4.0)

    assert _entity_ids(session) == ["e1", "e2"]


def test_a_number_of_any_length_in_the_log_is_noted() -> None:
    """番号の桁数で走査から外すと、桁の増えた ID をもう一度振る。"""
    doc = Document()
    doc.log.append("add_solid_body", {"body_id": "b100000000000", "name": "b99999999999", "brep": "..."})

    note_ids_in_use(doc)

    assert new_body_id(doc) == "b100000000001"


def test_a_name_shaped_like_a_huge_id_does_not_stop_the_document_opening() -> None:
    """名前が ID の形で桁が `int` の上限を超えても、開くときの走査で例外にしない。"""
    doc = Document()
    doc.log.append("rename", {"target": "s1", "name": "b" + "1" * 4301, "previous": "スケッチ1"})

    note_ids_in_use(doc)

    assert new_body_id(doc) == "b1"


def test_a_result_moved_from_the_working_copy_keeps_its_id_to_itself() -> None:
    """形状最適化の作業コピーが振った ID を、結果を移した先の文書がもう一度振る(次に作るボディが重複で断られる)。"""
    doc = Document()
    triangle = ([0, 0, 0, 1, 0, 0, 0, 1, 0], [0, 1, 2])
    add_mesh_body(doc, *triangle, name="part")
    run = OptimizationRun(doc, None, None)
    add_mesh_body(run.work, *triangle, name="result")

    run.adopt_results()
    add_mesh_body(doc, *triangle, name="next")

    assert [body.id for body in doc.bodies] == ["b1", "b2", "b3"]

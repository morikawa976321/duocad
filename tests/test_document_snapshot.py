"""再生結果のスナップショット(`duocad/document_snapshot.py`、issue #309)。

落ちたら: 文書を開いたときの形・スケッチ・undo が、ログを再生して開いたときと違う(スナップショットが何かを落としている)か、
使ってはいけないスナップショット(ファイルが変わった・コードが違う・壊れている)を使っている。
"""
from __future__ import annotations

import io
import pickle
from pathlib import Path

import pytest

from duocad import document_snapshot, kernel, kernel_brep, query
from duocad.oplog import OpLog
from duocad.server import Session
from session_support import box, cylinder, pad, select

from duocad import brep_topology as _brep_topology


@pytest.fixture(autouse=True)
def _every_document_is_worth_a_snapshot(monkeypatch) -> None:
    """小さなテスト用の文書でも作る(本番は再生に 0.5 秒以上かかる文書だけ)。"""
    monkeypatch.setattr(document_snapshot, "MIN_BUILD_SECONDS", 0.0)


def _edge(session: Session, body_id: str, *, start: tuple, end: tuple) -> dict:
    for edge in query.describe_edges(session.document.get_body(body_id).shape):
        points = (tuple(edge["start"]), tuple(edge["end"]))
        if all(any(pytest.approx(want, abs=1e-6) == got for got in points) for want in (start, end)):
            return {"body": body_id, "kind": "edge", "index": edge["index"]}
    raise AssertionError(f"辺が無い: {start} - {end}")


def _shapes(session: Session) -> list:
    """ボディごとの形の写し(体積・面数・面の種別ごとの枚数・外接箱)。"""
    state = []
    for body in session.document.bodies:
        described = query.describe_shape(body.shape)
        bounds = kernel.bounding_box(body.shape, cache=None)
        state.append((
            body.id, body.name, body.visible,
            round(query.volume(body.shape), 6),
            _brep_topology.face_count(body.shape),
            tuple(sorted((kind, count) for kind, count in described["faces_by_type"].items() if count)),
            tuple(round(v, 6) for v in bounds["min"]), tuple(round(v, 6) for v in bounds["max"]),
        ))
    return state


def _build_document(session: Session, name: str) -> None:
    """押し出し・ブーリアン・面取り・フィレット・穴・別ボディの円柱を含む文書を作って保存する。"""
    target, _ = box(session)
    tool = pad(session, 10.0, 10.0, 30.0, corner=(15.0, 5.0))
    select(session, [{"body": tool.id, "kind": "body", "index": None}])
    session.boolean_body({"body": target.id, "kind": "body", "index": None}, "union")
    select(session, [_edge(session, target.id, start=(0.0, 0.0, 0.0), end=(0.0, 0.0, 20.0))])
    session.chamfer(2.0)
    select(session, [_edge(session, target.id, start=(15.0, 15.0, 30.0), end=(25.0, 15.0, 30.0))])
    session.fillet(1.5)
    cylinder(session, 4.0, 20.0, center=(10.0, 10.0), mode="cut")
    cylinder(session, 6.0, 10.0, center=(100.0, 0.0), mode="new")
    session.clear_selection()
    session.save_document(name)


def _open(models_dir: Path, name: str) -> Session:
    fresh = Session(0.2, models_dir=models_dir)
    fresh.open_document(name)
    return fresh


def _snapshot_file(models_dir: Path, name: str) -> Path:
    return models_dir / ".snapshots" / f"{name}.snap"


@pytest.fixture()
def no_replay(monkeypatch):
    """スナップショットから開けているなら、ログの再生は呼ばれない。"""

    def refuse(self, document) -> None:
        raise AssertionError("ログを再生した(スナップショットから開けなかった)")

    monkeypatch.setattr(OpLog, "replay", refuse)


def test_a_document_opened_by_replay_leaves_a_snapshot_the_next_open_reads_without_replaying(
    session: Session, monkeypatch
) -> None:
    """最初の再生の開きがスナップショットを残し、次は再生せずに同じ形・同じスケッチ・同じ配りものになる。"""
    _build_document(session, "chain.json")
    models = session.models_dir
    # 保存した時点でも書いている。再生の開きが作るところを見たいので消す。
    _snapshot_file(models, "chain.json").unlink()
    replayed = _open(models, "chain.json")
    assert _snapshot_file(models, "chain.json").exists()

    with monkeypatch.context() as patch:
        patch.setattr(OpLog, "replay", lambda self, document: pytest.fail("再生した"))
        restored = _open(models, "chain.json")

    assert _shapes(restored) == _shapes(replayed)
    assert [vars(sketch) for sketch in restored.document.sketches] == [vars(sketch) for sketch in replayed.document.sketches]
    assert dict(restored.document.parameters) == dict(replayed.document.parameters)
    assert vars(restored.document.optimize) == vars(replayed.document.optimize)
    assert restored.document.log.numbering() == replayed.document.log.numbering()
    assert restored.state_meta() == replayed.state_meta()
    assert not restored.store.snapshot_failures


def test_undo_and_redo_after_opening_from_a_snapshot_match_a_replayed_document(session: Session) -> None:
    """スナップショットから開いた文書を最後まで undo・redo して、各段の形が再生で開いた文書と一致する(undo 用の履歴は遅れて作る)。"""
    _build_document(session, "chain.json")
    models = session.models_dir
    _snapshot_file(models, "chain.json").unlink()  # 保存が書いた分。比べる側は再生で開く
    replayed = _open(models, "chain.json")
    from_snapshot = _open(models, "chain.json")
    # 比べる対象を、確かにスナップショットから開いたものにする。
    from duocad.verbs._common import HYDRATORS

    assert from_snapshot.document in HYDRATORS
    assert replayed.document not in HYDRATORS

    steps = 0
    while replayed.can_undo:
        replayed.undo()
        from_snapshot.undo()
        steps += 1
        assert _shapes(from_snapshot) == _shapes(replayed), f"undo {steps} 回目"
    assert steps == len(session.document.log.entries)
    assert from_snapshot.document not in HYDRATORS, "履歴を作った後は口が外れる"
    while replayed.document.log.can_redo:
        replayed.redo()
        from_snapshot.redo()
        assert _shapes(from_snapshot) == _shapes(replayed)


def test_an_edit_after_opening_from_a_snapshot_is_saved_with_a_snapshot_and_can_be_undone(session: Session) -> None:
    """開いた後の編集も自動保存と一緒に写しが預けられ、開き直した文書で編集前までの履歴を undo できる。"""
    _build_document(session, "chain.json")
    models = session.models_dir
    opened = _open(models, "chain.json")
    post = opened.document.bodies[-1]
    top = next(
        edge for edge in query.describe_edges(post.shape)
        if edge["kind"] == "circle" and pytest.approx(edge["start"][2], abs=1e-6) == 10.0
    )
    select(opened, [{"body": post.id, "kind": "edge", "index": top["index"]}])
    before_edit = _shapes(opened)
    opened.fillet(0.5)
    opened.clear_selection()
    after_edit = _shapes(opened)
    assert after_edit != before_edit

    reopened = _open(models, "chain.json")
    assert _shapes(reopened) == after_edit
    reopened.undo()
    assert _shapes(reopened) == before_edit
    reopened.undo()
    assert len(reopened.document.log.entries) == len(opened.document.log.entries) - 2


def test_a_snapshot_is_not_used_after_the_file_changes(session: Session, monkeypatch) -> None:
    """スナップショットを作った後にファイルが変わっていれば使わず(古い形を出さない)、捨てて再生で開く。"""
    _build_document(session, "chain.json")
    models = session.models_dir
    path = models / "chain.json"
    assert _snapshot_file(models, "chain.json").exists()
    other = _open(models, "chain.json")
    # 別の主体がファイルだけを書き換えた(スナップショットは前のまま)。
    other.store.write_document_file(path, other.document.log.to_file_chunks(created=12345.0))

    replayed = []
    original = OpLog.replay

    def spy(self, document) -> None:
        replayed.append(True)
        original(self, document)

    monkeypatch.setattr(OpLog, "replay", spy)
    reopened = _open(models, "chain.json")

    assert replayed, "再生で開いた"
    assert _shapes(reopened) == _shapes(other)
    # 再生で開いた後は、新しいファイルに合わせたスナップショットに置き換わっている。
    assert _snapshot_file(models, "chain.json").exists()


def test_a_corrupt_or_foreign_snapshot_falls_back_to_replay(session: Session) -> None:
    """壊れたスナップショットは捨てて再生で開く(文書は必ず開ける)。"""
    _build_document(session, "chain.json")
    models = session.models_dir
    expected = _shapes(_open(models, "chain.json"))
    for garbage in (b"", b"not a snapshot", b"DUOCADSNAP\n" + b"\x01" * 40):
        _snapshot_file(models, "chain.json").write_bytes(garbage)
        reopened = _open(models, "chain.json")
        assert _shapes(reopened) == expected
        assert _snapshot_file(models, "chain.json").exists(), "再生で開いた後に作り直される"


def test_a_snapshot_made_by_other_code_is_not_used(session: Session, monkeypatch) -> None:
    """コード(や OCP)の版が違うスナップショットは使わない(形状演算の結果が変わりうる)。"""
    _build_document(session, "chain.json")
    models = session.models_dir
    monkeypatch.setattr(document_snapshot, "code_fingerprint", lambda: "another-version")
    replayed = []
    original = OpLog.replay
    monkeypatch.setattr(OpLog, "replay", lambda self, document: (replayed.append(True), original(self, document)))
    _open(models, "chain.json")
    assert replayed


def test_hidden_bodies_come_back_visible_like_a_replayed_document(session: Session) -> None:
    """表示・非表示は保存の対象外(ログに載らない)。スナップショットも載せず、開いた文書は全部表示。"""
    _build_document(session, "chain.json")
    models = session.models_dir
    from duocad import selection

    selection.set_visible(session.document, session.document.bodies[-1].id, False)
    session.autosave()
    session.autosaver.drain()
    reopened = _open(models, "chain.json")
    assert all(body.visible for body in reopened.document.bodies)


def test_renaming_carries_the_snapshot_and_deleting_drops_it(session: Session, monkeypatch) -> None:
    """改名でスナップショットも付いていき(再生せずに開ける)、削除では消える。"""
    _build_document(session, "chain.json")
    models = session.models_dir
    keeper = _open(models, "chain.json")
    keeper.rename_document("renamed.json")
    assert not _snapshot_file(models, "chain.json").exists()
    assert _snapshot_file(models, "renamed.json").exists()
    monkeypatch.setattr(OpLog, "replay", lambda self, document: pytest.fail("再生した"))
    _open(models, "renamed.json")
    monkeypatch.undo()
    keeper.delete_document("renamed.json")
    assert not _snapshot_file(models, "renamed.json").exists()


def test_small_documents_get_no_snapshot(session: Session, monkeypatch) -> None:
    """再生が速い文書(本番の閾値の下)にはスナップショットを作らない。"""
    monkeypatch.setattr(document_snapshot, "MIN_BUILD_SECONDS", 3600.0)
    _build_document(session, "chain.json")
    _open(session.models_dir, "chain.json")
    assert not _snapshot_file(session.models_dir, "chain.json").exists()


def test_the_reader_builds_only_duocad_classes(session: Session) -> None:
    """`models/` に置かれた細工済みのファイルから、任意の関数を走らせない(組み立てる型は `duocad` の自前のクラスだけ)。"""
    _build_document(session, "chain.json")
    captured = document_snapshot.capture(session.document, memo=document_snapshot.Memo(), build_seconds=1.0)
    evil = io.BytesIO()
    pickle.dump({"bodies": [], "sketches": [], "parameters": {}, "optimize": {}, "x": __import__("os").getcwd}, evil)
    captured.state = evil.getvalue()
    captured.blobs = []
    data = captured.pack("digest")
    with pytest.raises(document_snapshot.SnapshotError):
        document_snapshot.restore(data, file_sha256="digest", operation_count=len(session.document.log.entries))


# ---------------------------------------------------------------- 開いた直後の配信が測り直さない(測った控え)
def _plain(value):
    """配信から、プロセスごとに違う番号(`serial`)と、測ったときだけ付く診断(`boundary`)を外す。"""
    if isinstance(value, dict):
        return {key: _plain(item) for key, item in value.items() if key not in ("serial", "boundary")}
    if isinstance(value, list):
        return [_plain(item) for item in value]
    return value


def _first_delivery(session: Session) -> dict:
    """画面が文書を開いた直後に受け取るもの(`Server._push` の中身)。"""
    return _plain({"meta": session.state_meta(), "delta": session.delta({})})


def _status(models_dir: Path, name: str) -> str:
    path = models_dir / name
    return Session(0.2, models_dir=models_dir, opened=False).store.snapshot_status(
        path, document_snapshot.file_digest(path.read_bytes())
    )


def test_leaving_a_document_stores_what_was_measured_so_the_next_open_measures_nothing(
    session: Session, monkeypatch
) -> None:
    """開いて配った文書を離れると、境界箱・体積・面数・三角形分割がスナップショットに載る。次に開いた直後の配信は、
    どれも測らず(OCCT を呼ばず)、測って開いたときと同じ中身を配る。"""
    from duocad import brep_geometry, kernel_sketch, region

    _build_document(session, "chain.json")
    models = session.models_dir
    _snapshot_file(models, "chain.json").unlink()
    first = _open(models, "chain.json")
    assert _status(models, "chain.json") == "partial"
    expected = _first_delivery(first)
    first.close_document()
    assert _status(models, "chain.json") == "ready"

    def refuse(*args, **kwargs):
        raise AssertionError("測り直した(スナップショットの控えを使えなかった)")

    with monkeypatch.context() as patch:
        patch.setattr(OpLog, "replay", refuse)
        patch.setattr(brep_geometry, "_bounding_box_extents", refuse)
        patch.setattr(query, "volume", refuse)
        patch.setattr(kernel, "tessellate_faces", refuse)
        patch.setattr(brep_geometry, "_bounding_box", refuse)  # 配る面の境界箱
        patch.setattr(region, "detect", refuse)  # スケッチの領域の検出と塗り
        patch.setattr(region, "fill", refuse)
        patch.setattr(kernel_sketch, "sketch_regions", refuse)
        warm = _open(models, "chain.json")
        assert _first_delivery(warm) == expected
    assert not warm.store.snapshot_failures


def test_leaving_without_new_measurements_does_not_rewrite_the_snapshot(session: Session, monkeypatch) -> None:
    """控えが増えていなければ、離れるときにスナップショットを書き直さない(切り替えのたびに数十 MB を書かない)。"""
    from duocad.document_store import DocumentStore

    _build_document(session, "chain.json")
    models = session.models_dir
    opened = _open(models, "chain.json")
    _first_delivery(opened)
    opened.close_document()
    written = _snapshot_file(models, "chain.json").read_bytes()

    writes: list = []
    real = DocumentStore.write_snapshot
    monkeypatch.setattr(DocumentStore, "write_snapshot", lambda self, *args, **kwargs: writes.append(args) or real(self, *args, **kwargs))
    again = _open(models, "chain.json")
    _first_delivery(again)
    again.close_document()
    assert not writes
    assert _snapshot_file(models, "chain.json").read_bytes() == written


def test_a_body_without_measurements_is_measured_after_opening_and_the_rest_is_reused(
    session: Session, monkeypatch
) -> None:
    """控えが一部のボディにしか無いスナップショットでも開ける。無いボディだけ開いた後に測り、あるボディは測らない。"""
    from duocad import brep_geometry

    _build_document(session, "chain.json")
    models = session.models_dir
    opened = _open(models, "chain.json")
    expected = _first_delivery(opened)
    # 先頭のボディの控えだけを載せる。
    captured = document_snapshot.capture(
        opened.document, memo=document_snapshot.Memo(), build_seconds=1.0,
        warm=[opened.view.export_warm()[0]] + [None] * (len(opened.document.bodies) - 1),
    )
    assert not captured.header["warm"]["full"]
    path = models / "chain.json"
    opened.store.write_snapshot(path, captured, file_sha256=document_snapshot.file_digest(path.read_bytes()))
    assert _status(models, "chain.json") == "partial"

    measured: list = []
    real = brep_geometry._bounding_box_extents
    monkeypatch.setattr(brep_geometry, "_bounding_box_extents", lambda shape: measured.append(shape) or real(shape))
    partial = _open(models, "chain.json")
    assert _first_delivery(partial) == expected
    assert len(measured) == len(opened.document.bodies) - 1, "控えのあるボディの境界箱は測らない"


def test_a_face_blob_that_cannot_be_read_drops_only_that_bodys_triangles() -> None:
    """三角形分割の塊が読めなくても、そのボディの面数・体積・境界箱は使える(控えは派生物。三角形分割だけ開いた後に測る)。"""
    broken = document_snapshot._restored_warm(
        [{"face_count": 1, "faces": {"recipe": (0.1, 0.2), "closed": True, "failed": [], "blob": b"garbage"}}], 1
    )
    assert broken == [{"face_count": 1}]
    assert document_snapshot._restored_warm(None, 2) == [None, None]
    assert document_snapshot._restored_warm([{"face_count": 1}], 2) == [None, None], "ボディの数が合わない控えは使わない"


def test_restoring_a_snapshot_returns_the_measured_triangles_of_every_solid(session: Session) -> None:
    """預けた控えが、読み戻すとボディごとの面数・体積・境界箱・三角形分割(面の辞書)として揃って返る。"""
    _build_document(session, "chain.json")
    models = session.models_dir
    opened = _open(models, "chain.json")
    _first_delivery(opened)
    operations = len(opened.document.log.entries)
    opened.close_document()
    restored = document_snapshot.restore(
        _snapshot_file(models, "chain.json").read_bytes(),
        file_sha256=document_snapshot.file_digest((models / "chain.json").read_bytes()),
        operation_count=operations,
    )
    assert len(restored.warm) == len(restored.bodies)
    for record in restored.warm:
        assert {"face_count", "volume", "bbox", "faces"} <= set(record)
        held = record["faces"]
        assert len(held["faces"]) + len(held["failed"]) == record["face_count"]
        assert all(face["positions"] and face["indices"] for face in held["faces"])


def test_face_blobs_round_trip_exactly() -> None:
    """面の三角形の塊は、倍精度の値・添字・分類・面積・重心・法線を、書いたとおりに返す(`serial` だけ載せない)。"""
    faces = [
        {"index": 3, "kind": "plane", "area": 1.5, "centroid": [1.0, 2.0, 3.0], "normal": [0.0, 0.0, 1.0],
         "positions": [0.1, 0.2, 0.3, 1 / 3, 2 / 3, 1.0, 5.0, 6.0, 7.0], "indices": [0, 1, 2], "serial": 7},
        {"index": 9, "kind": "cylinder_full", "area": 2.25, "centroid": [0.0, 0.0, 0.0], "normal": [1.0, 0.0, 0.0],
         "positions": [0.0] * 12, "indices": [0, 1, 2, 2, 1, 3], "serial": 8},
    ]
    packed = document_snapshot.pack_faces(faces)
    assert document_snapshot.unpack_faces(packed) == [{key: value for key, value in face.items() if key != "serial"} for face in faces]
    with pytest.raises(document_snapshot.SnapshotError):
        document_snapshot.unpack_faces(packed[:-4])
    with pytest.raises(ValueError):
        document_snapshot.pack_faces([dict(faces[0], tilt=1.0)])


def test_the_memo_reuses_the_packed_faces_while_they_are_the_same_measurement() -> None:
    """同じ面(`serial` が同じ)の塊は詰め直さない。測り直して `serial` が変われば詰め直す。"""
    faces = [{"index": 1, "kind": "plane", "area": 1.0, "centroid": [0.0] * 3, "normal": [0.0, 0.0, 1.0],
              "positions": [0.0] * 9, "indices": [0, 1, 2], "serial": 4}]
    memo = document_snapshot.Memo()
    key, first = memo.faces(faces)
    assert memo.faces(faces)[1] is first
    assert memo.faces([dict(faces[0], serial=5)])[1] is not first
    memo.keep_only([], faces=[])
    assert memo.faces(faces)[1] is not first and key is not None


def test_the_first_autosave_after_a_warm_open_does_not_pack_the_triangles_again(session: Session, monkeypatch) -> None:
    """スナップショットから戻した三角形の塊は、読んだままのバイト列で覚えている。最初の自動保存が主スレッドで詰め直さない(120〜170 ms かかる)。"""
    _build_document(session, "chain.json")
    models = session.models_dir
    first = _open(models, "chain.json")
    _first_delivery(first)
    first.close_document()

    warm = _open(models, "chain.json")
    monkeypatch.setattr(document_snapshot, "pack_faces", lambda faces: pytest.fail("詰め直した"))
    captured = warm._capture_snapshot()
    assert captured is not None and captured.header["warm"]["full"]


def test_a_sketch_whose_drawing_changed_since_the_snapshot_is_measured_again(session: Session) -> None:
    """控えの鍵(描くものの署名)が合わないスケッチの領域は使わず、通常どおり検出して塗る。"""
    _build_document(session, "chain.json")
    models = session.models_dir
    first = _open(models, "chain.json")
    expected = _first_delivery(first)
    first.close_document()

    warm = _open(models, "chain.json")
    assert warm.view._sketch_warm, "領域の控えが戻っている"
    for record in warm.view._sketch_warm.values():
        record["digest"] = "0" * 64
    assert _first_delivery(warm) == expected


def test_a_sketch_region_blob_round_trips_and_a_corrupt_one_drops_only_that_sketch() -> None:
    """領域の塊は書いたとおりに戻る。読めない塊のスケッチだけ控えを捨てる(スケッチそのものは使える)。"""
    regions = [{"index": 2, "area": 3.5, "centroid": [1.0, 2.0, 0.0], "positions": [0.1, 0.2, 0.3] * 3, "indices": [0, 1, 2]},
               {"index": 1, "area": 0.0, "centroid": [0.0, 0.0, 0.0], "positions": [], "indices": []}]
    assert document_snapshot.unpack_regions(document_snapshot.pack_regions(regions)) == regions
    records, richness, full = document_snapshot._sketch_records(
        2, [{"digest": "d", "deviation": None, "regions": regions, "failures": []}, None]
    )
    assert richness == 1 and not full and records[1] is None
    stored = {**records[0], "regions": records[0]["regions"].data}  # 読み戻した直後(pickle の後)は塊のバイト列
    restored = document_snapshot._restored_sketches([stored, {**stored, "regions": b"garbage"}], 2)
    assert restored[0]["regions"] == regions and restored[1] is None


def test_leaving_a_warm_document_does_not_write_its_shapes_again(session: Session, monkeypatch) -> None:
    """読んだ形・メッシュは、読んだままのバイト列で覚えている。離れるときも最初の自動保存も BinTools で書き直さない
    (形 9 個で 0.15〜0.19 秒)。"""
    _build_document(session, "chain.json")
    models = session.models_dir
    first = _open(models, "chain.json")
    _first_delivery(first)
    first.close_document()

    warm = _open(models, "chain.json")
    _first_delivery(warm)
    monkeypatch.setattr(kernel_brep, "shape_to_bytes", lambda shape: pytest.fail("形を書き直した"))
    assert warm._capture_snapshot() is not None


def test_the_box_of_the_delivered_faces_is_measured_once_per_set_of_faces() -> None:
    """配る面の境界箱は、同じ面(`serial`)の並びなら測り直さない。面が替われば測り直す。"""
    from duocad import view

    calls: list = []
    store = view._FaceTessellations()
    faces = [{"index": 1, "serial": 1, "positions": [0.0, 0.0, 0.0, 1.0, 2.0, 3.0], "indices": [0, 1, 1]}]
    real = kernel.bounding_box_of_faces
    kernel_box = lambda items: calls.append(items) or real(items)  # noqa: E731
    original = kernel.bounding_box_of_faces
    kernel.bounding_box_of_faces = kernel_box
    try:
        first = store.box_of(faces)
        assert store.box_of([dict(faces[0], detail="fine")]) is first and len(calls) == 1
        store.box_of([dict(faces[0], serial=2)])
        assert len(calls) == 2
    finally:
        kernel.bounding_box_of_faces = original


def _slab(session: Session, width: float) -> None:
    """幅 `width`・奥行き高さ 20 の板を1つ押し出す(操作の数は幅によらない)。"""
    sketch_id = session.sketch_create("XY")["sketch_id"]
    session.add_rectangle(sketch_id, [0.0, 0.0], width, 20.0)
    select(session, [{"sketch": sketch_id, "index": 1}])
    session.extrude(20.0, mode="join")
    session.clear_selection()


def test_a_file_replaced_from_outside_while_open_does_not_get_the_open_documents_state(session: Session) -> None:
    """開いている間に文書のファイルが外で(同じ操作数の別の中身に)差し替えられても、離れるときに開いていた文書の状態を
    新しいファイルの鍵で預けない。次に開くと新しいファイルの形になる。"""
    models = session.models_dir
    _slab(session, 20.0)
    session.save_document("x.json")
    other = Session(0.2, models_dir=models)
    _slab(other, 40.0)
    other.save_document("y.json")
    assert len(session.document.log.entries) == len(other.document.log.entries)

    opened = _open(models, "x.json")
    _first_delivery(opened)
    (models / "x.json").write_bytes((models / "y.json").read_bytes())  # 外から差し替える
    opened.close_document()

    reopened = _open(models, "x.json")
    assert round(query.volume(reopened.document.bodies[0].shape)) == round(query.volume(other.document.bodies[0].shape))


def test_warm_records_that_cannot_be_adopted_do_not_fail_the_open(session: Session, monkeypatch) -> None:
    """控えは派生物。戻す途中で例外が出ても文書は開く(戻せなかった分は開いた後に測る)。壊れた粗さの組は、読み戻す段で控えごと捨てる。"""
    held = {"recipe": (0.1,), "closed": True, "failed": [], "blob": b"garbage"}
    assert document_snapshot._restored_warm([{"face_count": 1, "faces": held}], 1) == [{"face_count": 1}]

    _build_document(session, "chain.json")
    models = session.models_dir
    first = _open(models, "chain.json")
    expected = _first_delivery(first)
    first.close_document()

    def explode(self, records):
        raise IndexError("壊れた控え")

    from duocad import view

    monkeypatch.setattr(view.DocumentView, "adopt_warm", explode)
    warm = _open(models, "chain.json")
    assert warm.store.snapshot_failures == 1
    assert _first_delivery(warm) == expected


def test_a_sketch_edited_before_it_is_delivered_is_not_stored_with_the_old_regions(session: Session) -> None:
    """配った後に図形を足して、配る前に写しを作っても、前の描くものの領域は控えにしない(後の正しい測定が、載せた量が同じで書き戻されなくなる)。"""
    _, sketch_id = box(session)
    session.state_meta()
    assert all(record is not None for record in session.view.export_warm_sketches())
    session.add_rectangle(sketch_id, [40.0, 0.0], 10.0, 10.0)
    assert session.view.export_warm_sketches() == [None]
    session.state_meta()
    assert all(record is not None for record in session.view.export_warm_sketches())


def test_a_sketch_without_any_drawing_gets_a_warm_record_and_comes_back_the_same(session: Session) -> None:
    """図形の無いスケッチも、空の領域の控えを持つ(無いと文書は揃わない `partial` のまま)。戻した配信は測ったときと同じ。"""
    session.sketch_create("XY")
    expected = session.state_meta()["sketches"]
    records = session.view.export_warm_sketches()
    assert len(records) == 1 and records[0] is not None and records[0]["regions"] == []

    session.save_document("empty.json")
    models = session.models_dir
    session.close_document()
    first = _open(models, "empty.json")
    assert _plain(first.state_meta()["sketches"]) == _plain(expected)
    first.close_document()
    warm = _open(models, "empty.json")
    assert _plain(warm.state_meta()["sketches"]) == _plain(expected)
    assert _status(models, "empty.json") == "ready"

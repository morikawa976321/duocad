"""形状最適化の実行中は**走らせている文書だけ**を変える操作を断る(issue #26)。別の文書は開いて編集できる。

落ちたら、結果が別の文書へ入る・古い条件の形が足される・別の文書へ移れない、のどれか。
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from duocad import optimize_run
from duocad.mcp_server import DocumentTools
from duocad.server import Session
from duocad.session import DocumentBusy
from duocad.verbs.add_mesh import add_mesh_body
from session_support import browser


def _box(session: Session) -> None:
    sketch_id = session.sketch_create("XY")["sketch_id"]
    session.add_rectangle(sketch_id, [0.0, 0.0], 10.0, 10.0)
    session.modify_selection([{"sketch": sketch_id, "index": 1}], [])
    session.extrude(5.0, mode="new")
    session.clear_selection()


@pytest.fixture()
def running(session: Session) -> Session:
    """`a.json`(箱が1つ)と `b.json`(空)を保存し、`a.json` を開いて最適化を走らせ始めた状態。"""
    session.save_document("b.json")
    session.new_document()
    _box(session)
    session.rename_document("a.json")
    session.begin_optimization()
    return session


def _fake_run_that_adds_a_mesh(monkeypatch, warning: str | None = None) -> None:
    """探索を回さず、渡された文書に三角形1枚のボディを足して「終わった」と返す(`optimize_run.run` の代役)。"""

    def fake_run(document, options, **kwargs):
        body_id = add_mesh_body(document, [0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0, 0.0], [0, 1, 2], name="結果")
        result = {"state": "done", "body_id": body_id, "name": "結果", "triangle_count": 1}
        return result if warning is None else dict(result, warning=warning)

    monkeypatch.setattr(optimize_run, "run", fake_run)


def _verbs_on_disk(session: Session, name: str) -> list[str]:
    payload = json.loads((session.models_dir / name).read_text(encoding="utf-8"))
    return [entry["verb"] for entry in payload["operations"]]


@pytest.mark.parametrize("call", [
    lambda s: s.undo(),
    lambda s: s.sketch_create("XY"),
    lambda s: s.preview("sketch_create", {"base_plane": "XY"}),
    lambda s: (s.begin_command("sketch_create", {"base_plane": "XY"}), s.apply_command()),
], ids=["undo", "verb", "preview", "apply_command"])
def test_document_changes_are_refused_while_running(running: Session, call) -> None:
    """落ちたら、走らせている文書に Undo・verb・プレビューが通り、終わった結果が古い条件の上に足される。"""
    document, entries = running.document, len(running.document.log.entries)
    with pytest.raises(DocumentBusy):
        call(running)
    assert running.document is document and len(document.log.entries) == entries


def test_looking_around_is_still_allowed_while_running_and_edits_resume_afterwards(running: Session) -> None:
    """落ちたら、数分〜数時間の実行中に表示の切り替え・選択・保存まで止めている、または終わった後も断り続ける。"""
    body = running.document.bodies[-1]
    running.modify_selection([{"body": body.id, "kind": "body"}], [])
    running.clear_selection()
    running.set_visible(body.id, False)
    running.end_optimization()
    running.undo()


def test_another_document_can_be_opened_and_edited_while_running(running: Session) -> None:
    """落ちたら、最適化の実行中に別の文書へ移れない・移った先の編集まで断られる。"""
    running.open_document("b.json")
    running.sketch_create("XY")
    running.new_document()
    running.sketch_create("XY")
    assert running.optimizing and not running.optimization_visible


def test_reopening_the_running_file_gives_a_copy_that_refuses_edits(running: Session) -> None:
    """落ちたら、実行中に同じファイルを開き直した写しが編集でき、終わった結果がその編集を上書きする。"""
    running.open_document("b.json")
    running.open_document("a.json")
    assert running.optimization_visible
    with pytest.raises(DocumentBusy):
        running.sketch_create("XY")


def test_the_running_file_cannot_be_renamed_saved_as_or_deleted(running: Session) -> None:
    """落ちたら、実行中に走らせているファイルを動かせ、結果が元の名前で書き戻されて消したものが復活する。"""
    with pytest.raises(ValueError, match="名前を変えられない"):
        running.rename_document("c.json")
    with pytest.raises(ValueError, match="別名で保存できない"):
        running.save_document("c.json")
    running.open_document("b.json")
    with pytest.raises(ValueError, match="形状最適化の実行中"):
        running.delete_document("a.json")
    with pytest.raises(ValueError, match="形状最適化の実行中"):
        running.rename_document("c.json", source="a.json")


def test_a_result_finished_on_another_document_lands_in_its_own_file(running: Session, monkeypatch) -> None:
    """落ちたら、別の文書を開いている間に終わった結果が、今開いている文書に入る・どこにも残らない。"""
    _fake_run_that_adds_a_mesh(monkeypatch)
    running.open_document("b.json")
    result = running.deliver_optimization_result(running.run_optimization())
    running.end_optimization()

    assert result["elsewhere"] is True and result["file"] == "a.json"
    assert running.current_name == "b.json" and running.document.bodies == []
    assert _verbs_on_disk(running, "a.json")[-1] == "add_mesh_body"
    running.open_document("a.json")
    assert [body.name for body in running.document.bodies][-1] == "結果"


def test_a_result_finished_on_a_reopened_copy_replaces_the_copy(running: Session, monkeypatch) -> None:
    """落ちたら、実行中に開き直した写し(結果が無い)が残り、戻ってきても結果が見えない。"""
    _fake_run_that_adds_a_mesh(monkeypatch)
    running.open_document("b.json")
    running.open_document("a.json")
    result = running.deliver_optimization_result(running.run_optimization())
    running.end_optimization()

    assert "elsewhere" not in result and result["applied"]["verb"] == "add_mesh_body"
    assert [body.name for body in running.document.bodies][-1] == "結果"
    assert _verbs_on_disk(running, "a.json")[-1] == "add_mesh_body"
    running.sketch_create("XY")  # 終わったので編集できる


def test_a_result_that_could_not_be_written_opens_from_memory(running: Session, monkeypatch) -> None:
    """落ちたら、別の文書を開いている間に終わった結果をファイルへ書けなかったとき、数時間の結果が消える。"""
    _fake_run_that_adds_a_mesh(monkeypatch)
    running.open_document("b.json")
    real_write = os.replace

    def refuse(source, target):
        raise PermissionError("別のプログラムが開いている")

    monkeypatch.setattr(os, "replace", refuse)
    result = running.deliver_optimization_result(running.run_optimization())
    running.end_optimization()
    assert "a.json へ書けなかった" in result["warning"]
    assert running.take_warnings() == [], "別の文書の画面へ警告を出した"

    monkeypatch.setattr(os, "replace", real_write)
    running.open_document("a.json")
    assert [body.name for body in running.document.bodies][-1] == "結果"
    assert _verbs_on_disk(running, "a.json")[-1] == "add_mesh_body"


def test_the_browser_gets_a_named_refusal(running: Session) -> None:
    """落ちたら、画面(別タブ・キーボードの Ctrl+Z を含む)から送った Undo が実行中に通る。"""
    _, [connection] = browser(running, lambda send: send({"cmd": "undo"}), connections=1, initial_push=False)
    [error] = connection.of_type("error")
    assert error["where"] == "undo" and "DocumentBusy" in error["message"]


def test_the_ai_gets_a_busy_code_instead_of_an_invalid_argument(running: Session) -> None:
    """落ちたら、MCP・アプリ内AIへの断りが `invalid_argument` になり、AI が値を変えて打ち直し続ける。"""
    tools = DocumentTools(running)
    with pytest.raises(DocumentBusy) as caught:
        tools.call("undo", {})
    assert tools.error_envelope("undo", caught.value)["code"] == "busy"


def test_a_result_whose_file_name_cannot_be_resolved_is_kept_in_memory(running: Session, monkeypatch) -> None:
    """落ちたら、届け先の名前を決める所の例外(models/ が作れない等)で、数時間の結果がメモリにも残らない。"""
    _fake_run_that_adds_a_mesh(monkeypatch)
    running.open_document("b.json")
    real_mkdir = Path.mkdir

    def broken(path, *args, **kwargs):
        if path == running.models_dir:
            raise OSError("models/ を作れない")
        return real_mkdir(path, *args, **kwargs)

    monkeypatch.setattr(Path, "mkdir", broken)
    result = running.deliver_optimization_result(running.run_optimization())
    running.end_optimization()
    monkeypatch.setattr(Path, "mkdir", real_mkdir)

    assert result["file"] == "a.json" and "書けなかった" in result["warning"]
    running.open_document("a.json")
    assert [body.name for body in running.document.bodies][-1] == "結果"


def test_two_results_that_could_not_be_written_are_both_kept(running: Session, monkeypatch) -> None:
    """落ちたら、書けなかった結果を開かないうちに次の実行も書けなかったとき、先の結果が黙って消える。"""
    _fake_run_that_adds_a_mesh(monkeypatch)
    monkeypatch.setattr(os, "replace", lambda source, target: 1 / 0)
    running.open_document("b.json")
    running.deliver_optimization_result(running.run_optimization())
    running.end_optimization()
    running.begin_optimization()  # b.json で2本目
    running.new_document()
    running.deliver_optimization_result(running.run_optimization())
    running.end_optimization()
    monkeypatch.undo()

    for name in ("a.json", "b.json"):
        running.open_document(name)
        assert [body.name for body in running.document.bodies][-1] == "結果", name


def test_deleting_a_file_drops_its_kept_result_and_unseen_notice(running: Session, monkeypatch) -> None:
    """落ちたら、消して同じ名前で作り直したファイルを開くと、消す前の実行の結果や通知が出てくる。"""
    _fake_run_that_adds_a_mesh(monkeypatch)
    monkeypatch.setattr(os, "replace", lambda source, target: 1 / 0)
    running.open_document("b.json")
    running.deliver_optimization_result(running.run_optimization())
    running.end_optimization()
    monkeypatch.undo()
    running.optimization_results.keep_notice("a.json", {"type": "optimize_result", "state": "done"})

    running.delete_document("a.json")
    running.new_document()
    running.sketch_create("XY")
    running.rename_document("a.json")
    running.open_document("b.json")
    running.open_document("a.json")
    assert [body.name for body in running.document.bodies] == []
    assert running.optimization_results.take_notice("a.json") is None


def test_renaming_a_file_carries_its_kept_result_and_unseen_notice(running: Session, monkeypatch) -> None:
    """落ちたら、書けずに控えた結果が改名した文書に出てこない・元の名前で作り直した別の文書に出てくる。"""
    _fake_run_that_adds_a_mesh(monkeypatch)
    monkeypatch.setattr(os, "replace", lambda source, target: 1 / 0)
    running.open_document("b.json")
    running.deliver_optimization_result(running.run_optimization())
    running.end_optimization()
    monkeypatch.undo()
    running.optimization_results.keep_notice("a.json", {"type": "optimize_result", "state": "done"})

    running.rename_document("c.json", source="a.json")

    assert running.optimization_results.take_notice("a.json") is None
    assert running.optimization_results.take_notice("c.json") is not None
    running.open_document("c.json")
    assert [body.name for body in running.document.bodies][-1] == "結果"


def test_a_file_cannot_take_a_name_a_result_will_be_written_to(running: Session, monkeypatch) -> None:
    """落ちたら、ファイルが外で消された文書の実行の結果(実行中・書けずに控えたもの)が、その名前へ改名した別の文書を上書きする。"""
    _fake_run_that_adds_a_mesh(monkeypatch)
    running.open_document("b.json")
    running.save_document("c.json")
    (running.models_dir / "a.json").unlink()

    for source in ("b.json", None):  # 開いていない文書と、開いている文書
        with pytest.raises(ValueError, match="これから書く名前"):
            running.rename_document("a.json", source=source)

    with monkeypatch.context() as blocked:
        blocked.setattr(os, "replace", lambda source, target: 1 / 0)
        running.deliver_optimization_result(running.run_optimization())
    running.end_optimization()
    for source in ("b.json", None):
        with pytest.raises(ValueError, match="これから書く名前"):
            running.rename_document("a.json", source=source)


def test_the_steps_of_the_last_run_follow_a_rename(session: Session) -> None:
    """落ちたら、最適化した文書を改名して開き直すとステップが消える・元の名前を付けた別の文書にそのステップが出る。"""
    session.save_document("a.json")
    session.begin_optimization()
    steps = session.optimization.prepare_search().start_search()
    session.end_optimization()
    session.new_document()
    session.save_document("b.json")

    session.rename_document("c.json", source="a.json")
    session.rename_document("a.json")

    assert session.steps_for_current() is None
    session.open_document("c.json")
    assert session.steps_for_current() is steps


def test_a_warning_from_a_run_finished_elsewhere_stays_off_the_other_screen(running: Session, monkeypatch) -> None:
    """落ちたら、別の文書を開いている間に終わった実行の警告が、その別の文書の画面にトーストで出る。"""
    _fake_run_that_adds_a_mesh(monkeypatch, warning="条件面が空")
    running.open_document("b.json")
    result = running.deliver_optimization_result(running.run_optimization())
    running.end_optimization()
    assert running.take_warnings() == [] and result["warning"] == "条件面が空"


def test_the_ai_is_refused_on_a_reopened_copy(running: Session) -> None:
    """落ちたら、実行中に開き直した写しへ MCP・アプリ内AI の verb が通り、終わった結果がその編集を上書きする。"""
    running.open_document("b.json")
    running.open_document("a.json")
    tools = DocumentTools(running)
    with pytest.raises(DocumentBusy):
        tools.call("sketch_create", {"base_plane": "XY"})


def test_the_optimizer_reads_copies_of_the_shapes_and_its_result_reaches_the_documents_own_log_once(
    running: Session, monkeypatch
) -> None:
    """落ちたら、実行のスレッドが文書の生の形を三角形分割して画面側の再分割と競合する、または写しに足した結果が
    走らせた文書へ届かない / 二重に届く。"""
    seen: dict = {}

    def fake_run(document, options, **kwargs):
        seen["document"] = document
        seen["shapes"] = {body.id: body.shape for body in document.bodies}
        body_id = add_mesh_body(document, [0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0, 0.0], [0, 1, 2], name="結果")
        return {"state": "done", "body_id": body_id, "name": "結果", "triangle_count": 1}

    monkeypatch.setattr(optimize_run, "run", fake_run)
    live = running.document
    entries = len(live.log.entries)

    result = running.deliver_optimization_result(running.run_optimization())
    running.deliver_optimization_result(result)

    assert seen["document"] is not live
    assert seen["shapes"] and all(shape is not live.get_body(key).shape for key, shape in seen["shapes"].items())
    assert len(live.log.entries) == entries + 1, "結果の操作が走らせた文書のログへ1回だけ入る"
    assert [body.name for body in live.bodies].count("結果") == 1
    assert live.get_body(result["body_id"]).mesh is not None


def test_the_first_autosave_of_an_untitled_document_is_not_refused_while_its_optimization_runs(session: Session) -> None:
    """落ちたら、無題の文書(ファイルがまだ無い)の最初の自動保存が「別名で保存できない」で落ち、最適化の結果が足されたのに
    ファイルへ書かれない。拒否の文に「None」と出る。"""
    from document_support import box_shape
    from duocad.document import Body

    session.document.add_body(Body(id="box", name="box", kind="solid", shape=box_shape()))
    assert session.current_name is None
    session.begin_optimization()

    assert session.autosave() is True
    assert session.current_name == "untitled-1.json" and (session.models_dir / "untitled-1.json").exists()
    with pytest.raises(ValueError, match="名前を変えられない") as refusal:
        session.rename_document("renamed.json")
    assert "None" not in str(refusal.value)
    session.end_optimization()

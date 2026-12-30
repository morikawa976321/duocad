"""サーバ側の契約: ブラウザから開く/保存/書き出しを踏む口、`state.redo_count` の配信。
保存→開く→同じ形は再生経路が壊れていないことの検査そのもの。UIの実機確認は `web/scripts/smoke-files.mjs`。
"""
from __future__ import annotations

import base64
import json
import os
import re
from pathlib import Path

import pytest

from duocad import embedded_step, io_step, kernel, query
from duocad.oplog import OpLog
from duocad.server import Session
from duocad.session import NoDocument
from session_support import SIDE, box as _box, browser as _browser, cylinder as _cylinder, send_one

from duocad import (
    brep_topology as _brep_topology,
)

DEVIATION = 0.2


def test_saving_writes_the_operation_log_and_is_not_a_verb(session: Session, tmp_path: Path) -> None:
    """保存は操作ログのJSONを書くだけで、操作ログは伸びない。応答は `{"type":"file"}` の封筒で `applied` は付かない(verbではない)。
    その後に状態も配り直す(「いま編集しているファイル」= `state.current_name` が変わるため)。
    """
    _box(session)
    log_before = len(session.document.log.entries)

    async def script(send):
        return await send({"cmd": "save_document", "name": "model.json"})

    (_last, clients) = _browser(session, script)

    answer = clients[0].last("file")
    target = session.models_dir / "model.json"
    assert answer["type"] == "file" and answer["action"] == "save"
    assert Path(answer["path"]) == target
    assert answer["name"] == "model.json"
    assert "bytes" not in answer and "operations" not in answer, "ファイルのサイズ・操作数は返さない"
    assert len(session.document.log.entries) == log_before
    assert len(json.loads(target.read_text(encoding="utf-8"))["operations"]) == log_before, "ログ全体を書いていない"
    # # 状態の配り直しに `applied` は載らない(画面が verb の確定として扱わないため)。
    state = clients[0].last("state")
    assert "applied" not in state, "保存がverbの確定として配信されている"
    assert state["state"]["current_name"] == "model.json"
    # # 他の接続にも届く(現在ファイルはサーバの状態)。
    assert clients[1].last("state")["state"]["current_name"] == "model.json"


def test_saving_over_another_file_is_refused_and_leaves_it_untouched(session: Session) -> None:
    """編集中でないファイルは1バイトも書き換わらない。`save_document(name)` は新しい名前でのみ保存し、現在名を渡す道も塞ぐ。"""
    _box(session)
    session.save_document("other.json")
    other = session.models_dir / "other.json"
    untouched = other.read_bytes()
    session.new_document()
    _box(session)
    session.save_document("mine.json")

    with pytest.raises(ValueError) as refusal:
        session.save_document("other.json")

    assert other.read_bytes() == untouched, "編集中でないファイルが書き換わった"
    assert "other.json" in str(refusal.value) and "開け" in str(refusal.value)
    assert session.state_meta()["current_name"] == "mine.json", "現在ファイルが動いた"

    mine = session.models_dir / "mine.json"
    before = mine.read_bytes()
    with pytest.raises(ValueError) as same:
        session.save_document("mine.json")
    assert mine.read_bytes() == before
    assert "Ctrl+S" in str(same.value), "上書きの正しい道を教えていない"


def test_saving_without_a_name_writes_the_current_file_only(session: Session) -> None:
    """引数なしの `save_document()` は編集中のファイルへ上書きする。無ければ拒否(起動直後と `new_document` 直後だけ)。"""
    with pytest.raises(ValueError) as fresh_start:
        session.save_document()
    assert "編集中のファイルが無い" in str(fresh_start.value)

    _box(session)
    assert session.current_name == "untitled-1.json"
    session.save_document("mine.json")
    target = session.models_dir / "mine.json"
    operations_before = json.loads(target.read_text(encoding="utf-8"))["operations"]
    session.undo()
    autosaved = json.loads(target.read_text(encoding="utf-8"))["operations"]
    assert len(autosaved) == len(operations_before) - 1, "undo が自動保存されていない"

    answer = session.save_document()

    assert Path(answer["path"]) == target and answer["name"] == "mine.json"
    written = json.loads(target.read_text(encoding="utf-8"))["operations"]
    assert len(written) == len(operations_before) - 1, "上書きが効いていない"
    assert {item["name"] for item in session.list_documents()["files"]} == {
        "untitled-1.json",
        "mine.json",
    }, "引数なしの保存が別のファイルを作った"

    session.new_document()
    with pytest.raises(ValueError):
        session.save_document()
    assert json.loads(target.read_text(encoding="utf-8"))["operations"] == written, (
        "新規の直後の保存が、直前まで編集していたファイルを空の文書で潰した"
    )


def test_saving_without_a_name_retries_the_failed_first_autosave(session: Session, monkeypatch) -> None:
    """無題の最初の自動保存が書けなかった後の Ctrl+S が、自動保存と同じ `untitled-<n>.json` へ書けること(issue #289)。"""
    real_write = session.store.write_document_file

    def refuse(target, payload):
        raise PermissionError("locked")

    monkeypatch.setattr(session.store, "write_document_file", refuse)
    _box(session)
    assert session.current_name is None and session.saved is False

    monkeypatch.setattr(session.store, "write_document_file", real_write)
    answer = session.save_document()

    assert answer["name"] == "untitled-1.json" and session.current_name == "untitled-1.json"
    assert session.saved is True
    written = json.loads((session.models_dir / "untitled-1.json").read_text(encoding="utf-8"))["operations"]
    assert len(written) == len(session.document.log.entries)


@pytest.mark.parametrize("leave", ["new", "close", "open"])
def test_leaving_an_unsaved_document_writes_it_first(session: Session, monkeypatch, leave: str) -> None:
    """落ちたら: 自動保存が書けなかった文書を、開く・新規・閉じるが書き直さずに捨てる(issue #279)。"""
    session.save_document("other.json")
    real_write = session.store.write_document_file
    _box(session)
    session.save_document("mine.json")

    def refuse(target, payload):
        raise PermissionError("locked")

    monkeypatch.setattr(session.store, "write_document_file", refuse)
    session.sketch_create("XY")
    assert session.saved is False
    entries = len(session.document.log.entries)
    monkeypatch.setattr(session.store, "write_document_file", real_write)

    {"new": session.new_document, "close": session.close_document, "open": lambda: session.open_document("other.json")}[leave]()

    written = json.loads((session.models_dir / "mine.json").read_text(encoding="utf-8"))["operations"]
    assert len(written) == entries


def test_leaving_is_refused_while_the_unsaved_document_still_cannot_be_written(session: Session, monkeypatch) -> None:
    """落ちたら: 書き直しにも失敗した文書を、新規が黙って捨てる(issue #279)。"""
    _box(session)
    session.save_document("mine.json")

    def refuse(target, payload):
        raise PermissionError("locked")

    monkeypatch.setattr(session.store, "write_document_file", refuse)
    session.sketch_create("XY")
    entries = len(session.document.log.entries)

    with pytest.raises(ValueError, match="切り替えなかった"):
        session.new_document()

    assert session.current_name == "mine.json"
    assert len(session.document.log.entries) == entries
    assert session.saved is False


@pytest.mark.parametrize("writable", [True, False])
def test_deleting_the_unsaved_open_file_keeps_the_latest_content(session: Session, monkeypatch, writable: bool) -> None:
    """落ちたら: 未保存のまま開いている文書を削除すると、ゴミ箱に古い中身しか残らないか、`models/` に作り直される。"""
    real_write = session.store.write_document_file
    _box(session)
    session.save_document("mine.json")
    target = session.models_dir / "mine.json"

    def refuse(target, payload):
        raise PermissionError("locked")

    monkeypatch.setattr(session.store, "write_document_file", refuse)
    session.sketch_create("XY")
    assert session.saved is False
    entries = len(session.document.log.entries)

    if not writable:
        with pytest.raises(ValueError, match="切り替えなかった"):
            session.delete_document("mine.json")
        assert target.exists() and session.current_name == "mine.json"
        return

    monkeypatch.setattr(session.store, "write_document_file", real_write)
    answer = session.delete_document("mine.json")

    assert answer["closed"] is True and not target.exists()
    assert len(json.loads(Path(answer["path"]).read_text(encoding="utf-8"))["operations"]) == entries


def test_deleting_keeps_every_copy_in_the_trash(session: Session) -> None:
    """落ちたら: 削除が中身を失う。同じ名前を繰り返し削除すると、前に移した文書が上書きされる。"""
    trashed = []
    for _ in range(2):
        session.new_document()
        _box(session)
        session.rename_document("same.json")
        written = (session.models_dir / "same.json").read_bytes()
        trashed.append((Path(session.delete_document("same.json")["path"]), written))

    assert trashed[0][0] != trashed[1][0]
    for path, written in trashed:
        assert path.name == "same.json" and path.parent.parent == session.models_dir / ".trash"
        assert path.read_bytes() == written
    assert session.list_documents()["files"] == []


def test_every_document_change_is_autosaved_and_undo_redo_follow(session: Session) -> None:
    """落ちたら: verb・undo・redo のどれかがディスクに写らない(ファイルが今の文書の鏡でない)。"""
    sketch_id = session.sketch_create("XY")["sketch_id"]
    assert session.current_name == "untitled-1.json"
    target = session.models_dir / "untitled-1.json"

    def ops() -> int:
        return len(json.loads(target.read_text(encoding="utf-8"))["operations"])

    assert ops() == 1 and session.state_meta()["saved"] is True
    session.add_circle(sketch_id, [0.0, 0.0], 10.0)
    assert ops() == 2
    session.undo()
    assert ops() == 1
    session.redo()
    assert ops() == 2
    session.set_sketch_visible(sketch_id, False)  # 可視性はファイルに載らない(書き直しも起きない)
    assert ops() == 2 and "visible" not in target.read_text(encoding="utf-8")


def test_an_untitled_document_gets_the_next_free_untitled_name(session: Session) -> None:
    """落ちたら: 既にある `untitled-1.json` を新しい無題の文書が潰す。"""
    session.models_dir.mkdir(parents=True)
    (session.models_dir / "untitled-1.json").write_text("{}", encoding="utf-8")

    session.sketch_create("XY")

    assert session.current_name == "untitled-2.json"
    assert (session.models_dir / "untitled-1.json").read_text(encoding="utf-8") == "{}"
    session.new_document()
    assert session.state_meta()["saved"] is True and session.current_name is None
    session.sketch_create("XZ")
    assert session.current_name == "untitled-3.json"


def test_a_failed_autosave_marks_the_document_unsaved_and_warns(
    session: Session, monkeypatch
) -> None:
    """落ちたら: 書けなかったのに「保存済み」のまま(画面が知らずに閉じられる)、または
    verb 自体が失敗する(文書の変更は確定しているので巻き戻せない)。"""
    session.sketch_create("XY")

    def broken(*_args, **_kwargs):
        raise OSError("disk full")

    monkeypatch.setattr("duocad.document_store.os.replace", broken)
    applied = session.sketch_create("XZ")

    assert applied["verb"] == "sketch_create" and len(session.document.sketches) == 2
    assert session.state_meta()["saved"] is False
    assert any("自動保存できなかった" in line for line in session.warnings)

    monkeypatch.undo()
    session.save_document()
    assert session.state_meta()["saved"] is True


def test_rename_document_moves_the_current_file_and_refuses_existing_names(session: Session) -> None:
    """落ちたら: 改名で元のファイルが残る / 別のファイルを潰す / 編集中の名前が動かない。"""
    _box(session)
    session.save_document("other.json")
    untouched = (session.models_dir / "other.json").read_bytes()
    session.new_document()
    _box(session)
    assert session.current_name == "untitled-2.json"

    answer = session.rename_document("mine.json")

    assert answer["action"] == "rename" and answer["name"] == "mine.json"
    assert answer["previous"] == "untitled-2.json"
    assert session.current_name == "mine.json"
    assert not (session.models_dir / "untitled-2.json").exists(), "元の名前のファイルが残った"
    mine = session.models_dir / "mine.json"
    assert json.loads(mine.read_text(encoding="utf-8"))["operations"]

    with pytest.raises(ValueError) as refusal:
        session.rename_document("other.json")
    assert "other.json" in str(refusal.value) and "既にある" in str(refusal.value)
    assert (session.models_dir / "other.json").read_bytes() == untouched
    assert session.current_name == "mine.json"

    session.sketch_create("YZ")
    written = json.loads(mine.read_text(encoding="utf-8"))["operations"]
    assert len(written) == len(session.document.log.entries)


def test_rename_on_an_untitled_empty_document_creates_the_file(session: Session) -> None:
    """無題で何も変えていない文書(ファイルがまだ無い)を改名すると、その名前で空の文書が書かれる。"""
    answer = session.rename_document("fresh.json")

    assert answer["action"] == "rename" and answer["previous"] is None
    assert session.current_name == "fresh.json"
    assert json.loads((session.models_dir / "fresh.json").read_text(encoding="utf-8"))["operations"] == []


def test_rename_is_a_file_envelope_followed_by_a_state_push(session: Session) -> None:
    """`save_document` と同じ形: `file` の封筒 + 状態の配り直し。全接続へ届く。"""
    _box(session)

    async def script(send):
        return await send({"cmd": "rename_document", "name": "renamed.json"})

    (last, clients) = _browser(session, script)

    assert last["type"] == "state" and last["state"]["current_name"] == "renamed.json"
    assert last["state"]["saved"] is True
    assert clients[0].last("file")["action"] == "rename"
    assert clients[1].last("state")["state"]["current_name"] == "renamed.json"


def test_renaming_a_file_that_is_not_open_leaves_the_open_document_alone(session: Session) -> None:
    """落ちたら: 一覧で名前を変えたのとは別の、開いている文書の名前が変わる・状態が配り直される。絵が元の名前に残る。"""
    _box(session)
    session.save_document("old.json")
    session.save_thumbnail("old.json", _PNG)
    session.new_document()
    _box(session)
    session.save_document("mine.json")
    moved = (session.models_dir / "old.json").read_bytes()

    async def script(send):
        return await send({"cmd": "rename_document", "source": "old.json", "name": "new.json"})

    (answer, clients) = _browser(session, script)

    assert answer["type"] == "file" and answer["action"] == "rename"
    assert (answer["previous"], answer["name"]) == ("old.json", "new.json")
    assert not (session.models_dir / "old.json").exists()
    assert (session.models_dir / "new.json").read_bytes() == moved
    assert session.get_thumbnail("new.json")["png"] == _PNG
    assert session.current_name == "mine.json" and (session.models_dir / "mine.json").exists()
    assert clients[1].payloads == []


def test_renaming_a_file_that_is_not_open_refuses_existing_missing_and_outside_names(session: Session) -> None:
    """落ちたら: 一覧からの改名で別のファイルが潰れる、または models/ の外のファイルを動かせる。"""
    _box(session)
    session.save_document("a.json")
    session.new_document()
    _box(session)
    session.save_document("mine.json")
    before = {path.name: path.read_bytes() for path in session.models_dir.glob("*.json")}

    for name in ("mine.json", "a.json"):
        with pytest.raises(ValueError, match="既にある"):
            session.rename_document(name, source="a.json")
    with pytest.raises(FileNotFoundError):
        session.rename_document("b.json", source="nope.json")
    with pytest.raises(ValueError):
        session.rename_document("b.json", source="../outside.json")

    assert {path.name: path.read_bytes() for path in session.models_dir.glob("*.json")} == before


def test_a_file_cannot_take_the_name_of_the_open_document_whose_file_is_gone(session: Session) -> None:
    """落ちたら: 開いている文書のファイルが外で消された後、別のファイルをその名前にでき、次の自動保存がそのファイルを潰す。"""
    _box(session)
    session.save_document("other.json")
    session.new_document()
    _box(session)
    session.save_document("mine.json")
    (session.models_dir / "mine.json").unlink()

    with pytest.raises(ValueError, match="これから書く名前"):
        session.rename_document("mine.json", source="other.json")
    assert (session.models_dir / "other.json").exists()


def test_a_file_can_be_renamed_while_no_document_is_open_and_the_open_one_by_name(session: Session) -> None:
    """落ちたら: トップ画面で一覧の名前を変えられない、または開いている文書を名指しで変えると現在名が元のまま残る。"""
    _box(session)
    session.save_document("a.json")
    session.close_document()
    session.rename_document("b.json", source="a.json")
    assert session.document_open is False

    session.open_document("b.json")
    session.rename_document("c.json", source="b.json")
    assert session.current_name == "c.json"
    session.sketch_create("YZ")
    assert not (session.models_dir / "b.json").exists()


@pytest.mark.parametrize(
    "bad_name",
    [
        "",
        "   ",
        "sub/model.json",
        "sub\\model.json",
        "..",
        "../model.json",
        "C:\\model.json",
        # # 実測: `Path.is_absolute()` が False を返すドライブ相対パス。pathlib の `/` は右辺のドライブ付きセグメントを
        # # 新しいアンカーにして `models_dir` を捨てる。
        "D:outside.json",
        # NTFS代替データストリーム。同じ"コロン"の入口を通る。
        "a.json:x",
        # Windowsの予約デバイス名(拡張子を付けても特別扱いされる)。
        "CON",
        "CON.json",
        "com1.json",
        # 末尾のドット/空白はWindowsが黙って落とすため、別名のつもりが同じ実体になる。
        "model.json.",
        "model.json ",
        " model.json",
        "CON .json",
        # 拡張子違いは一覧(*.jsonだけを見る)から二度と開けなくなる。
        "model",
        "model.txt",
        # Windowsが作れない文字・制御文字・UTF-8に符号化できない文字は、一時ファイルを開く段で絶対パス入りの OSError になる。
        "a*b.json",
        "a?b.json",
        'a"b.json',
        "a<b.json",
        "a>b.json",
        "a|b.json",
        "a\x01b.json",
        "a\tb.json",
        "a\nb.json",
        "a\ud800b.json",
    ],
)
def test_save_and_open_reject_anything_but_a_bare_filename(session: Session, bad_name: str) -> None:
    """ファイル名だけを受け取る。区切り文字・絶対パス・`..`・ドライブ相対・代替データストリーム・予約デバイス名・末尾のドット/空白・拡張子違いは拒否する。"""
    _box(session)
    with pytest.raises(ValueError):
        session.save_document(bad_name)
    with pytest.raises(ValueError):
        session.open_document(bad_name)


def test_rename_and_copy_refuse_names_the_filesystem_cannot_hold_without_a_raw_oserror(session: Session) -> None:
    """落ちたら: 改名・複製先に `* ?` や制御文字を打つと、一時ファイルの絶対パス入りの OSError がトーストに出る。
    断りは ValueError で、文書も現在名も、ディスク上のファイルも動かない。"""
    _box(session)
    before = sorted(path.name for path in session.models_dir.iterdir())
    for bad in ("a*b.json", 'q"x.json', "a\x01b.json", "a\ud800b.json"):
        with pytest.raises(ValueError) as renamed:
            session.rename_document(bad)
        with pytest.raises(ValueError) as copied:
            session.copy_document("untitled-1.json", bad)
        for error in (renamed.value, copied.value):
            assert str(session.models_dir) not in str(error), "断りの文に内部の絶対パスが出ている"

    assert session.current_name == "untitled-1.json"
    assert sorted(path.name for path in session.models_dir.iterdir()) == before


def test_a_name_whose_temporary_files_would_overflow_the_limit_is_refused_where_it_is_written(
    session: Session,
) -> None:
    """落ちたら: 改名が通った名前で、保存の一時ファイル(`.writing`)かサムネイルの一時ファイル(`.png.writing`)が
    ファイル名の上限を超え、以後その文書は自動保存も Ctrl+S もできなくなる。限ちょうどの名前は全部通る。"""
    from duocad.document_name import MAX_NAME_UNITS

    _box(session)
    fits = "n" * (MAX_NAME_UNITS - len(".json")) + ".json"
    too_long = "n" * (MAX_NAME_UNITS - len(".json") + 1) + ".json"
    for refused in (
        lambda: session.rename_document(too_long),
        lambda: session.save_document(too_long),
        lambda: session.copy_document("untitled-1.json", too_long),
    ):
        with pytest.raises(ValueError, match="長すぎる"):
            refused()
    assert session.current_name == "untitled-1.json"
    assert not (session.models_dir / too_long).exists()

    session.rename_document(fits)
    assert session.autosave() is True and session.state_meta()["saved"] is True
    session.save_document()
    assert session.save_thumbnail(fits, _PNG)["saved"] is True


def test_the_name_field_uses_the_same_length_limit_as_the_server() -> None:
    """落ちたら: 画面の名前欄の上限(`FilesPanel.svelte` の `MAX_NAME_UNITS`)がサーバとずれ、通すべき名前を弾く・弾くべき名前を通す。"""
    from duocad.document_name import MAX_NAME_UNITS
    from duocad.paths import REPO_ROOT

    source = (REPO_ROOT / "web" / "src" / "FilesPanel.svelte").read_text(encoding="utf-8")
    match = re.search(r"const MAX_NAME_UNITS = (\d+)", source)
    assert match is not None and int(match.group(1)) == MAX_NAME_UNITS


def test_an_existing_long_named_file_can_still_be_opened_and_renamed_away_from(session: Session) -> None:
    """落ちたら: 長さの検査を読む側にも掛けて、いまある長い名前のファイルが開けない・短い名前へ戻せない。"""
    from duocad.document_name import MAX_NAME_UNITS

    _box(session)
    long_name = "m" * (MAX_NAME_UNITS + 8 - len(".json")) + ".json"
    (session.models_dir / long_name).write_bytes((session.models_dir / "untitled-1.json").read_bytes())
    session.new_document()

    session.open_document(long_name)
    assert session.current_name == long_name
    session.rename_document("short.json")

    assert session.current_name == "short.json" and not (session.models_dir / long_name).exists()
    session.sketch_create("XY")
    assert session.state_meta()["saved"] is True


def test_a_drive_relative_escape_never_touches_the_drive(session: Session) -> None:
    """ドライブ相対パス(`D:outside.json`)は拒否され、実際に何も書かれない(models_dirと同じドライブへすり替えて確かめる)。"""
    _box(session)
    drive = session.models_dir.drive or "C:"
    escape_name = f"{drive}outside-escape-test.json"

    with pytest.raises(ValueError):
        session.save_document(escape_name)

    assert not (session.models_dir / "outside-escape-test.json").exists()


def test_resolved_path_must_stay_inside_models_dir_even_past_a_symlink(
    session: Session, tmp_path: Path
) -> None:
    """判定は解決後のパスで行う: `models_dir` 内の既存リンクが外を指す場合を塞ぐ。
    リンク先は**無い**ものにする(あると `save_document` の「既にある」拒否が先に断り、最終判定が効いているか見えない)。
    Windowsのシンボリックリンクは権限が要るので、権限の要らないジャンクションを張ってから先を消す。
    """
    _box(session)
    session.models_dir.mkdir(parents=True, exist_ok=True)
    outside = tmp_path / "outside"
    link = session.models_dir / "escape.json"
    if os.name == "nt":
        import _winapi

        outside.mkdir()
        _winapi.CreateJunction(str(outside), str(link))  # `cmd /c mklink /J` は一時パスの `&` などで壊れる
        outside.rmdir()
    else:
        link.symlink_to(outside)

    with pytest.raises(ValueError):
        session.save_document("escape.json")

    assert not outside.exists(), "リンクの先(models_dirの外)に書けてしまった"


def test_opening_rebuilds_the_same_shape_and_reaches_every_connection(session: Session) -> None:
    """保存 → 開く → 同じ形。開いた文書は全接続へ届く。形は操作ログから再生されるので、再生経路が壊れていないことの検査でもある。"""
    body, _ = _box(session)
    volume = query.volume(body.shape)
    faces = _brep_topology.face_count(body.shape)
    session.save_document("model.json")

    fresh = Session(DEVIATION, models_dir=session.models_dir)

    async def script(send):
        return await send({"cmd": "open_document", "name": "model.json", "client_op": 3})

    (answer, clients) = _browser(fresh, script)

    assert answer["type"] == "state"
    assert answer["applied"]["change"] == "document"
    assert answer["applied"]["name"] == "model.json"
    assert answer["applied"]["client_op"] == 3
    reopened = fresh.document.bodies[-1]
    assert _brep_topology.face_count(reopened.shape) == faces
    assert query.volume(reopened.shape) == pytest.approx(volume, rel=1e-9)
    assert [entry.verb for entry in fresh.document.log.entries] == [
        entry.verb for entry in session.document.log.entries
    ]
    assert clients[1].payloads, "開いた文書が他の接続へ届いていない"


def test_opening_bumps_the_revision_even_when_the_body_id_repeats(session: Session) -> None:
    """落ちたら: 再生でBodyのidが再現しうるのに版まで元へ戻り、そのidを知るクライアントが前の文書の形を描き続ける。"""
    body, _ = _box(session)
    before = session.body_revision(body.id)
    session.save_document("model.json")

    session.open_document("model.json")

    reopened = session.document.bodies[-1]
    assert session.body_revision(reopened.id) > before


def test_a_failed_open_leaves_the_current_document_alone(session: Session) -> None:
    """**開くのに失敗しても今の文書を壊さない**(新しい文書の上で再生し切ってから差し替える)。"""
    body, _ = _box(session)
    volume = query.volume(body.shape)
    session.models_dir.mkdir(parents=True, exist_ok=True)
    broken = session.models_dir / "broken.json"
    # 版は現行にする(古い版だと版の検査で先に断られ、未知verbの再生失敗の経路に届かない)。
    broken.write_text(
        f'{{"version": {OpLog.FORMAT_VERSION}, "operations": [{{"seq": 1, "verb": "no_such_verb"}}]}}', encoding="utf-8"
    )

    with pytest.raises(KeyError, match="no_such_verb"):
        session.open_document("broken.json")

    assert session.document.bodies[-1] is body
    assert query.volume(body.shape) == pytest.approx(volume)

    async def script(send):
        return await send({"cmd": "open_document", "name": "missing.json"})

    (answer, _clients) = _browser(session, script)
    assert answer["type"] == "error"
    assert query.volume(session.document.bodies[-1].shape) == pytest.approx(volume)


def test_reopening_the_current_document_is_refused_with_another_tab_connected(
    session: Session,
) -> None:
    """落ちたら: 2接続以上で今の文書を開き直せてしまい、別タブの未保存の編集が黙って消える(issue #16)。"""
    _box(session)
    session.save_document("model.json")
    session.open_document("model.json")
    body = session.document.bodies[-1]
    volume = query.volume(body.shape)

    async def script(send):
        return await send({"cmd": "open_document", "name": "model.json"})

    (answer, clients) = _browser(session, script)

    assert answer["type"] == "error"
    assert "model.json" in answer["message"] and "別のタブ" in answer["message"]
    assert session.document.bodies[-1] is body, "拒否されたのに文書が差し替わった"
    assert query.volume(session.document.bodies[-1].shape) == pytest.approx(volume)
    assert clients[1].payloads == [], "拒否された開くが他の接続へ配信された"


def test_reopening_the_current_document_is_allowed_with_only_one_connection(
    session: Session,
) -> None:
    """接続が1つだけなら開き直しは通る(保存前に戻す手立て)。"""
    _box(session)
    session.save_document("model.json")
    session.open_document("model.json")

    answer = send_one(session, {"cmd": "open_document", "name": "model.json"})

    assert answer["type"] == "state"
    assert answer["applied"]["action"] == "open"


def test_new_document_empties_the_document_and_reaches_every_connection(session: Session) -> None:
    """新規は空の文書へ差し替え、全接続へ届く。`name` / `path` は `None`。"""
    _box(session)
    assert session.document.bodies and session.document.log.entries

    async def script(send):
        return await send({"cmd": "new_document", "client_op": 7})

    (answer, clients) = _browser(session, script)

    assert answer["type"] == "state"
    assert answer["applied"]["change"] == "document"
    assert answer["applied"]["action"] == "new"
    assert answer["applied"]["name"] is None
    assert answer["applied"]["path"] is None
    assert answer["applied"]["client_op"] == 7
    assert session.document.bodies == []
    assert session.document.sketches == []
    assert answer["state"]["bodies"] == []
    assert clients[1].payloads, "新規にした文書が他の接続へ届いていない"


def test_copy_document_duplicates_the_file_and_leaves_the_document_alone(session: Session) -> None:
    """落ちたら: 複製が元と違う中身になる、または複製で編集中の文書/ファイル名が動く。"""
    _box(session)
    session.save_document("a.json")
    session.new_document()
    _box(session)
    session.save_document("mine.json")
    log_before = len(session.document.log.entries)

    async def script(send):
        return await send({"cmd": "copy_document", "source": "a.json", "dest": "b.json"})

    (answer, clients) = _browser(session, script)

    assert answer["type"] == "file" and answer["action"] == "copy"
    assert answer["name"] == "b.json" and answer["source"] == "a.json"
    copied = json.loads((session.models_dir / "b.json").read_text(encoding="utf-8"))
    original = json.loads((session.models_dir / "a.json").read_text(encoding="utf-8"))
    assert copied["operations"] == original["operations"]
    assert copied["created"] >= original["created"], "複製は新しいファイル(作成日時は複製した時刻)"
    assert session.state_meta()["current_name"] == "mine.json", "複製で編集中のファイルが動いた"
    assert len(session.document.log.entries) == log_before, "複製がverbとしてログに載った"
    assert clients[1].payloads == [], "複製は状態配信ではない(要求した接続にだけ返る)"
    # 無題の文書が最初の変更で自動保存した `untitled-<n>.json` も居る(意図どおり)。
    assert {item["name"] for item in session.list_documents()["files"]} == {
        "a.json", "b.json", "mine.json", "untitled-1.json", "untitled-2.json",
    }


def test_copy_document_refuses_an_existing_destination_and_bad_names(session: Session) -> None:
    """落ちたら: 複製で既存ファイルが上書きされる(1バイトでも変わる)、または models/ の外を指せる。"""
    _box(session)
    session.save_document("a.json")
    session.sketch_create("XY")
    session.save_document("b.json")
    untouched = (session.models_dir / "b.json").read_bytes()

    with pytest.raises(ValueError) as refusal:
        session.copy_document("a.json", "b.json")
    assert "b.json" in str(refusal.value) and "既にある" in str(refusal.value)
    assert (session.models_dir / "b.json").read_bytes() == untouched

    with pytest.raises(FileNotFoundError):
        session.copy_document("nope.json", "c.json")
    assert not (session.models_dir / "c.json").exists()
    with pytest.raises(ValueError):
        session.copy_document("a.json", "../outside.json")
    with pytest.raises(ValueError):
        session.copy_document("a.json", "a.json")


def test_delete_document_of_another_file_leaves_the_current_one_alone(session: Session) -> None:
    """落ちたら: 編集中でないファイルの削除で、編集中の文書が動くか閉じる。"""
    _box(session)
    session.save_document("old.json")
    session.new_document()
    _box(session)
    session.save_document("mine.json")
    log_before = len(session.document.log.entries)

    async def script(send):
        return await send({"cmd": "delete_document", "name": "old.json"})

    (answer, clients) = _browser(session, script)

    assert answer["type"] == "file" and answer["action"] == "delete" and answer["name"] == "old.json"
    assert not (session.models_dir / "old.json").exists()
    assert session.state_meta()["current_name"] == "mine.json"
    assert len(session.document.log.entries) == log_before
    assert clients[1].payloads == []
    with pytest.raises(FileNotFoundError):
        session.delete_document("old.json")


def test_deleting_the_open_document_closes_it_everywhere(session: Session) -> None:
    """落ちたら: 開いている文書を消しても中身が残り、次の操作の自動保存が消したはずの中身を
    `untitled-<n>.json` として復活させる。または他のタブが消えた文書を出したままになる。"""
    _box(session)
    session.rename_document("mine.json")

    async def script(send):
        return await send({"cmd": "delete_document", "name": "mine.json"})

    (_, clients) = _browser(session, script)

    envelope = next(payload for payload in clients[0].payloads if payload["type"] == "file")
    assert envelope["action"] == "delete" and envelope["closed"] is True
    assert not (session.models_dir / "mine.json").exists()
    assert session.document_open is False
    assert session.document.bodies == [] and session.document.log.entries == []
    for client in clients:
        pushed = [payload for payload in client.payloads if payload["type"] == "state"]
        assert pushed and pushed[-1]["state"]["document_open"] is False

    with pytest.raises(NoDocument):
        _box(session)
    assert list(session.models_dir.glob("*.json")) == []


def test_closed_document_refuses_edits_and_writes_nothing(session: Session) -> None:
    """落ちたら: トップ画面のまま操作が通り、「何も開いていない」が黙って無題の文書になる
    (verb・undo・名前を付ける、のどの口からでも)。"""
    _box(session)
    session.rename_document("mine.json")
    closed = session.close_document()

    assert closed["change"] == "document" and closed["action"] == "close"
    assert session.state_meta()["document_open"] is False
    assert session.current_name is None
    for edit in (
        lambda: _box(session),
        session.undo,
        lambda: session.rename_document("named.json"),
        lambda: session.save_document("named.json"),
    ):
        with pytest.raises(NoDocument):
            edit()
    assert sorted(path.name for path in session.models_dir.glob("*.json")) == ["mine.json"]

    session.new_document()
    assert session.document_open is True
    _box(session)


@pytest.mark.parametrize(
    "name",
    ["new_document", "copy_document", "delete_document", "rename_document", "save_thumbnail", "get_thumbnail"],
)
def test_file_commands_are_for_people_not_for_the_ai(name: str) -> None:
    """ファイルの出し入れは人の操作(`save_document` 等と同じ線。新規・削除は文書を捨てる不可逆な操作でもある)。"""
    from duocad import catalog

    assert name not in catalog.tool_names()
    assert name in catalog.websocket_command_names()


def test_list_documents_reports_names_and_dates_only(session: Session) -> None:
    """`list_documents` が `models_dir` の中身を名前・更新日時・作成日時・サムネイルの版で返す
    (件数・サイズ・画像そのものは返さない)。"""
    _box(session)
    session.save_document("a.json")
    session.new_document()  # a.json を編集中から外す(以後の自動保存が a.json へ行かないように)
    _box(session)
    session.save_document("b.json")

    async def script(send):
        return await send({"cmd": "list_documents"})

    (answer, clients) = _browser(session, script)

    assert answer["type"] == "file" and answer["action"] == "list"
    by_name = {item["name"]: item for item in answer["files"]}
    assert set(by_name) == {"a.json", "b.json", "untitled-1.json", "untitled-2.json"}
    assert set(by_name["a.json"]) == {"name", "mtime", "created", "thumb"}
    assert by_name["a.json"]["mtime"] > 0
    assert by_name["a.json"]["created"] > 0
    assert by_name["a.json"]["thumb"] is None, "撮っていない文書にサムネイルの版がある"
    assert clients[1].payloads == [], "一覧も状態配信ではない(要求した接続にだけ返る)"


def test_list_documents_creates_the_folder_and_skips_unreadable_files(session: Session) -> None:
    """一覧も**無ければ作る**(要件1)。壊れたファイルは例外で丸ごと落ちず、読める分だけ返す。"""
    assert not session.models_dir.exists()

    async def script(send):
        return await send({"cmd": "list_documents"})

    (answer, _clients) = _browser(session, script)
    assert answer["files"] == []
    assert session.models_dir.is_dir()

    (session.models_dir / "broken.json").write_text("not json at all", encoding="utf-8")
    _box(session)
    session.save_document("good.json")

    (answer, _clients) = _browser(session, script)
    assert [item["name"] for item in answer["files"]] == ["good.json", "untitled-1.json"]


def _created(session: Session, name: str):
    return json.loads((session.models_dir / name).read_text(encoding="utf-8")).get("created")


def test_created_is_stamped_once_and_survives_autosave_rename_and_reopen(session: Session) -> None:
    """落ちたら: 作成日時が保存のたびに書き換わる(=更新日時と同じになる)、または改名・開き直しで消える。"""
    _box(session)
    session.save_document("a.json")
    stamped = _created(session, "a.json")
    assert stamped is not None and stamped > 0

    session.sketch_create("XY")
    assert _created(session, "a.json") == stamped
    session.rename_document("b.json")
    assert _created(session, "b.json") == stamped
    session.new_document()
    session.open_document("b.json")
    session.sketch_create("XY")
    assert _created(session, "b.json") == stamped
    assert {item["name"]: item["created"] for item in session.list_documents()["files"]}["b.json"] == stamped


def test_a_file_without_created_keeps_none_instead_of_borrowing_the_mtime(session: Session) -> None:
    """落ちたら: 作成日時を持たない既存ファイルに、開いて保存しただけで作り物の作成日時が入る。"""
    _box(session)
    session.save_document("old.json")
    payload = json.loads((session.models_dir / "old.json").read_text(encoding="utf-8"))
    del payload["created"]
    (session.models_dir / "old.json").write_text(json.dumps(payload), encoding="utf-8")

    session.new_document()
    session.open_document("old.json")
    session.sketch_create("XY")
    assert _created(session, "old.json") is None
    by_name = {item["name"]: item for item in session.list_documents()["files"]}
    assert by_name["old.json"]["created"] is None


def test_a_copy_gets_its_own_created_instead_of_the_source_one(session: Session) -> None:
    """落ちたら: 複製が元のバイト列をそのまま写していて、作成日時が元の文書のままになる。"""
    _box(session)
    session.save_document("a.json")
    payload = json.loads((session.models_dir / "a.json").read_text(encoding="utf-8"))
    payload["created"] = 1.0
    (session.models_dir / "a.json").write_text(json.dumps(payload), encoding="utf-8")
    session.new_document()

    session.copy_document("a.json", "b.json")
    assert _created(session, "b.json") > 1.0
    assert _created(session, "a.json") == 1.0, "複製が元の作成日時を書き換えた"


_PNG = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"\x00" * 32).decode("ascii")


def _thumbnail(session: Session, name: str) -> Path:
    return session.models_dir / ".thumbnails" / f"{name}.png"


def test_a_thumbnail_round_trips_and_is_listed_by_version_only(session: Session) -> None:
    """落ちたら: 預けた絵が返らない、一覧に版が出ない、または付随ファイルが一覧に文書として混ざる。"""
    _box(session)
    session.save_document("a.json")
    log_before = len(session.document.log.entries)

    async def script(send):
        await send({"cmd": "save_thumbnail", "name": "a.json", "png": _PNG})
        return await send({"cmd": "get_thumbnail", "name": "a.json"})

    (answer, clients) = _browser(session, script)

    assert answer["type"] == "file" and answer["action"] == "thumbnail"
    assert answer["png"] == _PNG and answer["thumb"] > 0
    saved = clients[0].payloads[0]
    assert saved["action"] == "save_thumbnail" and saved["saved"] is True
    assert saved["thumb"] == answer["thumb"]
    assert clients[1].payloads == [], "サムネイルは状態配信ではない"
    by_name = {item["name"]: item for item in session.list_documents()["files"]}
    assert set(by_name) == {"a.json", "untitled-1.json"}
    assert by_name["a.json"]["thumb"] == answer["thumb"]
    assert len(session.document.log.entries) == log_before, "サムネイルがverbとしてログに載った"


def test_an_empty_png_removes_the_thumbnail(session: Session) -> None:
    _box(session)
    session.save_document("a.json")
    session.save_thumbnail("a.json", _PNG)
    assert session.save_thumbnail("a.json", "")["thumb"] is None
    assert not _thumbnail(session, "a.json").exists()
    assert session.get_thumbnail("a.json")["png"] is None


def test_a_thumbnail_must_be_a_small_png_inside_models_dir(session: Session) -> None:
    """落ちたら: PNG以外・巨大なデータ・models/ の外を指す名前がディスクへ書かれる。"""
    _box(session)
    session.save_document("a.json")
    with pytest.raises(ValueError):
        session.save_thumbnail("a.json", base64.b64encode(b"GIF89a....").decode("ascii"))
    with pytest.raises(ValueError):
        session.save_thumbnail("a.json", "not base64 !!")
    with pytest.raises(ValueError):
        huge = b"\x89PNG\r\n\x1a\n" + b"\x00" * (300 * 1024)
        session.save_thumbnail("a.json", base64.b64encode(huge).decode("ascii"))
    with pytest.raises(ValueError):
        session.save_thumbnail("../a.json", _PNG)
    assert not (session.models_dir / ".thumbnails").exists()


def test_a_thumbnail_for_a_missing_document_is_skipped_not_refused(session: Session) -> None:
    """落ちたら: 撮ってから送るまでに改名が挟まっただけで、人に通知が出る(または孤児の絵が残る)。"""
    answer = session.save_thumbnail("gone.json", _PNG)
    assert answer["saved"] is False
    assert not _thumbnail(session, "gone.json").exists()


def test_thumbnails_follow_rename_copy_and_delete(session: Session) -> None:
    """落ちたら: 改名・複製・削除の後に、絵が別の文書に付いたまま・消えたまま・残ったままになる。"""
    _box(session)
    session.save_document("a.json")
    session.save_thumbnail("a.json", _PNG)
    version = session.get_thumbnail("a.json")["thumb"]

    session.rename_document("b.json")
    assert not _thumbnail(session, "a.json").exists()
    assert session.get_thumbnail("b.json")["png"] == _PNG

    session.copy_document("b.json", "c.json")
    copied = session.get_thumbnail("c.json")
    assert copied["png"] == _PNG
    assert copied["thumb"] == version, "複製で版が変わると、画面が同じ絵を取り直す"

    session.delete_document("c.json")
    assert not _thumbnail(session, "c.json").exists()


def test_a_new_file_does_not_inherit_a_stale_thumbnail_of_the_same_name(session: Session) -> None:
    """落ちたら: 外で消された文書の絵が、同じ名前で新しく作った文書の絵として出る。"""
    _box(session)
    session.save_document("a.json")
    session.save_thumbnail("a.json", _PNG)
    session.new_document()
    (session.models_dir / "a.json").unlink()
    _box(session)
    session.rename_document("a.json")
    assert session.get_thumbnail("a.json")["png"] is None


def test_renaming_onto_a_stale_thumbnail_drops_it(session: Session) -> None:
    """落ちたら: 外で消された文書の絵が、別の文書をその名前へ改名したときに引き継がれる。"""
    _box(session)
    session.save_document("gone.json")
    session.save_thumbnail("gone.json", _PNG)
    session.new_document()
    (session.models_dir / "gone.json").unlink()
    _box(session)
    session.save_document("mine.json")
    session.rename_document("gone.json")
    assert session.get_thumbnail("gone.json")["png"] is None


def test_saving_under_a_stale_thumbnails_name_drops_it(session: Session) -> None:
    """落ちたら: 外で消された文書の絵が、同じ名前で別名保存した文書の絵として出る(改名の経路は上のテストが見ている)。"""
    _box(session)
    session.save_document("gone.json")
    session.save_thumbnail("gone.json", _PNG)
    session.new_document()
    (session.models_dir / "gone.json").unlink()
    _box(session)
    session.save_document("gone.json")
    assert session.get_thumbnail("gone.json")["png"] is None


def test_renaming_a_document_whose_file_was_deleted_outside_writes_it_again(session: Session) -> None:
    """落ちたら: 編集中のファイルが外で消された後の改名で、新しい名前のファイルができない/中身が空になる(中身は文書が持っている)。"""
    body, _ = _box(session)
    session.save_document("a.json")
    (session.models_dir / "a.json").unlink()

    session.rename_document("b.json")

    assert not (session.models_dir / "a.json").exists()
    reopened = Session(DEVIATION, models_dir=session.models_dir)
    reopened.open_document("b.json")
    assert query.volume(reopened.document.bodies[-1].shape) == pytest.approx(query.volume(body.shape))


def test_a_thumbnail_that_cannot_be_written_is_reported_not_raised(
    session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """落ちたら: 付随ファイルを書けないだけで、人が何もしていないのにエラーの通知が出る。"""
    import duocad.document_store as store_module

    _box(session)
    session.save_document("a.json")

    def refuse(*_args, **_kwargs):
        raise PermissionError("別のプログラムが開いている")

    monkeypatch.setattr(store_module.os, "replace", refuse)
    answer = session.save_thumbnail("a.json", _PNG)
    assert answer["saved"] is False and answer["thumb"] is None
    assert any("サムネイル" in warning for warning in session.warnings)


def test_relative_export_paths_go_under_exports_dir(session: Session) -> None:
    """相対の書き出し先は起動ディレクトリではなく `exports_dir` へ解決される。"""
    _box(session)

    async def script(send):
        return await send({"cmd": "export_step", "path": "nested/part.step"})

    (answer, _clients) = _browser(session, script)
    target = session.exports_dir / "nested" / "part.step"
    assert Path(answer["path"]) == target
    assert target.is_file() and target.stat().st_size > 0


def test_relative_export_paths_cannot_escape_exports_dir(session: Session) -> None:
    """`..` と別ドライブのドライブ相対パス(`Z:x.step`)が `exports_dir` の外へ書けてしまう。
    後者は `resolve()` の後に包含を判定する順序が崩れると通る。
    """
    _box(session)
    escapes = ["../outside.step"]
    if session.exports_dir.drive:
        other = "Z" if session.exports_dir.drive.upper() != "Z:" else "Y"
        escapes.append(f"{other}:outside.step")
    for path in escapes:
        with pytest.raises(ValueError, match="export/の外"):
            session.export_step_file(path)


def test_export_never_overwrites_a_saved_document_or_writes_a_wrong_extension(
    session: Session, tmp_path: Path
) -> None:
    """落ちたら: 絶対パスで保存済みの `models/*.json`(か、それへのハードリンク)を指す書き出しが文書を STEP/STL で潰す。
    形式と合わない拡張子(`.json` / `.txt` / 拡張子なし)も断る。絶対パスそのものは許す(MCPの明示パス)。"""
    _box(session)
    session.save_document("precious.json")
    precious = session.models_dir / "precious.json"
    before = precious.read_bytes()
    alias = tmp_path / "alias.step"
    os.link(precious, alias)

    for path in (precious, tmp_path / "x.txt", tmp_path / "noext", "relative.json", alias):
        with pytest.raises(ValueError):
            session.export_step_file(str(path))
        with pytest.raises(ValueError):
            session.export_stl_file(str(path))
    with pytest.raises(ValueError, match="拡張子"):
        session.export_step_file(str(tmp_path / "part.stl"))
    with pytest.raises(ValueError, match="拡張子"):
        session.export_stl_file(str(tmp_path / "part.step"))
    with pytest.raises(ValueError):
        session.export_stl_file(str(tmp_path / "a*b.stl"))

    assert precious.read_bytes() == before, "保存済みの文書が書き出しで書き換わった"
    assert not (session.exports_dir / "relative.json").exists()
    for good, exporter in (
        ("a.STEP", session.export_step_file),
        ("b.stp", session.export_step_file),
        ("c.stl", session.export_stl_file),
    ):
        assert Path(exporter(str(tmp_path / good))["path"]).is_file()


def test_stl_export_always_uses_the_fixed_deviation(session: Session, tmp_path: Path) -> None:
    """落ちたら: 粗さを選ぶ口が復活している(`io_step.STL_DEVIATION` 固定)。曲面を持つ形で測ること: 立方体は
    平面だけで三角形が12枚のままファイルサイズが変わらず(684B == 684B)、検査にならない。
    """
    shape = _cylinder(session, 10.0, SIDE).shape
    written = tmp_path / "part.stl"

    async def script(send):
        # 偏差を送っても効かない(表に無い引数は `_dispatch` が拾わない)。
        return await send({"cmd": "export_stl", "path": str(written), "deviation": 0.2})

    (answer, _clients) = _browser(session, script)

    assert answer["action"] == "export_stl"
    assert answer["deviation"] == io_step.STL_DEVIATION
    fixed = _triangle_count(shape, io_step.STL_DEVIATION)
    assert fixed > _triangle_count(shape, 0.2), "固定値と0.2mmで三角形数が同じでは検査にならない"
    assert int.from_bytes(written.read_bytes()[80:84], "little") == fixed


def _triangle_count(shape, deviation: float) -> int:
    payload = kernel.tessellate(shape, deviation, kernel.DEFAULT_ANGULAR_DEFLECTION)
    return sum(len(face["indices"]) // 3 for face in payload["faces"])


def test_the_history_position_is_published(session: Session) -> None:
    """**どこまで戻れるか**が配られる(真偽だけでは3回undoと1回undoが同じに見える)。"""
    _box(session)
    session.undo()
    session.undo()

    state = session.state_meta()
    assert state["redo_count"] == 2
    assert state["can_redo"] is True

    session.redo()
    assert session.state_meta()["redo_count"] == 1


def _two_solid_step(tmp_path: Path) -> Path:
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
    from OCP.gp import gp_Pnt

    box_a = BRepPrimAPI_MakeBox(20.0, 10.0, 5.0).Shape()
    box_b = BRepPrimAPI_MakeBox(gp_Pnt(50.0, 0.0, 0.0), 6.0, 6.0, 6.0).Shape()
    step_path = tmp_path / "parts.step"
    kernel.write_step(kernel.make_compound([box_a, box_b]), str(step_path))
    return step_path


def test_the_state_does_not_ship_the_embedded_step_text(session: Session, tmp_path: Path) -> None:
    """状態配信のログはSTEP本文を運ばず文字数だけを出す(PCケースのSTEPは4.6MBで、`state_meta()` は操作のたびに全部配られる)。
    保存(`to_json`)は本文を書く。
    """
    step_path = _two_solid_step(tmp_path)
    session.import_step(str(step_path))
    packed = session.document.log.entries[-1].args[embedded_step.ARG]

    entry = session.state_meta()["log"][-1]

    assert entry["verb"] == "import_step"
    assert entry["args"]["source_name"] == "parts.step"
    assert entry["args"][embedded_step.ARG] != packed
    assert str(len(packed)) in entry["args"][embedded_step.ARG], "何文字あるかは出す"
    assert session.document.log.entries[-1].args[embedded_step.ARG] == packed, "ログ本体を壊さない"

    session.save_document("with-step.json")
    saved = json.loads((session.models_dir / "with-step.json").read_text(encoding="utf-8"))
    assert saved["operations"][-1]["args"][embedded_step.ARG] == packed, "保存側は本文を書くこと"


def test_renaming_after_a_failed_autosave_writes_the_document_again_instead_of_calling_it_saved(
    session: Session, monkeypatch
) -> None:
    """落ちたら: 自動保存が書けなかった後の改名が、古いままのファイルを移しただけで「保存済み」に戻す(最後の変更がファイルに無い)。"""
    sketch_id = session.sketch_create("XY")["sketch_id"]

    def broken(*_args, **_kwargs):
        raise OSError("disk full")

    with monkeypatch.context() as patch:
        patch.setattr("duocad.document_store.os.replace", broken)
        session.add_circle(sketch_id, [0.0, 0.0], 10.0)
    assert session.state_meta()["saved"] is False

    session.rename_document("renamed.json")

    assert session.state_meta()["saved"] is True
    written = json.loads((session.models_dir / "renamed.json").read_text(encoding="utf-8"))["operations"]
    assert len(written) == len(session.document.log.entries)


def test_renaming_when_the_rewrite_fails_too_stays_unsaved_and_warns(session: Session, monkeypatch) -> None:
    """落ちたら: 書き直しも失敗したのに「保存済み」と表示する、または改名そのものが例外で落ちて移した後の状態が食い違う。"""
    sketch_id = session.sketch_create("XY")["sketch_id"]

    def broken(*_args, **_kwargs):
        raise OSError("disk full")

    with monkeypatch.context() as patch:
        patch.setattr("duocad.document_store.os.replace", broken)
        session.add_circle(sketch_id, [0.0, 0.0], 10.0)
    with monkeypatch.context() as patch:
        real_replace = os.replace

        def refuse_rewrite(source, target):
            if Path(source).suffix == ".writing":
                raise OSError("disk full")
            return real_replace(source, target)

        patch.setattr(os, "replace", refuse_rewrite)
        session.rename_document("renamed.json")

    assert session.current_name == "renamed.json" and (session.models_dir / "renamed.json").exists()
    assert session.state_meta()["saved"] is False
    assert any("自動保存できなかった" in line for line in session.warnings)


def test_listing_documents_waits_for_a_save_in_progress(session: Session, monkeypatch) -> None:
    """落ちたら: 一覧が書き込み中のファイルを錠なしで開く。Windows では開いている間の `os.replace` が PermissionError になり、
    書き手の自動保存が失敗して `saved=False` が点滅する。"""
    import concurrent.futures
    import threading

    _box(session)
    entered = threading.Event()
    release = threading.Event()
    real_replace = os.replace

    def paused(source, target):
        entered.set()
        assert release.wait(10)
        return real_replace(source, target)

    monkeypatch.setattr(os, "replace", paused)
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        saving = pool.submit(session.save_document)
        try:
            assert entered.wait(10)
            listing = pool.submit(session.list_documents)
            with pytest.raises(TimeoutError):
                listing.result(timeout=0.3)
        finally:
            release.set()
        assert saving.result(timeout=10)["action"] == "save"
        assert listing.result(timeout=10)["files"][0]["name"] == session.current_name

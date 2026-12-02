"""verb の失敗の記録(`duocad/failure_log.py`)と体積の上下限の検査。"""
from __future__ import annotations

import json
import sys

import pytest

from duocad import brep_checks, failure_log
from duocad.paths import REPO_ROOT
from duocad.server import Session
from session_support import SIDE, box, select

sys.path.insert(0, str(REPO_ROOT / "tools"))
import failures as failures_tool  # noqa: E402


def _cube(tmp_path) -> tuple:
    session = Session(0.2, models_dir=tmp_path / "models", exports_dir=tmp_path / "export", failures_dir=tmp_path / "failures")
    body, _sketch = box(session)
    return session, body


def test_a_kernel_failure_is_kept_once_per_input_and_replays(tmp_path) -> None:
    """立方体の辺を一辺より大きい半径で丸めると OCCT が断る。同じ入力の2回目は回数だけ増え、記録から同じ失敗を再生できる。
    落ちたら、失敗が残らないか、プレビューのたびに記録が増えるか、再生に要る文書・選択が欠けている。"""
    session, body = _cube(tmp_path)
    for _ in range(2):
        select(session, [{"body": body.id, "kind": "edge", "index": 1}])
        with pytest.raises(ValueError):
            session.fillet(SIDE * 5)
    records = failure_log.load_records(tmp_path / "failures")
    assert len(records) == 1
    assert (records[0]["verb"], records[0]["kind"], records[0]["count"]) == ("fillet", "kernel", 2)

    assert failures_tool.main(["replay", records[0]["key"], "--dir", str(tmp_path / "failures")]) == 0


def test_an_input_error_is_not_kept(tmp_path) -> None:
    """何も選ばずに丸めるのは入力の誤り。落ちたら、定期の確認が入力の断りで埋まる。"""
    session, _body = _cube(tmp_path)
    session.clear_selection()
    with pytest.raises(ValueError):
        session.fillet(1.0)
    assert failure_log.load_records(tmp_path / "failures") == []


def test_a_failing_record_does_not_hide_the_verb_error(tmp_path) -> None:
    """記録の置き場が書けない(ファイルが塞いでいる)ときも、verb の失敗はそのまま呼び手へ届く。"""
    (tmp_path / "failures").write_text("not a directory", encoding="utf-8")
    session, body = _cube(tmp_path)
    select(session, [{"body": body.id, "kind": "edge", "index": 1}])
    with pytest.raises(ValueError):
        session.fillet(SIDE * 5)


def test_mark_hides_a_record_from_the_list(tmp_path, capsys) -> None:
    """印を付けた失敗は一覧から消え、`--all` で戻る。落ちたら定期の確認が同じものを毎回出す。"""
    session, body = _cube(tmp_path)
    select(session, [{"body": body.id, "kind": "edge", "index": 1}])
    with pytest.raises(ValueError):
        session.fillet(SIDE * 5)
    key = failure_log.load_records(tmp_path / "failures")[0]["key"]
    where = ["--dir", str(tmp_path / "failures"), "--marks", str(tmp_path / "marks.json")]
    failures_tool.main(["mark", key, "--status", "expected", "--note", "半径が一辺を超える", *where])
    capsys.readouterr()
    failures_tool.main(["list", *where])
    assert key not in capsys.readouterr().out
    failures_tool.main(["list", "--all", *where])
    assert key in capsys.readouterr().out
    assert json.loads((tmp_path / "marks.json").read_text(encoding="utf-8"))[key]["status"] == "expected"


@pytest.mark.parametrize(
    "mode, after, ok",
    [
        ("union", 120.0, True),
        ("union", 90.0, False),  # 大きい方(100)より小さい: 相手が落ちた
        ("union", 150.0, True),  # 離れた2つの和はちょうど合計
        ("union", 151.0, False),
        ("cut", 60.0, True),
        ("cut", 101.0, False),  # 差が元より大きい
        ("cut", 40.0, False),  # 相手(50)を全部引いても 50 は残る
        ("intersect", 50.0, True),
        ("intersect", 51.0, False),  # 積が小さい方より大きい
    ],
)
def test_volume_bounds(mode: str, after: float, ok: bool) -> None:
    """体積 100 の相手に体積 50 を和・差・積したときの、結果の体積の上下限。落ちたら壊れた結果を通すか、正しい結果を断る。"""
    if ok:
        brep_checks._require_volume_bounds(mode, 100.0, 50.0, after, mode)
    else:
        with pytest.raises(brep_checks.KernelFailure):
            brep_checks._require_volume_bounds(mode, 100.0, 50.0, after, mode)

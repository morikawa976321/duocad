"""`OpLog.rollback_to` / `Session.roll_back`(`run_script` の全部取り消し)の契約。"""
from __future__ import annotations

import pytest

from duocad import oplog
from duocad.oplog import OpLog, VerbHandler
from session_support import session_with_box


def _log_with(verbs: list[str], monkeypatch, *, failing: str | None = None) -> tuple[OpLog, list[str]]:
    """何もしない verb を並べたログ。取り消した順を `trail` に残す。`failing` の verb は取り消しで落ちる。"""
    trail: list[str] = []

    def undo(_document, operation):
        if operation.verb == failing:
            raise RuntimeError("undo failed")
        trail.append(operation.verb)

    for verb in set(verbs):
        monkeypatch.setitem(oplog._VERB_REGISTRY, verb, VerbHandler(do=lambda d, o: None, undo=undo))
    log = OpLog()
    for verb in verbs:
        log.append(verb, {})
    return log, trail


def test_rollback_undoes_down_to_the_position_and_leaves_no_redo_tail(monkeypatch):
    """落ちたら、全部取り消した後に `redo` で失敗した途中の操作が戻せてしまう(`undo` の繰り返しとの違い)。"""
    log, trail = _log_with(["a", "b", "c", "d"], monkeypatch)
    undone = log.rollback_to(None, 1)
    assert [operation.verb for operation in undone] == ["d", "c", "b"]
    assert trail == ["d", "c", "b"]
    assert [operation.verb for operation in log.entries] == ["a"]
    assert not log.can_redo and log.redo_count == 0


def test_undo_in_a_loop_keeps_the_tail_which_is_what_rollback_exists_to_avoid(monkeypatch):
    log, _ = _log_with(["a", "b", "c"], monkeypatch)
    log.undo(None)
    log.undo(None)
    assert log.can_redo and log.redo_count == 2


def test_rollback_to_the_current_length_does_nothing(monkeypatch):
    log, trail = _log_with(["a", "b"], monkeypatch)
    assert log.rollback_to(None, 2) == []
    assert trail == [] and len(log.entries) == 2


def test_rollback_next_append_numbers_from_the_new_end(monkeypatch):
    log, _ = _log_with(["a", "b", "c"], monkeypatch)
    log.rollback_to(None, 1)
    assert log.append("a", {}).seq == 2


@pytest.mark.parametrize("length", [-1, 4])
def test_a_position_outside_the_log_is_refused(monkeypatch, length):
    log, _ = _log_with(["a", "b", "c"], monkeypatch)
    with pytest.raises(ValueError):
        log.rollback_to(None, length)
    assert len(log.entries) == 3


def test_a_failing_undo_stops_where_it_failed_and_keeps_the_tail_so_redo_can_recover(monkeypatch):
    log, trail = _log_with(["a", "b", "c"], monkeypatch, failing="b")
    with pytest.raises(RuntimeError):
        log.rollback_to(None, 0)
    assert trail == ["c"]
    assert [operation.verb for operation in log.entries] == ["a", "b"]
    assert log.redo_count == 1


def test_session_roll_back_removes_what_was_added_and_broadcasts_once():
    session = session_with_box()
    session.sketch_create("XY")
    start = len(session.document.log.entries)
    session.sketch_create("XZ")
    session.sketch_create("YZ")
    events: list[dict] = []
    session.add_listener(events.append)

    result = session.roll_back(start)

    assert result == {"rolled_back": 2}
    assert len(session.document.sketches) == 1
    assert not session.document.log.can_redo
    assert len(events) == 1 and events[0]["rolled_back"] == 2 and events[0]["verb"] == "undo"


def test_session_roll_back_with_nothing_to_undo_broadcasts_nothing():
    session = session_with_box()
    session.sketch_create("XY")
    events: list[dict] = []
    session.add_listener(events.append)
    assert session.roll_back(len(session.document.log.entries)) == {"rolled_back": 0}
    assert events == []

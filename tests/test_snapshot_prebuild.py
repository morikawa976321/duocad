"""起動後の先読み(`duocad/snapshot_prebuild.py`、issue #310)。

落ちたら: 先読みが文書の JSON を書き換えた・対象でない文書まで再生した・先読みで作ったスナップショットが開く側で使えない・
同じ文書を起動のたびに調べ直している。子プロセスを立てるので 1 回 5 秒前後かかる(import が主)。
"""
from __future__ import annotations

import os
import threading
from pathlib import Path

import pytest

from duocad import document_snapshot
from duocad.oplog import OpLog
from duocad.server import Session
from duocad.snapshot_prebuild import Prebuilder
from session_support import box, pad, select


def _write_document(models: Path, name: str, *, extra_pad: bool = False) -> Path:
    """押し出しを含む小さな文書を `models` に書く(別の `Session` で作って保存する)。"""
    maker = Session(0.2, models_dir=models)
    box(maker)
    if extra_pad:
        pad(maker, 10.0, 10.0, 5.0, corner=(40.0, 0.0))
    maker.rename_document(name)  # 自動保存の untitled-N.json を改名する(別のファイルを残さない)
    return models / name


def _status(store, path: Path) -> str:
    return store.snapshot_status(path, document_snapshot.file_digest(path.read_bytes()))


@pytest.fixture()
def models(tmp_path) -> Path:
    return tmp_path / "models"


def test_the_prebuilder_makes_snapshots_the_next_open_reads_without_replaying(models, monkeypatch) -> None:
    """起動後の先読みが、スナップショットの無い文書を子プロセスで再生して預ける。開く側は再生しない。文書の JSON は書き換えない。"""
    monkeypatch.setenv("DUOCAD_SNAPSHOT_MIN_BUILD_SECONDS", "0")  # 子にも継がれる
    paths = [_write_document(models, "a.json"), _write_document(models, "b.json", extra_pad=True)]
    before = {path: path.read_bytes() for path in paths}
    server = Session(0.2, models_dir=models, opened=False)
    assert all(_status(server.store, path) == "missing" for path in paths)

    prebuilder = Prebuilder(server.store, start_delay=0.0)
    try:
        prebuilder.run_once()
    finally:
        prebuilder.stop()

    assert prebuilder.built == 2 and prebuilder.failed == 0
    assert {path: path.read_bytes() for path in paths} == before, "先読みは文書の JSON を書かない"
    assert all(_status(server.store, path) == "ready" for path in paths)
    monkeypatch.setattr(document_snapshot, "MIN_BUILD_SECONDS", 0.0)
    monkeypatch.setattr(OpLog, "replay", lambda self, document: pytest.fail("再生した(先読みの結果を使えなかった)"))
    for name in ("a.json", "b.json"):
        opened = Session(0.2, models_dir=models, opened=False)
        opened.open_document(name)
        assert opened.document.bodies


def test_documents_that_replay_fast_get_a_light_marker_and_are_not_checked_again(models) -> None:
    """再生が速い文書は、スナップショットの代わりに印を預ける。次の起動では子を立てず、開くときは再生で開く(印は残る)。"""
    path = _write_document(models, "small.json")
    server = Session(0.2, models_dir=models, opened=False)

    first = Prebuilder(server.store, start_delay=0.0)
    try:
        first.run_once()
    finally:
        first.stop()
    assert first.built == 1
    assert _status(server.store, path) == "light"

    second = Prebuilder(server.store, start_delay=0.0)
    try:
        second.run_once()
    finally:
        second.stop()
    assert second.built == 0, "印のある文書は調べ直さない(子も立てない)"

    server.open_document("small.json")
    assert server.document.bodies
    assert _status(server.store, path) == "light", "再生で開いても印は消えない"


def test_the_prebuilder_skips_the_open_document_and_only_the_newest_ones(models, monkeypatch) -> None:
    """いま開いている文書は飛ばす。対象は更新日時の新しい `limit` 件だけ。"""
    monkeypatch.setenv("DUOCAD_SNAPSHOT_MIN_BUILD_SECONDS", "0")
    paths = [_write_document(models, f"d{number}.json") for number in range(3)]
    for number, path in enumerate(paths):
        os.utime(path, (1_000_000 + number, 1_000_000 + number))  # d2 が最も新しい
    server = Session(0.2, models_dir=models, opened=False)

    prebuilder = Prebuilder(server.store, current_name=lambda: "d2.json", limit=2, start_delay=0.0)
    try:
        assert prebuilder._candidates() == ["d2.json", "d1.json"]
        prebuilder.run_once()
    finally:
        prebuilder.stop()

    assert prebuilder.built == 1
    assert [_status(server.store, path) for path in paths] == ["missing", "ready", "missing"]


def test_every_document_is_a_candidate_by_default(models) -> None:
    """既定の `limit` は、少数の最近の文書でなく全文書を対象にする(どの文書を開いても測り直さないため)。"""
    for number in range(8):
        _write_document(models, f"d{number}.json")
    server = Session(0.2, models_dir=models, opened=False)
    assert len(Prebuilder(server.store, start_delay=0.0)._candidates()) == 8


def test_a_changed_file_is_a_candidate_again_and_a_ready_one_is_not(models, monkeypatch) -> None:
    """ファイルが変われば古いスナップショットは鍵が合わず、また対象になる。合っているものは対象にしない。"""
    monkeypatch.setenv("DUOCAD_SNAPSHOT_MIN_BUILD_SECONDS", "0")
    path = _write_document(models, "a.json")
    server = Session(0.2, models_dir=models, opened=False)
    monkeypatch.setattr(document_snapshot, "MIN_BUILD_SECONDS", 0.0)
    opened = Session(0.2, models_dir=models, opened=False)
    opened.open_document("a.json")  # 再生で開き、スナップショットを預ける(測った控えはまだ無い)
    prebuilder = Prebuilder(server.store, start_delay=0.0)
    assert _status(server.store, path) == "partial"
    assert prebuilder._candidates() == ["a.json"], "測った控えが揃っていない文書は対象のまま"
    assert opened.prepare_warm() == "ready"
    assert prebuilder._candidates() == []

    pad(opened, 10.0, 10.0, 5.0, corner=(40.0, 0.0))  # 自動保存がファイルを書き換える
    opened.autosaver.drain()
    assert _status(server.store, path) != "missing", "開いた側の自動保存が新しい鍵で預け直す"
    path.write_bytes(path.read_bytes() + b"\n")  # 外から1バイト変える
    assert prebuilder._candidates() == ["a.json"]


def test_stopping_before_the_delay_never_starts_a_child(models) -> None:
    """起動直後に止めれば、待ち時間のうちに終わり、子を立てない。"""
    _write_document(models, "a.json")
    server = Session(0.2, models_dir=models, opened=False)
    prebuilder = Prebuilder(server.store, start_delay=60.0)
    prebuilder.start()
    prebuilder.stop()
    prebuilder._thread.join(5.0)
    assert not prebuilder._thread.is_alive()
    assert prebuilder.built == 0 and prebuilder._workers == []


class _FakeWorker:
    """子の代わり。`request` は使い手が決める。"""

    def __init__(self, command) -> None:
        pass

    def close(self) -> None:
        pass


def test_children_run_side_by_side_and_each_document_is_built_once(models, monkeypatch) -> None:
    """落ちたら、子を1本ずつしか使っておらず、更新後の測り直しが文書の数に比例して長引く(同時に2要求が届かなければ待ちが切れる)。"""
    from duocad import snapshot_prebuild

    for number in range(4):
        _write_document(models, f"d{number}.json")
    server = Session(0.2, models_dir=models, opened=False)
    meeting = threading.Barrier(2, timeout=15.0)
    served: list = []

    class Pair(_FakeWorker):
        def request(self, message, timeout, cancel=None):
            meeting.wait()
            served.append(message["name"])
            return {}

    monkeypatch.setattr(snapshot_prebuild.worker_process, "WorkerProcess", Pair)
    monkeypatch.setattr(os, "cpu_count", lambda: 8)
    prebuilder = Prebuilder(server.store, start_delay=0.0, workers=2)
    prebuilder.run_once()

    assert sorted(served) == ["d0.json", "d1.json", "d2.json", "d3.json"]
    assert prebuilder.built == 4 and prebuilder.failed == 0
    assert prebuilder._workers == [], "終わった筋は子を閉じる"


def test_a_document_stored_while_it_waited_in_the_queue_is_not_built_again(models, monkeypatch) -> None:
    """列に並んでいる間に人の操作で預けられた文書は、子に再生させ直さない。"""
    from duocad import snapshot_prebuild

    monkeypatch.setattr(document_snapshot, "MIN_BUILD_SECONDS", 0.0)
    path = _write_document(models, "a.json")
    _write_document(models, "b.json")
    opened = Session(0.2, models_dir=models, opened=False)
    opened.open_document("a.json")
    assert opened.prepare_warm() == "ready"
    served: list = []

    class Recording(_FakeWorker):
        def request(self, message, timeout, cancel=None):
            served.append(message["name"])
            return {}

    monkeypatch.setattr(snapshot_prebuild.worker_process, "WorkerProcess", Recording)
    prebuilder = Prebuilder(opened.store, start_delay=0.0, workers=1)
    prebuilder._queue.extend(["a.json", "b.json"])
    prebuilder._lane()
    assert served == ["b.json"]
    assert _status(opened.store, path) == "ready"


def test_opening_a_queued_document_takes_it_out_of_the_queue_and_opening_a_running_one_waits(models) -> None:
    """順番の来ていない文書を人が開いたら列から外して待たず、控えの無い文書を再生中なら終わるまで待つ(止めない)。"""
    _write_document(models, "b.json")
    server = Session(0.2, models_dir=models, opened=False)
    prebuilder = Prebuilder(server.store, start_delay=0.0)
    prebuilder._queue.extend(["a.json", "b.json"])

    prebuilder.wait_for("a.json", 10.0)
    assert list(prebuilder._queue) == ["b.json"], "人の再生で開くので、子には再生させない"

    assert prebuilder._take() == "b.json"
    waiter = threading.Thread(target=prebuilder.wait_for, args=("b.json", 10.0))
    waiter.start()
    waiter.join(0.3)
    assert waiter.is_alive(), "子が再生している最中は待つ"
    assert not prebuilder._building["b.json"].cancel.is_set(), "控えの無い文書の子は止めない"
    with prebuilder._lock:
        prebuilder._building.pop("b.json").done.set()
    waiter.join(5.0)
    assert not waiter.is_alive()


def test_opening_a_partly_stored_document_stops_its_child_instead_of_waiting(models, monkeypatch) -> None:
    """落ちたら、控えから開ける文書を人が開いたのに先読みの終わりを待っている、子が生きたまま人の側が開き始める、
    または子を止めた筋が残りの列を作らない。"""
    from duocad import snapshot_prebuild
    from duocad.worker_process import WorkerCancelled

    monkeypatch.setattr(document_snapshot, "MIN_BUILD_SECONDS", 0.0)
    path = _write_document(models, "a.json")
    _write_document(models, "b.json")
    Session(0.2, models_dir=models, opened=False).open_document("a.json")  # 再生で開くと、測った控えの無い控えが残る
    server = Session(0.2, models_dir=models, opened=False)
    assert _status(server.store, path) == "partial"
    started = threading.Event()
    events: list = []

    class Slow(_FakeWorker):
        def request(self, message, timeout, cancel=None):
            if message["name"] != "a.json":
                events.append(message["name"])
                return {}
            started.set()
            if cancel.wait(10.0):
                raise WorkerCancelled()
            return {}

        def close(self) -> None:
            events.append("closed")

    monkeypatch.setattr(snapshot_prebuild.worker_process, "WorkerProcess", Slow)
    prebuilder = Prebuilder(server.store, start_delay=0.0, workers=1)
    prebuilder._queue.extend(["a.json", "b.json"])
    lane = threading.Thread(target=prebuilder._lane)
    lane.start()
    assert started.wait(10.0)

    prebuilder.wait_for("a.json", 5.0)
    assert events[:1] == ["closed"], "子を閉じてから戻る"
    lane.join(10.0)
    assert not lane.is_alive()
    assert "b.json" in events and prebuilder.failed == 0


def test_candidates_follow_the_last_use_and_opening_marks_it(models, monkeypatch) -> None:
    """落ちたら、先読みの順が最後に開いた時刻でなく、ファイルの更新日時だけで決まっている。"""
    old, new = _write_document(models, "old.json"), _write_document(models, "new.json")
    os.utime(old, (1_000_000, 1_000_000))
    os.utime(new, (2_000_000, 2_000_000))
    server = Session(0.2, models_dir=models, opened=False)
    store = server.store
    prebuilder = Prebuilder(store, start_delay=0.0)
    assert prebuilder._candidates() == ["new.json", "old.json"]

    snapshot = store._snapshot_path(old)
    snapshot.parent.mkdir(exist_ok=True)
    snapshot.write_bytes(b"older code's snapshot")  # 鍵の合わない古い控え。更新日時が最後に使った時刻を残している
    os.utime(snapshot, (3_000_000, 3_000_000))
    assert prebuilder._candidates() == ["old.json", "new.json"]

    monkeypatch.setattr(document_snapshot, "MIN_BUILD_SECONDS", 0.0)
    opened = Session(0.2, models_dir=models, opened=False)
    opened.open_document("new.json")  # 再生で開いて預ける
    for path in (new, store._snapshot_path(new)):
        os.utime(path, (1_000_000, 1_000_000))
    assert store.last_used(new) == 1_000_000
    Session(0.2, models_dir=models, opened=False).open_document("new.json")  # 預けたもので開く
    assert store.last_used(new) > 1_500_000_000, "開くと、スナップショットの更新日時が開いた時刻になる"


def test_a_document_a_person_opened_while_the_queue_was_made_is_not_built(models, monkeypatch) -> None:
    """落ちたら、候補を調べている最中に人が開いた文書を、後から子が重ねて再生する。"""
    from duocad import snapshot_prebuild

    for number in range(3):
        _write_document(models, f"d{number}.json")
    server = Session(0.2, models_dir=models, opened=False)
    served: list = []

    class Recording(_FakeWorker):
        def request(self, message, timeout, cancel=None):
            served.append(message["name"])
            return {}

    monkeypatch.setattr(snapshot_prebuild.worker_process, "WorkerProcess", Recording)
    prebuilder = Prebuilder(server.store, start_delay=0.0, workers=1)
    prebuilder.wait_for("d1.json")  # 列がまだ無いうちに、人が開く
    prebuilder.run_once()
    assert sorted(served) == ["d0.json", "d2.json"]


def test_nothing_is_started_after_stop(models, monkeypatch) -> None:
    """落ちたら、止めた後に子を立てる(重い文書なら 300 秒まで再生を続ける)。"""
    from duocad import snapshot_prebuild

    _write_document(models, "a.json")
    server = Session(0.2, models_dir=models, opened=False)
    created: list = []

    class Counting(_FakeWorker):
        def __init__(self, command) -> None:
            created.append(self)

    monkeypatch.setattr(snapshot_prebuild.worker_process, "WorkerProcess", Counting)
    prebuilder = Prebuilder(server.store, start_delay=0.0)
    prebuilder.stop()
    assert prebuilder._build(snapshot_prebuild._Lane(), "a.json", threading.Event()) is False
    assert not created


def test_a_request_cancelled_by_stop_closes_and_forgets_the_child(models, monkeypatch) -> None:
    """落ちたら、要求の途中で止められた子が残る(`request` は閉じた子を黙って作り直すので、止めても取り消せない)。"""
    from duocad import snapshot_prebuild
    from duocad.worker_process import WorkerCancelled

    _write_document(models, "a.json")
    server = Session(0.2, models_dir=models, opened=False)
    prebuilder = Prebuilder(server.store, start_delay=0.0)
    closed: list = []

    class Stopping(_FakeWorker):
        def request(self, message, timeout, cancel=None):
            prebuilder.stop()
            assert cancel.is_set(), "止められたら取り消せるように、要求へ渡した `cancel` を立てる"
            raise WorkerCancelled()

        def close(self) -> None:
            closed.append(self)

    monkeypatch.setattr(snapshot_prebuild.worker_process, "WorkerProcess", Stopping)
    prebuilder._queue.append("a.json")
    prebuilder._lane()
    assert closed and prebuilder._workers == [] and prebuilder._building == {}


def test_a_rebuild_does_not_change_the_order_people_last_used_documents(models, monkeypatch) -> None:
    """落ちたら、先読みが作り直したスナップショットの更新日時が使った順を上書きし、次の更新後の順が逆さになる。"""
    from duocad import snapshot_prebuild

    monkeypatch.setattr(snapshot_prebuild, "_SESSION", None)  # 子の持ち物を、このテストの後に残さない
    old, new = _write_document(models, "old.json"), _write_document(models, "new.json")
    os.utime(old, (1_000_000, 1_000_000))
    os.utime(new, (2_000_000, 2_000_000))
    monkeypatch.setattr(document_snapshot, "MIN_BUILD_SECONDS", 0.0)
    store = Session(0.2, models_dir=models, opened=False).store
    for name in ("new.json", "old.json"):  # 使った順の逆に作り直しても
        snapshot_prebuild._handle({"op": "prebuild", "models_dir": str(models), "name": name})
    assert store.last_used(old) == 1_000_000 and store.last_used(new) == 2_000_000
    assert _status(store, old) == "ready" and _status(store, new) == "ready"

"""起動後のアイドル時に、文書の再生結果と測った控え(`document_snapshot`)を先に作る(issue #310)。

スナップショットは、再生に時間がかかる文書を一度開いて(再生して)閉じた後にできる。新しく作った文書・他の環境で編集した文書・コードを
更新した後の文書の1回目は再生で開き、開いた直後の配信(境界箱・体積・三角形分割)も測ることになるので、サーバの起動後に裏で先に
済ませておく。**どの文書を開いても測り直さない**ことが目的なので、対象は全文書(最後に使った順。`DocumentStore.last_used`)。

- **再生と測定は子プロセスで行う。** サーバのプロセスは GIL を使わず、画面・MCP の応答を塞がない(OCP は GIL を離さない呼び出しがある。
  docs/PERFORMANCE.md「GIL」)。子は `worker_process` の部品で立て、サーバが落ちれば標準入力が閉じて終わる。優先度は下げる(子の子の
  `kernel_worker` も継ぐ)。
- 子は文書を **開いて、画面が最初に受け取るものを測り、スナップショットへ預けるだけ**(`Session.prepare_warm`。文書の JSON は書かない)。
  再生も測定も速かった文書には「速い」の印(`document_snapshot.light_marker`)を預け、次の起動でまた調べないようにする。
- 対象は、鍵の合うスナップショットが無い・測った控えが揃っていない(`partial`)文書。いま開いている文書は飛ばす(離れるときに預ける)。
  先読み中の文書を人が開いたら、その子の結果を待つ。ただし控えから開ける(`partial`)文書は、子を止めて人の側で開く
  (`Prebuilder.wait_for`)。まだ順番の来ていない文書を人が開いたら、人の再生に任せて列から外す。
- 起動直後はサーバ自身の準備(import・子の先立て)と競合するので `START_DELAY_SECONDS` 待ってから始める。
  子は `WORKERS` 本まで並べ(文書ごとに別の子)、列の先頭から1文書ずつ取る。
"""
from __future__ import annotations

import collections
import os
import sys
import threading
from pathlib import Path
from typing import Any, Callable, Deque, Dict, List, Optional, Set

from . import document_snapshot, worker_process
from .document_store import DocumentStore

#: 先読みの対象にする文書の数の上限(最後に使った順)。
LIMIT = 200
#: サーバが起動してから先読みを始めるまで[秒]。
START_DELAY_SECONDS = 2.0
#: 並べて走らせる子の本数の上限。論理 CPU の半分も超えない(子ごとに import で CPU を使い、形の計算も子の中で進む)。
WORKERS = 3
#: 1文書の再生に待つ上限[秒]。超えたら子を止めて次へ(その文書は人が開いたときに再生で開く)。
PER_DOCUMENT_SECONDS = 300.0
#: 人が先読み中の文書を開いたとき、子の終わりを待つ上限[秒]。
WAIT_SECONDS = 120.0

_CHILD_COMMAND = [sys.executable, "-c", "from duocad import snapshot_prebuild; snapshot_prebuild.child_main()"]


class _Lane:
    """子1本とそれを動かす筋(スレッド)の持ち物。"""

    worker: Optional[worker_process.WorkerProcess] = None


class _Build:
    """子が作っている最中の1文書。"""

    def __init__(self) -> None:
        self.done = threading.Event()  # 筋がこの文書から手を離した(止めた場合は、子が止まった後)
        self.cancel = threading.Event()  # 子ごと止める


class Prebuilder:
    """サーバが持つ先読みの係。`start()` で裏のスレッドが子を立てて文書を再生させ、`stop()` で子ごと止める。"""

    def __init__(
        self,
        store: DocumentStore,
        *,
        current_name: Callable[[], Optional[str]] = lambda: None,
        limit: int = LIMIT,
        start_delay: float = START_DELAY_SECONDS,
        workers: int = WORKERS,
        per_document_seconds: float = PER_DOCUMENT_SECONDS,
    ) -> None:
        self._store = store
        self._current_name = current_name
        self._limit = limit
        self._start_delay = start_delay
        self._max_lanes = workers
        self._per_document_seconds = per_document_seconds
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._lock = threading.Lock()
        self._closing = threading.Lock()  # `_close`
        self._queue: Deque[str] = collections.deque()
        self._building: Dict[str, _Build] = {}
        self._claimed: Set[str] = set()
        self._workers: List[worker_process.WorkerProcess] = []
        #: 子に作らせた文書の数・失敗した数(テストと診断が見る)。
        self.built = 0
        self.failed = 0

    def start(self) -> None:
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self._run, name="snapshot-prebuild", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        """先読みをやめ、走っている子を止める。"""
        self._stop.set()
        with self._lock:
            workers = list(self._workers)
            builds = list(self._building.values())
        for build in builds:
            build.cancel.set()
        for worker in workers:
            self._close(worker)
        # 待っている人(`wait_for`)はここで起こさない。起こすのは、子を閉じ終えた筋だけ

    def wait_for(self, name: str, timeout: float = WAIT_SECONDS) -> None:
        """人が `name` を開く直前に呼ぶ。戻ったら、人の側で開いてよい。
        まだ順番が来ていなければ列から外す。人が開いた文書は、列を作っている最中でも、以後の先読みの対象から外す
        (人の側で開き、離れるときに預ける。子が同じ文書を重ねて再生しない)。

        子が作っている最中は、終わるまで待つ(重ねて再生しない)。ただし控えから開ける(`partial`: 測った控えが欠けているだけ)
        なら、子を止めて、止まってから戻る(待つと子の起動のぶん遅い。docs/PERFORMANCE.md「起動後の先読み」)。止まるのを
        待たないと、子が人の書いた控えを開く前の中身で書き換え、使った時刻も戻しうる。
        """
        with self._lock:
            self._claimed.add(name)
            if name in self._queue:
                self._queue.remove(name)
                return
            build = self._building.get(name)
        if build is None:
            return
        if self._status(self._store.models_dir / name) == "partial":
            build.cancel.set()
        build.done.wait(timeout)

    def run_once(self) -> None:
        """待たずに今すぐ1巡する(テスト)。"""
        self._run_all()

    # ---------------------------------------------------------------- 中身
    def _run(self) -> None:
        if self._stop.wait(self._start_delay):
            return
        self._run_all()

    def _status(self, path: Path) -> str:
        """文書のいまのスナップショットの状態(`DocumentStore.snapshot_status`)。文書が読めなければ "unreadable"。"""
        try:
            digest = document_snapshot.file_digest(path.read_bytes())
        except OSError:
            return "unreadable"
        return self._store.snapshot_status(path, digest)

    def _candidates(self) -> List[str]:
        """鍵の合うスナップショットも印も無い、または測った控えが揃っていない文書(最後に使った順に `limit` 件の中から)。"""
        try:
            paths = sorted(self._store.models_dir.glob("*.json"), key=self._store.last_used, reverse=True)
        except OSError:
            return []
        wanted = []
        for path in paths[: self._limit]:
            if self._stop.is_set():
                break
            if self._status(path) in ("missing", "partial"):
                wanted.append(path.name)
        return wanted

    def _run_all(self) -> None:
        wanted = self._candidates()
        with self._lock:
            self._queue = collections.deque(wanted)
        lanes = max(1, min(self._max_lanes, (os.cpu_count() or 1) // 2, len(wanted)))
        threads = [
            threading.Thread(target=self._lane, name=f"snapshot-prebuild-{number}", daemon=True) for number in range(1, lanes)
        ]
        for thread in threads:
            thread.start()
        self._lane()  # 呼んだ筋も1本として働く
        for thread in threads:
            thread.join()

    def _take(self) -> Optional[str]:
        with self._lock:
            while self._queue and not self._stop.is_set():
                name = self._queue.popleft()
                if name in self._claimed:
                    continue  # 列を作っている間に、人が開いた
                self._building[name] = _Build()
                return name
            return None

    def _lane(self) -> None:
        lane = _Lane()
        try:
            while True:
                name = self._take()
                if name is None:
                    return
                try:
                    if name == self._current_name():
                        continue  # 開いている文書は自動保存が預ける
                    if self._status(self._store.models_dir / name) not in ("missing", "partial"):
                        continue  # 列に並んでいる間に、人の操作で預けられた
                    if not self._build(lane, name, self._building[name].cancel):
                        return
                finally:
                    with self._lock:
                        build = self._building.pop(name, None)
                    if build is not None:
                        build.done.set()
        finally:
            self._discard(lane)

    def _build(self, lane: _Lane, name: str, cancel: threading.Event) -> bool:
        """1文書を子に作らせる。続けてよければ True(開けない文書は数えて続ける。子が落ちた・出来なかったら、続けない場合がある)。
        `cancel` が立つと子を止める。人が引き取っただけなら続ける。"""
        try:
            with self._lock:  # `stop` が閉じる子の一覧と同じ錠で、止まった後に新しい子を作らない
                if self._stop.is_set():
                    return False
                if cancel.is_set():
                    return True  # 子へ投げる前に、人が引き取った
                if lane.worker is None:
                    lane.worker = worker_process.WorkerProcess(_CHILD_COMMAND)
                    self._workers.append(lane.worker)
            # `request` は閉じられた子を黙って作り直す。止められたら要求を取り消す(`cancel`。`stop` も立てる)
            lane.worker.request(
                {"op": "prebuild", "models_dir": str(self._store.models_dir), "name": name},
                self._per_document_seconds,
                cancel=cancel,
            )
            with self._lock:
                self.built += 1
            return True
        except worker_process.WorkerCancelled:
            self._discard(lane)
            return not self._stop.is_set()
        except worker_process.WorkerRemoteError:
            with self._lock:
                self.failed += 1  # 開けない文書(壊れている等)。子は生きているので続ける
            return True
        except worker_process.WorkerError:
            with self._lock:
                self.failed += 1
                failed = self.failed
            self._discard(lane)
            return not self._stop.is_set() and failed < 3

    def _discard(self, lane: _Lane) -> None:
        worker, lane.worker = lane.worker, None
        if worker is None:
            return
        with self._lock:
            if worker in self._workers:
                self._workers.remove(worker)
        self._close(worker)

    def _close(self, worker: worker_process.WorkerProcess) -> None:
        """子を閉じて、止まってから戻る。`stop` と筋が同じ子を同時に閉じると、`WorkerProcess.close` の後から来たほうは
        止まるのを待たずに戻るので、1つずつにする。"""
        with self._closing:
            worker.close()


# ------------------------------------------------------------------------------------------------
# 子
# ------------------------------------------------------------------------------------------------
_SESSION: Any = None


def _lower_priority() -> None:
    """子の優先度を下げる(人の操作が先。子の子の計算プロセスも継ぐ)。"""
    try:
        if sys.platform == "win32":
            import ctypes

            BELOW_NORMAL_PRIORITY_CLASS = 0x00004000
            kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
            kernel32.SetPriorityClass(kernel32.GetCurrentProcess(), BELOW_NORMAL_PRIORITY_CLASS)
        else:
            os.nice(10)
    except Exception:  # noqa: BLE001 - 下げられなくても先読みはできる
        pass


def _handle(message: Dict[str, Any]) -> Dict[str, Any]:
    global _SESSION
    if message.get("op") != "prebuild":
        raise ValueError(f"未知の要求: {message.get('op')!r}")
    from . import kernel
    from .session import Session

    models_dir = Path(message["models_dir"])
    name = str(message["name"])
    if _SESSION is None or _SESSION.models_dir != models_dir:
        _SESSION = Session(kernel.DEFAULT_DEVIATION, models_dir=models_dir, opened=False)
    session = _SESSION
    path = session.store.resolve_document_name(name)
    used = session.store.last_used(path)
    session.open_document(name)  # 再生に時間がかかれば、ここでスナップショットを預ける。文書の JSON は書かない
    status = session.prepare_warm()  # 画面が最初に受け取るものを測り、測った控えを預ける(速かった文書には印)
    session.close_document()  # 作った文書を手放す(次の文書の前に形を持ち続けない)
    session.store.set_last_used(path, used)  # 作り直しは人が使ったことではない(人が待っている間は、待ち終えた後に開いて触る)
    return {"name": name, "status": status}


def child_main() -> None:
    _lower_priority()
    worker_process.run_child(_handle)

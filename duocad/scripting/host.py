"""`run_script` の親側: 子プロセス(`engine.py`)を起こし、ツール呼び出しを往復させ、期限とメモリの上限で止める。

子は1回の実行ごとに起こして捨てる(起動は 1 回 75〜110 ms。実測)。同じプロセスの中の許可リストだけでは、1回の重い演算
(`7**(10**7)` など)を止められない(4.16 秒が期限 2 秒を超えた)ので、**期限は子プロセスごと止めて守る**。
"""
from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

from .engine import MAX_TICKS

#: 実行の期限[秒]。**実行だけに掛け、巻き戻しは含めない**(巻き戻しを切ると中途半端な文書が残る)。
EXECUTION_SECONDS = 60.0
#: 子プロセスのメモリの上限[MB]。実測: 何もしない子が約 9 MB、5 万要素の辞書で 19 MB。
MEMORY_MB = 128
#: 子が期限を自分で見つけて行番号つきで返すのを待つ余裕[秒]。1回の重い演算の中にいる子は返せないので、その後は kill する。
_GRACE_SECONDS = 2.0

_ENGINE = Path(__file__).with_name("engine.py")
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class CallFailed(Exception):
    """呼ばれたツールが失敗した。文言はそのまま子へ返り、スクリプトの中で `ToolFailed` になる。"""


@dataclass
class Outcome:
    """スクリプト1回の結果。`kind`: done / error / timeout / memory / guard / died。"""

    kind: str
    value: Any = None
    output: str = ""
    message: str = ""
    line: Optional[int] = None
    #: 呼んだツールの名前 -> 回数(失敗した呼び出しも数える)。
    calls: dict = field(default_factory=dict)
    #: `kind == "guard"` のとき、検査が止めた理由。
    guard: str = ""


def _interpreter() -> str:
    """子を起こす Python。venv では起動用の中継(`python.exe` が本体を子として起こす)を避け、本体を直に起こす
    (中継が居ると、ジョブへ入れる前に本体が生まれて上限が掛からないことがある。`multiprocessing` も同じ)。標準ライブラリしか使わないので venv は要らない。"""
    return getattr(sys, "_base_executable", None) or sys.executable


class _WindowsJob:
    """Windows のジョブオブジェクト。入れたプロセス(とその子)のメモリを上限で止め、閉じるとまとめて終わらせる。"""

    def __init__(self, megabytes: int) -> None:
        import ctypes
        from ctypes import wintypes

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.CreateJobObjectW.restype = wintypes.HANDLE
        kernel.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
        kernel.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        kernel.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]

        class Basic(ctypes.Structure):
            _fields_ = [
                ("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD), ("SchedulingClass", wintypes.DWORD),
            ]

        class Counters(ctypes.Structure):
            _fields_ = [(name, ctypes.c_uint64) for name in "abcdef"]

        class Extended(ctypes.Structure):
            _fields_ = [
                ("Basic", Basic), ("Io", Counters), ("ProcessMemoryLimit", ctypes.c_size_t),
                ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t),
                ("PeakJobMemoryUsed", ctypes.c_size_t),
            ]

        self._kernel = kernel
        self._handle = kernel.CreateJobObjectW(None, None)
        if not self._handle:
            raise OSError(ctypes.get_last_error(), "ジョブオブジェクトを作れない")
        info = Extended()
        info.Basic.LimitFlags = 0x100 | 0x2000  # JOB_OBJECT_LIMIT_PROCESS_MEMORY | KILL_ON_JOB_CLOSE
        info.ProcessMemoryLimit = megabytes * 1024 * 1024
        if not kernel.SetInformationJobObject(self._handle, 9, ctypes.byref(info), ctypes.sizeof(info)):
            error = ctypes.get_last_error()
            self.close()
            raise OSError(error, "ジョブオブジェクトに上限を置けない")
        self._wintypes = wintypes

    def assign(self, process: subprocess.Popen) -> None:
        # `_handle` は Popen の非公開の属性だが、Windows でプロセスのハンドルを取る定番の口(`multiprocessing` も使う)。
        if not self._kernel.AssignProcessToJobObject(self._handle, self._wintypes.HANDLE(int(process._handle))):  # type: ignore[attr-defined]
            import ctypes

            raise OSError(ctypes.get_last_error(), "子をジョブオブジェクトへ入れられない")

    def close(self) -> None:
        if self._handle:
            self._kernel.CloseHandle(self._handle)
            self._handle = None


def _spawn(megabytes: int) -> tuple[subprocess.Popen, Optional[_WindowsJob]]:
    """子を起こす。**上限を掛けられなければ起こさない**(掛からないまま走らせない)。"""
    command = [_interpreter(), "-I", "-S", str(_ENGINE)]
    options: dict[str, Any] = dict(stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding="ascii")
    if os.name == "nt":
        job = _WindowsJob(megabytes)
        try:
            process = subprocess.Popen(command, creationflags=_NO_WINDOW, **options)
        except BaseException:
            job.close()
            raise
        try:
            job.assign(process)
        except BaseException:
            process.kill()
            process.wait()
            job.close()
            raise
        return process, job

    import resource

    limit = megabytes * 1024 * 1024

    def set_limit() -> None:
        resource.setrlimit(resource.RLIMIT_AS, (limit, limit))

    return subprocess.Popen(command, preexec_fn=set_limit, start_new_session=True, **options), None


def _pump(process: subprocess.Popen, lines: "queue.Queue[Optional[str]]") -> None:
    try:
        for line in process.stdout:  # type: ignore[union-attr]
            lines.put(line)
    except (OSError, ValueError):
        pass
    lines.put(None)


def _writer(process: subprocess.Popen, outgoing: "queue.Queue[Optional[str]]") -> None:
    """書き込みは別スレッドで行う(読まない子へ大きな返事を書いて、期限を守る側が塞がらないように)。"""
    try:
        while True:
            text = outgoing.get()
            if text is None:
                return
            process.stdin.write(text)  # type: ignore[union-attr]
            process.stdin.flush()  # type: ignore[union-attr]
    except (OSError, ValueError):
        return


def run(
    code: str,
    tools: dict[str, list[str]],
    call: Callable[[str, dict], Any],
    *,
    check: Optional[Callable[[str, dict], Optional[str]]] = None,
    seconds: float = EXECUTION_SECONDS,
    megabytes: int = MEMORY_MB,
    ticks: int = MAX_TICKS,
) -> Outcome:
    """スクリプトを子で走らせる。`tools` は呼べるツール(名前 -> 引数名の順)、`call` はその実行(失敗は例外。文言を子へ返したいときは `CallFailed`)。

    `check(名前, 引数)` はツールを呼ぶ**前**に呼ばれ、文字列を返すとスクリプト全体をそこで止める(`kind="guard"`)。
    **期限は呼び出しの途中では切れない**: `call` が返らない間は親が塞がっている(文書の変更は1つずつしか走らせられない)。返ったあとに期限を見る。
    """
    started = time.monotonic()
    process, job = _spawn(megabytes)
    lines: "queue.Queue[Optional[str]]" = queue.Queue()
    outgoing: "queue.Queue[Optional[str]]" = queue.Queue()
    threading.Thread(target=_pump, args=(process, lines), daemon=True).start()
    threading.Thread(target=_writer, args=(process, outgoing), daemon=True).start()
    outcome = Outcome("died", message="子プロセスが突然終了した(メモリの上限 %d MB を超えた可能性がある)" % megabytes)
    try:
        outgoing.put(json.dumps({"code": code, "tools": tools, "seconds": seconds, "ticks": ticks}) + "\n")
        deadline = started + seconds
        while True:
            try:
                line = lines.get(timeout=max(deadline + _GRACE_SECONDS - time.monotonic(), 0.0))
            except queue.Empty:
                outcome.kind, outcome.message = "timeout", f"実行が {seconds:g} 秒を超えたので止めた"
                return outcome
            if line is None:
                return outcome
            message = json.loads(line)
            if "call" not in message:
                _finish(outcome, message)
                return outcome
            name, kwargs = message["call"], message["kwargs"]
            if time.monotonic() > deadline:
                outcome.kind, outcome.message = "timeout", f"実行が {seconds:g} 秒を超えたので止めた"
                return outcome
            stop = check(name, kwargs) if check is not None and name in tools else None
            if stop:
                outcome.kind, outcome.guard = "guard", stop
                return outcome
            outcome.calls[name] = outcome.calls.get(name, 0) + 1
            outgoing.put(_reply(call, tools, name, kwargs))
    finally:
        outgoing.put(None)
        process.kill()
        process.wait()
        if job is not None:
            job.close()


def _reply(call: Callable[[str, dict], Any], tools: dict, name: str, kwargs: dict) -> str:
    """ツール1回の返事(1行の JSON)。失敗はスクリプトへ返す(受けるかどうかはスクリプトが決める)。"""
    try:
        reply: dict = {"ok": call(name, kwargs)}
        return json.dumps(reply, default=repr) + "\n"
    except CallFailed as error:
        return json.dumps({"error": str(error)}) + "\n"
    except Exception as error:  # noqa: BLE001
        return json.dumps({"error": f"{type(error).__name__}: {error}"}) + "\n"


def _finish(outcome: Outcome, message: dict) -> None:
    if "done" in message:
        done = message["done"]
        outcome.kind, outcome.value, outcome.output, outcome.message = "done", done.get("value"), done.get("output", ""), ""
        return
    outcome.kind = message.get("kind") if message.get("kind") in ("timeout", "memory") else "error"
    outcome.message = message.get("fail", "")
    outcome.line = message.get("line")
    outcome.output = message.get("output", "")

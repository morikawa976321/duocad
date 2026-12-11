"""`run_script` の隔離(`duocad/scripting/host.py`): 子プロセスで走り、期限・メモリ・繰り返しの上限で止まる。"""
from __future__ import annotations

import time

import pytest

from duocad.scripting import host
from duocad.scripting.host import CallFailed

TOOLS = {"echo": ["x"], "boom": []}


def echo_tools(name: str, kwargs: dict):
    if name == "boom":
        raise CallFailed("invalid_argument: boom")
    return {"echoed": kwargs}


def run(code: str, **options) -> host.Outcome:
    return host.run(code, TOOLS, echo_tools, **options)


def test_a_script_runs_in_a_child_and_its_tool_calls_come_back_to_the_parent():
    outcome = run("total = 0\nfor i in range(50):\n    total += echo(x=i)['echoed']['x']\nprint('sum', total)\ntotal")
    assert outcome.kind == "done" and outcome.value == 1225
    assert outcome.output == "sum 1225\n" and outcome.calls == {"echo": 50}


def test_a_tool_called_with_positional_arguments_gets_them_in_the_declared_order():
    assert run("echo(7)").value == {"echoed": {"x": 7}}


def test_a_failing_tool_can_be_caught_by_the_script_or_stops_it_with_the_line():
    assert run("try:\n    boom()\nexcept Exception as e:\n    print(e)\n1").output == "invalid_argument: boom\n"
    stopped = run("x = 1\nboom()")
    assert stopped.kind == "error" and stopped.line == 2 and stopped.message == "invalid_argument: boom"


def test_the_child_cannot_import_duocad_or_anything_else():
    outcome = run("import os")
    assert outcome.kind == "error" and outcome.line == 1


def test_an_infinite_loop_is_stopped_by_the_tick_limit_in_a_fraction_of_a_second():
    started = time.monotonic()
    outcome = run("while True:\n    pass")
    assert outcome.kind == "error" and "繰り返しが多すぎる" in outcome.message
    assert time.monotonic() - started < 5


def test_one_huge_operation_is_killed_at_the_deadline(monkeypatch):
    """落ちたら、1回の重い演算(許可リストの中からは止められない)で親が60秒止まる。"""
    monkeypatch.setattr(host, "_GRACE_SECONDS", 0.5)
    started = time.monotonic()
    outcome = run("x = 7 ** (10 ** 9)", seconds=0.5)
    assert outcome.kind == "timeout"
    assert time.monotonic() - started < 10


def test_the_deadline_is_noticed_between_tool_calls():
    outcome = run("while True:\n    echo(x=1)", seconds=0.3)
    assert outcome.kind == "timeout"


@pytest.mark.parametrize("code", ["x = [0] * 10**9", "x = 'a' * 10**10", "x = [0] * 10**9\ny = len(x)"])
def test_a_memory_bomb_is_stopped_by_the_memory_limit(code):
    outcome = run(code)
    assert outcome.kind in ("memory", "died") and outcome.line in (1, None)


def test_a_check_before_a_tool_call_stops_the_whole_script():
    seen = []

    def check(name, kwargs):
        seen.append(name)
        return "止めた" if kwargs.get("x") == 3 else None

    outcome = run("for i in range(10):\n    echo(x=i)", check=check)
    assert outcome.kind == "guard" and outcome.guard == "止めた"
    assert outcome.calls == {"echo": 3}  # 止めた呼び出しは数えない(走っていない)


def test_the_child_process_is_gone_after_the_run(monkeypatch):
    """落ちたら、子が残って実行のたびに増える。"""
    started = []

    class Recording(host.subprocess.Popen):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            started.append(self)

    monkeypatch.setattr(host.subprocess, "Popen", Recording)
    run("echo(x=1)")
    run("while True:\n    pass")
    assert len(started) == 2 and all(process.poll() is not None for process in started)

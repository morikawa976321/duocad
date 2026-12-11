"""`run_script` の実行器(`duocad/scripting/engine.py`)の文法の許可リストと上限。子プロセスは起こさず、実行器を直に走らせる。"""
from __future__ import annotations

import pytest

from duocad.scripting.engine import MAX_OUTPUT_CHARS, Engine, ScriptError


def run(code: str, **options):
    engine = Engine(**options)
    value = engine.run(code)
    return value, engine


def refused(code: str) -> ScriptError:
    with pytest.raises(ScriptError) as error:
        run(code)
    return error.value


@pytest.mark.parametrize(
    "code",
    [
        "import os",
        "import math as m",
        "from os import path",
        "from . import x",
        "__import__('os')",
        "(1).__class__",
        "[].append.__self__",
        "x = (1).real",
        "open('/etc/passwd')",
        "exec('1')",
        "eval('1')",
        "getattr(1, 'real')",
        "'{0.__class__}'.format(1)",
        "_x = 1",
        "def f():\n    global x\n    x = 1",
        "class A:\n    pass",
        "with open('a') as f:\n    pass",
        "lambda: (yield)",
        "async def f():\n    pass",
        "math.system('x')",
        "a = []\na.x = 1",
        "@property\ndef f():\n    pass",
        "del x",
    ],
)
def test_syntax_outside_the_allowlist_is_refused_before_anything_runs(code):
    """落ちたら、スクリプトが import・属性の持ち出し・exec などで子プロセスの外へ手を伸ばせる。"""
    error = refused(code)
    assert isinstance(error, ScriptError) and error.line is not None


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        ("1 + 2 * 3", 7),
        ("import math\nmath.sqrt(16)", 4.0),
        ("sqrt(16)", 4.0),
        ("math.cosd(60)", pytest.approx(0.5)),
        ("[sind(30), cosd(60), atan2d(1, 1)]", [pytest.approx(0.5), pytest.approx(0.5), pytest.approx(45)]),
        ("[i * i for i in range(4)]", [0, 1, 4, 9]),
        ("{k: v for k, v in [(1, 2)]}", {1: 2}),
        ("x = 3\nf'{x:.1f}'", "3.0"),
        ("def f(n):\n    return n * 2\nf(4)", 8),
        ("try:\n    1 / 0\nexcept ZeroDivisionError:\n    r = 'z'\nr", "z"),
        ("total = 0\nfor i in range(10):\n    if i % 2:\n        continue\n    total += i\ntotal", 20),
        ("n = 0\nwhile n < 5:\n    n += 1\nn", 5),
        ("items = []\nitems.append(1)\nitems.extend([2, 3])\nsorted(items, reverse=True)", [3, 2, 1]),
        ("(y := 5) + 1", 6),
        ("max([1, 5, 2], key=lambda v: -v)", 1),
        ("pi", pytest.approx(3.14159, abs=1e-4)),
    ],
)
def test_ordinary_scripts_run(code, expected):
    assert run(code)[0] == expected


def test_print_is_captured_and_the_last_expression_is_the_value():
    value, engine = run("print('a', 1)\nprint('b', end='')\n42")
    assert value == 42 and engine.output == "a 1\nb"


def test_a_script_without_a_final_expression_has_no_value():
    assert run("x = 1")[0] is None


def test_output_beyond_the_cap_is_cut_and_says_how_much():
    _, engine = run(f"print('x' * {MAX_OUTPUT_CHARS + 500})")
    assert engine.output.startswith("x" * MAX_OUTPUT_CHARS)
    assert "省略" in engine.output and "501" in engine.output


def test_a_loop_beyond_the_tick_limit_stops_and_a_script_cannot_swallow_the_stop():
    """落ちたら、`except Exception` で受ける無限ループが上限を越えて走り続ける。"""
    error = refused("while True:\n    try:\n        pass\n    except Exception:\n        pass")
    assert "繰り返しが多すぎる" in str(error) and error.line is not None


def test_a_bare_except_does_not_swallow_the_stop_either():
    """落ちたら、裸の `except:` が目盛りの上限の停止を受けて、上限を越えたスクリプトが成功として終わる。"""
    error = refused("try:\n    while True:\n        pass\nexcept:\n    pass\nprint('survived')")
    assert "繰り返しが多すぎる" in str(error)


def test_a_comprehension_counts_toward_the_tick_limit():
    assert "繰り返しが多すぎる" in str(refused("[0 for a in range(100000) for b in range(100000)]"))


def test_range_is_capped():
    assert "range" in str(refused("for i in range(100001):\n    pass"))
    assert "range" in str(refused("range(10**30)"))


def test_the_deadline_is_noticed_inside_a_loop():
    error = refused_with("while True:\n    pass", max_seconds=0.05, max_ticks=10**12)
    assert error.kind == "timeout"


def refused_with(code: str, **options) -> ScriptError:
    with pytest.raises(ScriptError) as error:
        run(code, **options)
    return error.value


def test_a_runtime_error_names_the_script_line():
    error = refused("a = 1\nb = a / 0")
    assert error.line == 2 and "ZeroDivisionError" in str(error)


def test_a_syntax_error_names_the_line():
    assert refused("x = 1\ny = (").line is not None


def test_a_tool_is_called_by_name_with_keyword_arguments():
    seen = []
    engine = Engine(tools={"add": lambda **kwargs: seen.append(kwargs) or {"ok": 1}})
    assert engine.run("add(x=1)") == {"ok": 1} and seen == [{"x": 1}]


def test_runaway_recursion_is_a_script_error():
    assert "再帰" in str(refused("def f(n):\n    return f(n + 1)\nf(0)"))

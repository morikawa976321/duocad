"""tools/related_tests.py の選び方と、tests/deps_recorder.py の記録の形。

落ちたら、変えたコードを実行するテストを選び漏らす(緑のまま develop へ入る)か、選び過ぎて全件と変わらなくなる。
"""
from __future__ import annotations

import json
import sys

from deps_recorder import Recorder, _imported_modules, _module_files, merge
from duocad.paths import REPO_ROOT

sys.path.insert(0, str(REPO_ROOT / "tools"))
import related_tests as rt  # noqa: E402

A = "TOL = 1\n\n\ndef uses():\n    return TOL\n\n\ndef other():\n    return 0\n"
B = "from duocad.a import TOL\n\n\ndef b_uses():\n    return TOL\n"
#: 自前の TOL を持ち、a の TOL は読まない
C = "from duocad import a\n\nTOL = 2\n\n\ndef c_uses():\n    return TOL + a.other()\n"
WORKER = "from duocad import a\n"
TEXTS = {"duocad/a.py": A, "duocad/b.py": B, "duocad/c.py": C, "duocad/worker.py": WORKER, "tests/test_x.py": ""}
RUNS = {
    "tests/test_x.py::test_a": ["duocad/a.py::uses"],
    "tests/test_x.py::test_b": ["duocad/b.py::b_uses"],
    "tests/test_x.py::test_c": ["duocad/c.py::c_uses"],
}


def _select(changes: dict[str, str], texts=TEXTS, runs=RUNS, children=None, failed=()):
    """changes: 変えたファイル -> 今の中身(texts が base の中身)。"""
    now = {**texts, **changes}
    deps = rt.Deps({nodeid: {"units": set(units), "children": set((children or {}).get(nodeid, ())), "seconds": 1.0,
                             "failed": nodeid in failed} for nodeid, units in runs.items()})
    versions = {path: (texts.get(path), now.get(path)) for path in changes if path.endswith(".py")}
    return rt.select(rt.build_graph(now), deps, set(changes), versions, now)


def test_comments_and_docstrings_are_not_changes_and_an_import_list_changes_by_the_name():
    change = rt.change_of("import os\nfrom a import x\n\n\ndef f():\n    return 1\n",
                          '"""doc"""\nimport os\nfrom a import x, y\n\n\ndef f():\n    """doc"""\n    # note\n    return 1\n')
    assert (change.units, change.names, change.side) == (set(), {"y"}, False)


def test_a_changed_function_selects_only_the_tests_that_ran_it():
    assert _select({"duocad/a.py": A.replace("return TOL", "return TOL * 2")}).nodes == {"tests/test_x.py::test_a"}


def test_a_changed_constant_selects_its_readers_but_not_a_same_named_constant_elsewhere():
    assert _select({"duocad/a.py": A.replace("TOL = 1", "TOL = 3")}).nodes == {
        "tests/test_x.py::test_a", "tests/test_x.py::test_b"}


def test_a_test_that_talked_to_a_child_is_selected_by_what_the_child_imports():
    selection = _select({"duocad/a.py": A.replace("return 0", "return 1")},
                        children={"tests/test_x.py::test_c": ["duocad/worker.py"]})
    assert selection.nodes == {"tests/test_x.py::test_c"}


def test_a_changed_test_file_runs_the_changed_and_added_tests_and_failures_until_they_pass():
    old = "def test_a():\n    assert 1\n\n\ndef test_b():\n    assert 1\n"
    new = old.replace("def test_a():\n    assert 1", "def test_a():\n    assert 2") + "\n\ndef test_new():\n    assert 1\n"
    runs = {"tests/test_y.py::test_a": ["tests/test_y.py::test_a"], "tests/test_y.py::test_b": ["tests/test_y.py::test_b"],
            "tests/test_x.py::test_a": ["duocad/a.py::uses"]}
    selection = _select({"tests/test_y.py": new}, texts={**TEXTS, "tests/test_y.py": old}, runs=runs,
                        failed={"tests/test_x.py::test_a"})
    assert selection.nodes == {"tests/test_y.py::test_a", "tests/test_x.py::test_a"}
    assert selection.collect == {"tests/test_y.py"}  # 記録に無い test_new は集めて回す(tests/deps_recorder.keep_selected)


def test_a_test_missing_from_the_record_is_collected_even_if_nothing_it_runs_changed():
    """別のセッションがコミットした、まだ一度も回っていないテストは、この差分に関係なく一度回す。"""
    texts = {**TEXTS, "tests/test_x.py": "def test_a():\n    pass\n\n\nclass TestNew:\n    def test_it(self):\n        pass\n"}
    assert _select({"duocad/b.py": B.replace("return TOL", "return -TOL")}, texts=texts).collect == {"tests/test_x.py"}
    assert _select({"duocad/b.py": B.replace("return TOL", "return -TOL")}).collect == set()


def test_a_changed_ts_file_runs_only_the_evaluators_that_import_it():
    texts = {"web/src/keys.ts": "export const k = 1\n", "web/src/other.ts": "export const o = 1\n",
             "tests/eval_keys.mjs": "import { k } from '../web/src/keys.ts'\n",
             "tests/eval_other.mjs": "import { o } from '../web/src/other.ts'\n",
             rt.EVALUATOR_RUNNER: 'EVALUATORS = ["eval_keys.mjs", "eval_other.mjs"]\n'}
    selection = _select({"web/src/keys.ts": "export const k = 2\n"}, texts=texts, runs={})
    assert selection.nodes == {f"{rt.EVALUATOR_RUNNER}::{rt.EVALUATOR_TEST}[eval_keys.mjs]"}
    assert _select({"pyproject.toml": ""}).run_all


def test_recorded_units_have_the_names_the_selector_compares(tmp_path):
    source = ("class Outer:\n    class Inner:\n        def method(self):\n            return [x for x in range(2)]\n\n\n"
              "def top():\n    def inner():\n        return (lambda: 1)()\n    return inner()\n")
    path = tmp_path / "sample.py"
    path.write_text(source, encoding="utf-8")
    namespace: dict = {}
    exec(compile(source, str(path), "exec"), namespace)
    recorder = Recorder(tool_id=3)  # 4 はこの実行そのものの記録が使っている
    recorder._root, recorder._skip = str(tmp_path).replace("\\", "/").lower() + "/", ()
    recorder.start()
    try:
        sys.monitoring.restart_events()
        namespace["Outer"].Inner().method()
        namespace["top"]()
    finally:
        recorder.stop()
    assert recorder.current == {"sample.py::Outer.Inner.method", "sample.py::top"}
    assert set(rt.outline_of(source).units) == {"Outer.Inner.method", "top"}


def test_tests_sharing_a_module_fixture_are_selected_together(tmp_path):
    """lru_cache を返す scope="module" のフィクスチャでは、重い計算を最初に呼んだテストにしか記録が付かない。"""
    record = {"units": ["duocad/a.py::uses", "duocad/b.py::b_uses"], "tests": {
        "tests/test_m.py::first": {"units": [0], "children": [], "shared": ["tests/test_m.py::cached"], "seconds": 1},
        "tests/test_m.py::cache_hit": {"units": [], "children": [], "shared": ["tests/test_m.py::cached"], "seconds": 1},
        "tests/test_m.py::alone": {"units": [1], "children": [], "shared": [], "seconds": 1}}}
    (tmp_path / "deps.json").write_text(json.dumps(record), encoding="utf-8")
    deps = rt.Deps.load(tmp_path / "deps.json")
    assert deps.tests["tests/test_m.py::cache_hit"]["units"] == {"duocad/a.py::uses"}
    assert deps.tests["tests/test_m.py::alone"]["units"] == {"duocad/b.py::b_uses"}


def test_a_child_started_with_code_is_known_by_what_the_code_imports():
    code = "import os\nmarker = 1\nfrom duocad import kernel_worker\nkernel_worker.child_main()\n"
    assert _module_files(_imported_modules(code)) == {"duocad/kernel_worker.py"}


def test_the_record_drops_removed_tests_and_widens_a_failed_one():
    entry = lambda *units, failed=False: {"units": list(units), "children": [], "seconds": 0.1, "failed": failed}
    previous = {"tests/test_a.py::gone": entry("x"), "tests/test_a.py::kept": entry("x"),
                "tests/test_b.py::other": entry("x"), "tests/test_a.py::failing": entry("early", "late")}
    merged = merge(previous, {"tests/test_a.py::failing": entry("early", failed=True)},
                   collected={"tests/test_a.py::kept", "tests/test_a.py::failing"})
    assert set(merged) == {"tests/test_a.py::kept", "tests/test_a.py::failing", "tests/test_b.py::other"}
    assert merged["tests/test_a.py::failing"]["units"] == ["early", "late"]

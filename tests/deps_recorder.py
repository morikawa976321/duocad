"""各テストが実行した、リポジトリの中の関数を記録する pytest のプラグイン(tests/conftest.py が毎回入れる)。

tools/related_tests.py が、変えた関数を実行したテストだけを選ぶのに使う。記録は .pytest_cache/duocad/test-deps.json で、
回したテストの分だけを書き換える(回さなかったテストの記録は残る)。

- sys.monitoring の PY_START を、関数ごとに1テストにつき1回だけ受ける(受けたら DISABLE し、テストの頭で restart_events)。
  全件 3,500件で 2分12秒 → 2分13秒(2026-12-06 実測)。
- 子プロセスの中で実行したコードは写らない。代わりに、Python の子を立てた・子と話したテストは、子の入口のモジュールを控える
  (選ぶ側は、入口から import で辿れるファイルを変えたらそのテストを選ぶ)。
- 落ちたテストは途中までしか実行していないので、前の記録に足し、通るまで選ぶ印を付ける。
- テストの間で共有するフィクスチャ(scope が function より広い)は、準備や中の `lru_cache` の計算をどのテストが受け持つかが
  並べ方で変わる。使うテストを控え、選ぶ側は同じフィクスチャを使うテストの実行をまとめて1組にする。
"""
from __future__ import annotations

import ast
import json
import os
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
DEPS_FILE = ROOT / ".pytest_cache" / "duocad" / "test-deps.json"
_TOOL_ID = 4  # 0〜2・5 は sys.monitoring が予約(デバッガ・カバレッジ・プロファイラ・最適化)
_WORKER_KEY = "duocad_test_deps"
#: 子とやり取りする口(`WorkerProcess._exchange`)のクラスが居るモジュール -> 子の入口のモジュール
_CHILD_OF_WORKER = {
    "duocad.kernel_worker": "duocad/kernel_worker.py",
    "duocad.interference_worker": "duocad/interference_worker.py",
    "duocad.worker_process": "duocad/worker_process.py",
}


def unit_of(qualname: str) -> str:
    """コードオブジェクトの co_qualname を、選ぶ側が AST から作る単位(モジュール直下か、クラスの中の def)にそろえる。"""
    return qualname.split(".<locals>", 1)[0]


class Recorder:
    def __init__(self, tool_id: int = _TOOL_ID) -> None:
        self._tool_id = tool_id
        root = str(ROOT).replace("\\", "/").lower().rstrip("/") + "/"
        self._root = root
        self._skip = (root + ".venv/",)
        self._keys: dict = {}
        self.current: set[str] = set()
        self.children: set[str] = set()
        self.tests: dict[str, dict] = {}
        self.failed: set[str] = set()
        self.collected: set[str] = set()

    def _key(self, code):
        name = code.co_filename.replace("\\", "/")
        lowered = name.lower()
        if not lowered.startswith(self._root) or lowered.startswith(self._skip):
            return None
        return f"{name[len(self._root):]}::{unit_of(code.co_qualname)}"

    def on_start(self, code, _offset):
        try:
            key = self._keys[code]
        except KeyError:
            key = self._keys[code] = self._key(code)
            if key is None and code.co_name == "_execute_child" and code.co_filename.endswith("subprocess.py"):
                key = self._keys[code] = "spawn"
        if key == "spawn":
            self._note_spawn(sys._getframe(1).f_locals.get("args"))
        elif key is not None:
            self.current.add(key)
            if key.endswith("::WorkerProcess._exchange"):
                worker = sys._getframe(1).f_locals.get("self")
                entry = _CHILD_OF_WORKER.get(type(worker).__module__)
                if entry:
                    self.children.add(entry)
        return sys.monitoring.DISABLE

    def _note_spawn(self, args) -> None:
        """Python の子を立てたら、`-m duocad.x` のモジュールか、`-c <コード>` の中で import するモジュールを入口として控える。"""
        if isinstance(args, (str, bytes)) or not args:
            return
        args = [str(arg) for arg in args]
        if "python" not in Path(args[0]).name.lower():
            return
        for flag, value in zip(args, args[1:]):
            if flag == "-m":
                self.children.update(_module_files([value]))
            elif flag == "-c":
                self.children.update(_module_files(_imported_modules(value)))

    def pytest_itemcollected(self, item):
        self.collected.add(item.nodeid)

    def pytest_runtest_logreport(self, report):
        if report.failed:
            self.failed.add(report.nodeid)

    @pytest.hookimpl(wrapper=True, tryfirst=True)
    def pytest_runtest_protocol(self, item, nextitem):
        sys.monitoring.restart_events()
        self.current, self.children = set(), set()
        started = time.perf_counter()
        try:
            return (yield)
        finally:
            self.tests[item.nodeid] = {
                "units": sorted(self.current),
                "children": sorted(self.children),
                "shared": _shared_fixtures(item),
                "seconds": round(time.perf_counter() - started, 3),
            }

    def result(self) -> dict:
        for nodeid in self.failed & self.tests.keys():
            self.tests[nodeid]["failed"] = True
        return {"tests": self.tests, "collected": sorted(self.collected)}

    def start(self) -> None:
        monitoring = sys.monitoring
        monitoring.use_tool_id(self._tool_id, "duocad-record-deps")
        monitoring.register_callback(self._tool_id, monitoring.events.PY_START, self.on_start)
        monitoring.set_events(self._tool_id, monitoring.events.PY_START)

    def stop(self) -> None:
        sys.monitoring.set_events(self._tool_id, 0)
        sys.monitoring.register_callback(self._tool_id, sys.monitoring.events.PY_START, None)
        sys.monitoring.free_tool_id(self._tool_id)


def _imported_modules(code: str) -> list[str]:
    """`-c` に渡したコードが import するモジュール名(`from a import b` は a.b と a の両方の候補)。"""
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return []
    names = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            names.extend([node.module, *(f"{node.module}.{alias.name}" for alias in node.names)])
    return names


def _module_files(names) -> set[str]:
    found = set()
    for name in names:
        for path in (name.replace(".", "/") + ".py", name.replace(".", "/") + "/__init__.py"):
            if (ROOT / path).is_file():
                found.add(path)
    # `from a import b` で b がサブモジュールなら、a/__init__.py ではなく b を入口とみなす
    return {path for path in found if not (path.endswith("/__init__.py") and any(
        other != path and other.startswith(path[: -len("__init__.py")]) for other in found))}


def _shared_fixtures(item) -> list[str]:
    """このテストが使う、テストの間で共有するリポジトリのフィクスチャ(pytest 自身・プラグインのものは除く)。"""
    info = getattr(item, "_fixtureinfo", None)
    shared = []
    for name in getattr(item, "fixturenames", ()):
        definitions = info.name2fixturedefs.get(name) if info else None
        if definitions and definitions[-1].scope != "function" and definitions[-1].baseid:
            shared.append(f"{definitions[-1].baseid}::{name}")
    return sorted(shared)


def _load(path: Path) -> dict[str, dict]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        units = raw["units"]
        return {nodeid: {**entry, "units": [units[i] for i in entry["units"]]} for nodeid, entry in raw["tests"].items()}
    except (OSError, ValueError, KeyError, IndexError, TypeError):
        return {}


def merge(previous: dict[str, dict], tests: dict[str, dict], collected: set[str], exists=lambda path: True) -> dict[str, dict]:
    """前の記録に今回の分を重ねる。集めたファイルの中で集まらなかったテスト(消した・改名した)と、無いファイルのテストは外す。
    落ちたテストは前の記録に足す(途中までしか実行していない)。"""
    collected_files = {nodeid.split("::", 1)[0] for nodeid in collected}
    merged = {nodeid: entry for nodeid, entry in previous.items()
              if exists(nodeid.split("::", 1)[0])
              and (nodeid in collected or nodeid.split("::", 1)[0] not in collected_files)}
    for nodeid, entry in tests.items():
        if entry.get("failed") and nodeid in merged:
            before = merged[nodeid]
            entry = {**entry, "units": sorted(set(entry["units"]) | set(before["units"])),
                     "children": sorted(set(entry["children"]) | set(before["children"]))}
        merged[nodeid] = entry
    return merged


def write(tests: dict[str, dict], collected: set[str]) -> None:
    """選ぶ側が読む形: 単位を番号に引き、テストごとに番号の列・子の入口・秒(・落ちた印)を持つ。"""
    merged = merge(_load(DEPS_FILE), tests, collected, exists=lambda path: (ROOT / path).is_file())
    units: dict[str, int] = {}
    packed = {nodeid: {**entry, "units": [units.setdefault(unit, len(units)) for unit in entry["units"]]}
              for nodeid, entry in merged.items()}
    DEPS_FILE.parent.mkdir(parents=True, exist_ok=True)
    temporary = DEPS_FILE.with_suffix(f".{os.getpid()}.tmp")
    temporary.write_text(json.dumps({"version": 1, "units": list(units), "tests": packed}), encoding="utf-8")
    os.replace(temporary, DEPS_FILE)


def keep_selected(config, items) -> None:
    """tools/related_tests.py が選んだものだけを残す。丸ごとのファイル・選んだノード・記録に無いノード(記録の後に足したテスト)。"""
    chosen = json.loads(Path(config.getoption("related_selection")).read_text(encoding="utf-8"))
    whole, nodes, recorded = set(chosen["whole"]), set(chosen["nodes"]), set(chosen["recorded"])
    kept, dropped = [], []
    for item in items:
        nodeid = item.nodeid
        keep = nodeid.split("::", 1)[0] in whole or nodeid in nodes or nodeid not in recorded
        (kept if keep else dropped).append(item)
    if dropped:
        config.hook.pytest_deselected(items=dropped)
        items[:] = kept


class RecordingPlugin:
    """xdist のワーカーでは記録して親へ送り、親(か直列の実行)がまとめて書く。"""

    def __init__(self, config) -> None:
        self.config = config
        self.recorder = None
        self.tests: dict[str, dict] = {}
        self.collected: set[str] = set()

    def pytest_sessionstart(self, session):
        # xdist の親(dsession)はテストを走らせない。記録するのはワーカーか直列の実行。
        if self.config.pluginmanager.getplugin("dsession") is None:
            self.recorder = Recorder()
            self.config.pluginmanager.register(self.recorder, "duocad-deps-recorder")
            self.recorder.start()

    def pytest_testnodedown(self, node, error):
        payload = getattr(node, "workeroutput", {}).get(_WORKER_KEY)
        if payload:
            result = json.loads(payload)
            self.tests.update(result["tests"])
            self.collected.update(result["collected"])

    @pytest.hookimpl(trylast=True)
    def pytest_sessionfinish(self, session):
        if self.recorder is not None:
            self.recorder.stop()
            result = self.recorder.result()
            self.tests.update(result["tests"])
            self.collected.update(result["collected"])
        if hasattr(self.config, "workeroutput"):
            self.config.workeroutput[_WORKER_KEY] = json.dumps({"tests": self.tests, "collected": sorted(self.collected)})
        elif self.tests:
            write(self.tests, self.collected)

"""変えたコードを実行するテストだけを選んで回す。

    .venv/Scripts/python.exe tools/related_tests.py               # 作業ツリーの変更(未コミット・未追跡)に関係するテスト
    .venv/Scripts/python.exe tools/related_tests.py --base main   # main からの変更(コミット済みも含む)
    .venv/Scripts/python.exe tools/related_tests.py --list        # 選ぶだけで回さない
    .venv/Scripts/python.exe tools/related_tests.py --record      # 全件を回して、各テストが実行した関数を記録し直す
    .venv/Scripts/python.exe tools/related_tests.py -- -x         # `--` の後ろは pytest へそのまま渡す

選び方(docs/DEVELOPMENT.md「pytest」):
- `.py` は関数の単位で比べる。base と中身(AST。docstring・コメント・行の位置は見ない)が違う関数を、前に記録した実行
  (pytest が毎回 .pytest_cache/duocad/test-deps.json に残す。tests/deps_recorder.py)で実行していたテストを選ぶ。
  関数の外(import・定数・クラスの属性)が変わったら、そのファイルの関数を1つでも実行したテストと、
  そのファイルを import するファイルの関数を実行したテストを選ぶ。テストのファイル自身を変えたらファイルごと回す。
- 子プロセス(kernel_worker など)の中の実行は記録に写らないので、子と話したテストは、子の入口から import で辿れる
  ファイルを変えたら選ぶ。
- `.py` 以外(`tests/*.mjs`・`web/`・`tests/fixtures/`・docs)は、テストが文字列に書いたファイル名と TS の相対 import で辿る。
  glob などでフォルダを走査するテストは、文字列に書いたトップのフォルダ(`"duocad"`、`"web"`)の下を全部使うとみなす。
- `pyproject.toml`・`uv.lock`・`tests/conftest.py` を変えたら全件。記録が無ければ全件を記録つきで回す。

拾えないもの: 文字列を組み立てて開くファイル、記録した後に増えた呼び出しの経路のうち変えた関数を通らないもの。
これらの壊れは develop → main の前の全件(tools/gate.ps1)で拾う。
"""
from __future__ import annotations

import argparse
import ast
import hashlib
import json
import os
import posixpath
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PYTHON = ROOT / ".venv" / "Scripts" / "python.exe"
DEPS_FILE = ROOT / ".pytest_cache" / "duocad" / "test-deps.json"

#: 変えたら全件を回すファイル(どのテストの実行にも効くが、関数の記録には写らない)。
RUN_ALL = {"pyproject.toml", "uv.lock", "tests/conftest.py"}
#: import の起点になるフォルダ(pyproject の pythonpath と、pytest がテストのフォルダを sys.path に入れる分)。
IMPORT_ROOTS = ("", "tests", "tests/topopt")
TS_SUFFIXES = (".ts", ".mjs", ".js", ".svelte")
SCAN_CALLS = {"glob", "rglob", "iterdir", "walk", "listdir", "scandir"}
FROZEN = "tests/topopt/"
#: 評価口(`tests/eval_*.mjs`)を名前で並べて回すテスト。関係する評価口の分だけを回す。
EVALUATOR_RUNNER = "tests/test_ts_evaluators.py"
EVALUATOR_TEST = "test_the_typescript_pure_functions_pass_their_own_assertions"
EVALUATOR_GUARD = "test_every_evaluator_is_run_by_some_test"
#: 記録に無いテスト1件の見積もり(秒)。
UNKNOWN_TEST_SECONDS = 0.5
#: 見積もりがこれを超えたら4ワーカーで並べる(立ち上げに約10秒かかる。docs/DEV_NOTES.md「環境」)。
PARALLEL_ABOVE_SECONDS = 20.0

TRANSITIVE = "import"
#: 変わったのがそのファイル自身のときだけ関係とみなし、その先は辿らない(親パッケージの __init__.py と conftest.py)。
#: `duocad/__init__.py` は verb をすべて登録のために import するので、辿ると何を変えても全件になる。
TERMINAL = "terminal"
TS_IMPORT = re.compile(r"""(?:\bfrom\s*|\bimport\s*\(?\s*)['"](\.{1,2}/[^'"]+)['"]""")
FILE_TOKEN = re.compile(r"[\w.\-]+\.[A-Za-z0-9]+")
DOTTED = re.compile(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+")


# ---- 関数の単位で比べる ----------------------------------------------------------------------------------------

def _strip_docstring(body: list) -> list:
    if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) \
            and isinstance(body[0].value.value, str):
        return body[1:]
    return body


def _fingerprint(node: ast.AST) -> str:
    """行の位置と docstring を除いた AST の要約。コメントは AST に無いので、コメントだけの変更は変更にならない。"""
    for child in ast.walk(node):
        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Module)):
            child.body = _strip_docstring(child.body) or [ast.Pass()]
    return hashlib.sha1(ast.dump(node).encode()).hexdigest()


@dataclass
class Outline:
    """1ファイルを関数の単位に分けた要約。"""
    #: "Class.method" -> 要約。単位はモジュール直下・クラスの中(if・try の中も)の def。入れ子の def は外側に含める
    #: (記録側は co_qualname の `.<locals>` より前で単位にそろえる。tests/deps_recorder.py の unit_of)。
    units: dict[str, str] = field(default_factory=dict)
    #: 関数の外で束ねる名前(import は1語ずつ・代入・クラスの見出しと属性) -> 要約。クラスの中はクラス名で持つ
    names: dict[str, str] = field(default_factory=dict)
    #: 名前を束ねない、関数の外の文(登録の呼び出し・if の条件など)の要約
    side: str = ""
    #: 単位 -> 中で読む名前(`x`、`mod.x`、`a.b.x` の形)
    refs: dict[str, set[str]] = field(default_factory=dict)
    #: 関数の外の import 以外の文ごとの (束ねる名前, 読む名前)
    statements: list[tuple[list[str], set[str]]] = field(default_factory=list)
    #: import ごとの (level, モジュール, from で取り出す名前か None, 束ねる名前)
    imports: list[tuple[int, str, str | None, str]] = field(default_factory=list)


def _reads(node: ast.AST) -> set[str]:
    """読む名前。`a.b.c` は `a`・`a.b`・`a.b.c` の3つとして数える。"""
    found = set()
    for child in ast.walk(node):
        if isinstance(child, ast.Name):
            found.add(child.id)
        elif isinstance(child, ast.Attribute):
            chain, inner = [child.attr], child.value
            while isinstance(inner, ast.Attribute):
                chain.append(inner.attr)
                inner = inner.value
            if isinstance(inner, ast.Name):
                found.add(".".join([inner.id, *reversed(chain)]))
    return found


def _bound_names(statement: ast.stmt) -> list[str]:
    targets = []
    if isinstance(statement, ast.Assign):
        targets = statement.targets
    elif isinstance(statement, (ast.AnnAssign, ast.AugAssign)):
        targets = [statement.target]
    elif isinstance(statement, ast.TypeAlias):
        targets = [statement.name]
    return [node.id for target in targets for node in ast.walk(target) if isinstance(node, ast.Name)]


def outline_of(text: str) -> Outline | None:
    """構文の誤りは None。行の位置・docstring・コメントは要約に入らない(コメントだけの変更は変更にならない)。"""
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return None
    shape = Outline()
    parts: dict[str, list[str]] = {}
    names: dict[str, list[str]] = {}
    side: list[str] = []

    def visit(statements: list, prefix: str, owner: str | None) -> None:
        for statement in statements:
            if isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef)):
                qual = prefix + statement.name
                shape.refs.setdefault(qual, set()).update(_reads(statement))
                parts.setdefault(qual, []).append(_fingerprint(statement))
            elif isinstance(statement, ast.ClassDef):
                header = ast.ClassDef(statement.name, statement.bases, statement.keywords, [], statement.decorator_list,
                                      getattr(statement, "type_params", []))
                names.setdefault(owner or statement.name, []).append(ast.dump(header))
                shape.statements.append(([owner or statement.name], _reads(header)))
                visit(_strip_docstring(statement.body), prefix + statement.name + ".", owner or statement.name)
            elif isinstance(statement, (ast.If, ast.Try, ast.With)) and any(
                    isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Import, ast.ImportFrom))
                    for child in ast.walk(statement)):
                for name in ("body", "orelse", "finalbody"):
                    visit(getattr(statement, name, []), prefix, owner)
                for handler in getattr(statement, "handlers", []):
                    visit(handler.body, prefix, owner)
                header = {k: v for k, v in ast.iter_fields(statement) if k not in ("body", "orelse", "finalbody", "handlers")}
                side.append(repr(sorted((k, ast.dump(v) if isinstance(v, ast.AST) else repr(v)) for k, v in header.items())))
            elif owner is not None:
                # クラスの属性(dataclass の欄など)はクラスの名前の変更として扱う。
                names.setdefault(owner, []).append(ast.dump(statement))
                shape.statements.append(([owner], _reads(statement)))
            elif isinstance(statement, (ast.Import, ast.ImportFrom)):
                # 1語ずつ比べる(並びに1語足しても、他の語は変わらない)。
                for alias in statement.names:
                    if isinstance(statement, ast.ImportFrom):
                        entry = (statement.level, statement.module or "", alias.name, alias.asname or alias.name)
                    else:
                        entry = (0, alias.name, None, alias.asname or alias.name.split(".")[0])
                    if alias.name == "*":
                        side.append(repr(entry))
                        continue
                    names.setdefault(entry[3], []).append(repr(entry))
                    shape.imports.append(entry)
            else:
                bound = _bound_names(statement)
                for name in bound:
                    names.setdefault(name, []).append(ast.dump(statement))
                if not bound:
                    side.append(ast.dump(statement))
                shape.statements.append((bound, _reads(statement)))

    visit(_strip_docstring(tree.body), "", None)
    digest = lambda pieces: hashlib.sha1("\n".join(pieces).encode()).hexdigest()
    shape.units = {qual: digest(p) for qual, p in parts.items()}
    shape.names = {name: digest(p) for name, p in names.items()}
    shape.side = digest(side)
    return shape


@dataclass
class Change:
    """1ファイルの base と今の違い。"""
    units: set[str] = field(default_factory=set)
    names: set[str] = field(default_factory=set)
    side: bool = False


def change_of(old: str | None, new: str | None) -> Change | None:
    """old/new はファイルの中身(無ければ None)。比べられない(構文の誤り)ときは None。"""
    before = outline_of(old) if old is not None else Outline()
    after = outline_of(new) if new is not None else Outline()
    if before is None or after is None:
        return None
    differ = lambda a, b: {key for key in a.keys() | b.keys() if a.get(key) != b.get(key)}
    return Change(units=differ(before.units, after.units), names=differ(before.names, after.names),
                  side=before.side != after.side and old is not None and new is not None)


# ---- import とファイル名の静的な繋がり -----------------------------------------------------------------------

@dataclass
class Graph:
    files: set[str]
    #: ファイル -> {(使うファイル, 辺の種類)}
    deps: dict[str, set[tuple[str, str]]] = field(default_factory=dict)
    #: テストファイル -> 走査するトップのフォルダ
    scans: dict[str, set[str]] = field(default_factory=dict)

    def add(self, src: str, dst: str, kind: str) -> None:
        if src != dst:
            self.deps.setdefault(src, set()).add((dst, kind))

    def reverse(self) -> dict[str, list[tuple[str, str]]]:
        reverse: dict[str, list[tuple[str, str]]] = {}
        for src, targets in self.deps.items():
            for dst, kind in targets:
                reverse.setdefault(dst, []).append((src, kind))
        return reverse


def module_candidates(name: str, known: set[str], extra_roots: tuple[str, ...] = ()) -> list[str]:
    """モジュール名 `a.b.c` に当たるファイル(`a/b/c.py` か `a/b/c/__init__.py`)。"""
    rel = name.replace(".", "/")
    found = []
    for root in (*IMPORT_ROOTS, *extra_roots):
        base = posixpath.join(root, rel) if root else rel
        for path in (base + ".py", base + "/__init__.py"):
            if path in known:
                found.append(path)
    return found


def from_base(path: str, level: int, module: str) -> str:
    """`from <level 個の . ><module> import ...` が指すモジュール名(path のファイルの中に書いたとき)。"""
    if not level:
        return module
    package = path[: -len(".py")].split("/")[:-1]
    package = package[: len(package) - (level - 1)]
    return ".".join(package + ([module] if module else []))


def parent_inits(path: str) -> list[str]:
    """`duocad/verbs/fillet.py` を import すると先に実行される `duocad/__init__.py`・`duocad/verbs/__init__.py`。"""
    parts = path.split("/")[:-1]
    if path.endswith("/__init__.py"):
        parts = parts[:-1]
    return ["/".join(parts[: i + 1]) + "/__init__.py" for i in range(len(parts))]


def python_edges(path: str, text: str, known: set[str], basenames: dict[str, list[str]],
                 top_dirs: set[str]) -> tuple[set[tuple[str, str]], set[str] | None]:
    """1つの .py が使うファイルと辺の種類、フォルダを走査するなら走査するトップのフォルダ。"""
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return set(), None
    edges: set[tuple[str, str]] = set()
    here = (posixpath.dirname(path),)

    def use(targets: list[str], kind: str) -> bool:
        for target in targets:
            edges.add((target, kind))
            for init in parent_inits(target):
                if init in known and init != target:
                    edges.add((init, TERMINAL))
        return bool(targets)

    literals: set[str] = set()
    scans = False
    # docstring のファイル名(「docs/X.md を見よ」)は使っているのではないので数えない。
    docstrings = {
        id(owner.body[0].value) for owner in ast.walk(tree)
        if isinstance(owner, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
        and owner.body and isinstance(owner.body[0], ast.Expr) and isinstance(owner.body[0].value, ast.Constant)
    }
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                use(module_candidates(alias.name, known, here), TRANSITIVE)
        elif isinstance(node, ast.ImportFrom):
            base = from_base(path, node.level, node.module or "")
            # `from pkg import sub` はサブモジュールだけを使う。名前を取り出すなら pkg 自身(__init__.py)を使う。
            names_only = False
            for alias in node.names:
                if alias.name == "*" or not use(module_candidates(f"{base}.{alias.name}", known, here), TRANSITIVE):
                    names_only = True
            use(module_candidates(base, known, here), TRANSITIVE if names_only else TERMINAL)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docstrings:
            literals.add(node.value)
        elif isinstance(node, ast.Call):
            func = node.func
            name = func.attr if isinstance(func, ast.Attribute) else func.id if isinstance(func, ast.Name) else ""
            scans = scans or name in SCAN_CALLS

    for literal in literals:
        for token in FILE_TOKEN.findall(literal.replace("\\", "/")):
            for target in basenames.get(posixpath.basename(token), ()):
                edges.add((target, TRANSITIVE))
        if DOTTED.fullmatch(literal) and literal.split(".")[0] in top_dirs:
            parts = literal.split(".")
            for end in range(len(parts), 1, -1):
                if use(module_candidates(".".join(parts[:end]), known, here), TRANSITIVE):
                    break
    scanned = {literal for literal in literals if literal in top_dirs} if scans else None
    return edges, scanned or None


def ts_edges(path: str, text: str, known: set[str]) -> set[tuple[str, str]]:
    edges = set()
    for spec in TS_IMPORT.findall(text):
        base = posixpath.normpath(posixpath.join(posixpath.dirname(path), spec))
        stem = base[: -len(".js")] if base.endswith(".js") else base
        for candidate in (base, stem + ".ts", base + ".ts", base + ".mjs", base + ".js", base + ".svelte", base + "/index.ts"):
            if candidate in known:
                edges.add((candidate, TRANSITIVE))
                break
    return edges


def build_graph(texts: dict[str, str], gone: set[str] = frozenset()) -> Graph:
    """texts: リポジトリの相対パス(/ 区切り) -> 中身。gone: 消したファイル(import している側から辿れるように名前だけ持つ)。"""
    known = set(texts) | set(gone)
    graph = Graph(files=known)
    basenames: dict[str, list[str]] = {}
    for path in known:
        name = posixpath.basename(path)
        if name != "__init__.py":
            basenames.setdefault(name, []).append(path)
    top_dirs = {path.split("/")[0] for path in known if "/" in path}
    for path, text in texts.items():
        if path.endswith(".py"):
            edges, scanned = python_edges(path, text, known, basenames, top_dirs)
            for target, kind in edges:
                graph.add(path, target, kind)
            if scanned and is_test(path):
                graph.scans[path] = scanned
        elif path.endswith(TS_SUFFIXES):
            for target, kind in ts_edges(path, text, known):
                graph.add(path, target, kind)
    return graph


def is_test(path: str) -> bool:
    return path.startswith("tests/") and posixpath.basename(path).startswith("test_") and path.endswith(".py")


def test_names(text: str) -> set[str]:
    """テストファイルに def で書いたテスト(`test_x`・`TestY::test_z`)。引数で増やした分は数えない。"""
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return set()
    names = set()
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test"):
            names.add(node.name)
        elif isinstance(node, ast.ClassDef) and node.name.startswith("Test"):
            names.update(f"{node.name}::{item.name}" for item in node.body
                         if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) and item.name.startswith("test"))
    return names


def static_dependents(graph: Graph, changed: set[str], through=lambda path: True) -> set[str]:
    """変えたファイルを(静的に)使うファイル。終端の辺は、変わったのがそのファイル自身のときだけ遡る。
    through(path) が偽のファイルには入るが、その先へは遡らない。"""
    reverse = graph.reverse()
    seen = set(changed)
    stack = list(changed)
    while stack:
        node = stack.pop()
        if node not in changed and not through(node):
            continue
        for src, kind in reverse.get(node, ()):
            if kind == TERMINAL and node not in changed:
                continue
            if src not in seen:
                seen.add(src)
                stack.append(src)
    return seen


def static_closure(graph: Graph, start: str) -> set[str]:
    """start から import で辿れるファイル(終端の辺の先は辿らない)。"""
    seen, stack = {start}, [start]
    while stack:
        for dst, kind in graph.deps.get(stack.pop(), ()):
            if dst not in seen:
                seen.add(dst)
                if kind == TRANSITIVE:
                    stack.append(dst)
    return seen


# ---- 選ぶ -------------------------------------------------------------------------------------------------------

@dataclass
class Deps:
    """前に記録した実行(tests/deps_recorder.py)。
    tests: ノードID -> {"units": {"path::Qual", ...}, "children": {子の入口のファイル}, "seconds": 秒, "failed": 前に落ちたか}"""
    tests: dict[str, dict]

    @classmethod
    def load(cls, path: Path = DEPS_FILE) -> "Deps | None":
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            units = raw["units"]
            tests = {nodeid: {"units": {units[i] for i in entry["units"]}, "children": set(entry["children"]),
                              "seconds": entry["seconds"], "failed": entry.get("failed", False)}
                     for nodeid, entry in raw["tests"].items()}
            # 共有するフィクスチャ(scope="module" など)を使うテストは1組にする。準備や中の lru_cache の計算を
            # どのテストが受け持つかは並べ方で変わるので、組の誰かが実行した関数を組の全員が実行したとみなす。
            groups: dict[str, list[str]] = {}
            for nodeid, entry in raw["tests"].items():
                for fixture in entry.get("shared", ()):
                    groups.setdefault(fixture, []).append(nodeid)
            for members in groups.values():
                union = set().union(*(tests[nodeid]["units"] for nodeid in members))
                children = set().union(*(tests[nodeid]["children"] for nodeid in members))
                for nodeid in members:
                    tests[nodeid]["units"] = tests[nodeid]["units"] | union
                    tests[nodeid]["children"] = tests[nodeid]["children"] | children
            return cls(tests)
        except (OSError, ValueError, KeyError, IndexError, TypeError):
            return None


@dataclass
class Selection:
    run_all: bool = False
    #: 丸ごと回すテストファイル
    whole: set[str] = field(default_factory=set)
    #: 個別に回すノードID
    nodes: set[str] = field(default_factory=set)
    #: 集めて、記録に無いテストを回すファイル(変えたテストファイルと、記録の後に足したテストを持つファイル)
    collect: set[str] = field(default_factory=set)
    #: 凍結中の形状最適化(tests/topopt/)で関係したもの。--topopt のときだけ whole に入る
    frozen: set[str] = field(default_factory=set)
    #: 理由(表示用): ノードIDかファイル -> 最初に見つかった理由
    why: dict[str, str] = field(default_factory=dict)

    def take_file(self, path: str, reason: str, include_frozen: bool) -> None:
        if path.startswith(FROZEN):
            self.frozen.add(path)
            if not include_frozen:
                return
        self.whole.add(path)
        self.why.setdefault(path, reason)

    def take_node(self, nodeid: str, reason: str) -> None:
        self.nodes.add(nodeid)
        self.why.setdefault(nodeid, reason)

    def files(self) -> set[str]:
        return self.whole | self.collect | {nodeid.split("::", 1)[0] for nodeid in self.nodes}


def select(graph: Graph, deps: Deps, changed: set[str], versions: dict[str, tuple[str | None, str | None]],
           texts: dict[str, str], include_frozen: bool = False) -> Selection:
    """changed: 変えたファイル。versions: 変えた .py -> (base の中身, 今の中身)。無いものは None。texts: 今の中身。"""
    selection = Selection()
    if changed & RUN_ALL:
        selection.run_all = True
        return selection
    by_unit: dict[str, set[str]] = {}
    by_file: dict[str, set[str]] = {}
    for nodeid, entry in deps.tests.items():
        for unit in entry["units"]:
            by_unit.setdefault(unit, set()).add(nodeid)
            by_file.setdefault(unit.split("::", 1)[0], set()).add(nodeid)
    outlines: dict[str, Outline | None] = {}
    for nodeid, entry in deps.tests.items():
        if entry["failed"] and nodeid.split("::", 1)[0] in graph.files:
            selection.take_node(nodeid, "前に落ちた(通るまで回す)")

    def outline(path: str) -> Outline | None:
        if path not in outlines:
            outlines[path] = outline_of(texts[path]) if path in texts else None
        return outlines[path]

    def take_unit(path: str, qual: str, reason: str) -> None:
        for nodeid in by_unit.get(f"{path}::{qual}", ()):
            selection.take_node(nodeid, reason)

    def take_broadly(path: str, reason: str) -> None:
        """関数の単位で絞れないとき: このファイルを実行したテストと、このファイルを import しているテスト。"""
        for nodeid in by_file.get(path, ()):
            selection.take_node(nodeid, reason)
        for importer, _kind in reverse.get(path, ()):
            if is_test(importer):
                selection.take_file(importer, f"{path} を import している", include_frozen)

    def received(reader: str, shape: Outline, source: str, wanted: frozenset[str]) -> tuple[set[str], set[str]]:
        """reader が source から受け取った wanted の名前を、reader の中での読み方にする。
        (`from source import x` の x、`import source as m` の m.x の形, そのうち reader が関数の外で受け直した名前)"""
        reads, passed_on = set(), set()
        here = (posixpath.dirname(reader),)
        for level, module, picked, bound in shape.imports:
            base = from_base(reader, level, module) if picked is not None else module
            if picked is not None and source in module_candidates(base, graph.files, here):
                if picked in wanted:
                    reads.add(bound)
                    passed_on.add(bound)
            elif source in module_candidates(f"{base}.{picked}" if picked is not None else base, graph.files, here):
                access = bound if picked is not None or bound != module.split(".")[0] else module
                reads.update(f"{access}.{name}" for name in wanted)
        return reads, passed_on

    def take_readers(path: str, names: set[str]) -> None:
        """関数の外で束ねる名前(import・定数・クラス)を変えたら、その名前を読む関数を実行したテスト。
        `from x import 名前` で受け直した先・その名前から作った名前も辿る。同じ名前でも、別のところから受け取ったものは数えない。"""
        work, seen = [(path, frozenset(names))], set()
        while work:
            here, wanted = work.pop()
            if (here, wanted) in seen:
                continue
            seen.add((here, wanted))
            reason = f"{here} の {'・'.join(sorted(wanted))} を読む"
            for reader in [here] + sorted({src for src, kind in reverse.get(here, ()) if kind == TRANSITIVE and src.endswith(".py")}):
                shape = outline(reader)
                if shape is None:
                    take_broadly(reader, f"{reader} が読めない")
                    continue
                if reader == here:
                    reads, passed_on = set(wanted), set()
                else:
                    reads, passed_on = received(reader, shape, here, wanted)
                if passed_on:
                    work.append((reader, frozenset(passed_on)))
                if not reads:
                    continue
                for qual, read in shape.refs.items():
                    if read & reads or (reader == here and qual.split(".")[0] in wanted):
                        take_unit(reader, qual, reason)
                for bound, read in shape.statements:
                    if reader == here and set(bound) & wanted or not read & reads:
                        continue
                    if is_test(reader):
                        selection.take_file(reader, reason, include_frozen)
                    elif bound:
                        work.append((reader, frozenset(bound)))
                    else:
                        take_broadly(reader, reason)

    reverse = graph.reverse()
    changed_py = {path for path in changed if path.endswith(".py")}
    for path in sorted(changed_py):
        old, new = versions.get(path, (None, None))
        change = change_of(old, new)
        if is_test(path):
            if new is None:
                continue
            # 変えたテスト関数・フィクスチャと、記録に無い(足した)テストを回す。関数の外の文と pytestmark はファイルごと。
            if change is None or old is None or change.side or "pytestmark" in change.names:
                selection.take_file(path, "テストのファイルを足した・関数の外の文を変えた", include_frozen)
                continue
            if not path.startswith(FROZEN) or include_frozen:
                selection.collect.add(path)
        elif change is None or old is None or new is None:
            take_broadly(path, f"{path} を足した・消した・読めない")
            continue
        for qual in change.units:
            take_unit(path, qual, f"{path}::{qual} を実行した")
        if change.side:
            take_broadly(path, f"{path} の関数の外の文(名前を束ねない)を変えた")
        if change.names:
            take_readers(path, change.names)

    # 子プロセスの中は記録に写らない。子の入口から辿れるファイルを変えたら、子と話したテストを回す。
    entries = {entry for test in deps.tests.values() for entry in test["children"]}
    touched = {entry for entry in entries if static_closure(graph, entry) & changed_py}
    for nodeid, entry in deps.tests.items():
        hit = entry["children"] & touched
        if hit:
            selection.take_node(nodeid, f"子プロセス({sorted(hit)[0]})から辿れるファイルを変えた")

    # .py 以外: テストが名前を書いたファイル・TS の import・フォルダの走査で辿る。本体の .py を経由しては遡らない
    # (本体が読むファイルは、本体を実行したテストを数えられない)。
    others = changed - changed_py
    if others:
        reached = static_dependents(graph, others, through=lambda p: not p.endswith(".py") or p.startswith("tests/"))
        for path in sorted(reached):
            if is_test(path) and path != EVALUATOR_RUNNER:
                selection.take_file(path, "名前を書いたファイル(か、その import 先)を変えた", include_frozen)
        for nodeid in _evaluator_nodes(graph, others, reached):
            selection.take_node(nodeid, "評価口(か、その import 先)を変えた")
    for test, dirs in graph.scans.items():
        if any(path.split("/")[0] in dirs for path in changed):
            selection.take_file(test, f"{'・'.join(sorted(dirs))} の下を走査している", include_frozen)

    # 記録の後に足され、まだ一度も回っていないテスト(別のセッションのコミットなど、この差分に無いもの)は、一度回して記録に載せる。
    recorded: dict[str, set[str]] = {}
    for nodeid in deps.tests:
        path, name = nodeid.split("::", 1)
        recorded.setdefault(path, set()).add(name.split("[", 1)[0])
    for path in sorted(texts):
        if (is_test(path) and path not in selection.whole and (not path.startswith(FROZEN) or include_frozen)
                and test_names(texts[path]) - recorded.get(path, set())):
            selection.collect.add(path)
            selection.why.setdefault(path, "記録の後に足した")
    return selection


def _evaluator_nodes(graph: Graph, changed: set[str], reached: set[str]) -> list[str]:
    evaluators = sorted(posixpath.basename(target) for target, kind in graph.deps.get(EVALUATOR_RUNNER, ())
                        if posixpath.basename(target).startswith("eval_") and target.endswith(".mjs") and target in reached)
    nodes = [f"{EVALUATOR_RUNNER}::{EVALUATOR_TEST}[{name}]" for name in evaluators]
    # 評価口を足したり変えたりしたら、どのテストも回さない評価口が無いかも見る。
    if any(posixpath.basename(path).startswith("eval_") and path.startswith("tests/") for path in changed):
        nodes.append(f"{EVALUATOR_RUNNER}::{EVALUATOR_GUARD}")
    return nodes


# ---- git と実行 -------------------------------------------------------------------------------------------------

def _git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, encoding="utf-8", check=True).stdout


def changed_files(base: str) -> tuple[set[str], set[str]]:
    """(変えたファイル, そのうち消したファイル)。作業ツリーと base の差分に、未追跡のファイルを足す。"""
    changed, gone = set(), set()
    for line in _git("diff", "--name-status", "--no-renames", base).splitlines():
        status, path = line.split("\t", 1)
        changed.add(path)
        if status.startswith("D"):
            gone.add(path)
    changed.update(_untracked())
    return changed, gone


def _untracked() -> list[str]:
    """未追跡のファイル。ただし追跡しているファイルが1つも無いトップのフォルダの中は数えない
    (pytest の --basetemp を Git Bash が書き換えて、リポジトリ直下に一時フォルダが落ちることがある)。"""
    tops = {path.split("/", 1)[0] for path in _git("ls-files").splitlines() if "/" in path}
    return [path for path in _git("ls-files", "--others", "--exclude-standard").splitlines()
            if "/" not in path or path.split("/", 1)[0] in tops]


def read_repo() -> dict[str, str]:
    texts = {}
    paths = set(_git("ls-files").splitlines()) | set(_untracked())
    for path in paths:
        if path.endswith((".py", *TS_SUFFIXES)):
            try:
                texts[path] = (ROOT / path).read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
        else:
            texts.setdefault(path, "")
    return texts


def versions_of(paths: set[str], base: str, texts: dict[str, str]) -> dict[str, tuple[str | None, str | None]]:
    versions = {}
    for path in paths:
        shown = subprocess.run(["git", "show", f"{base}:{path}"], cwd=ROOT, capture_output=True, text=True, encoding="utf-8")
        versions[path] = (shown.stdout if shown.returncode == 0 else None, texts.get(path))
    return versions


def estimated_seconds(selection: Selection, deps: Deps) -> float:
    total = 0.0
    for nodeid in selection.nodes:
        total += deps.tests.get(nodeid, {}).get("seconds", UNKNOWN_TEST_SECONDS)
    for path in selection.whole:
        recorded = [entry["seconds"] for nodeid, entry in deps.tests.items() if nodeid.split("::", 1)[0] == path]
        total += sum(recorded) if recorded else UNKNOWN_TEST_SECONDS * 10
    return total


def _pytest(args: list[str]) -> int:
    python = str(PYTHON) if PYTHON.exists() else sys.executable
    return subprocess.run([python, "-m", "pytest", "-q", *args], cwd=ROOT).returncode


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    passthrough = []
    if "--" in argv:
        index = argv.index("--")
        argv, passthrough = argv[:index], argv[index + 1:]
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--base", default="HEAD", help="この ref と作業ツリーの差分を変更とみなす(既定 HEAD = 未コミットの変更だけ)")
    parser.add_argument("--list", action="store_true", help="選んだテストと理由を出すだけで回さない")
    parser.add_argument("--record", action="store_true", help="全件を回して、各テストが実行した関数を記録し直す")
    parser.add_argument("--topopt", action="store_true", help="凍結中の形状最適化のテスト(tests/topopt/)も選ぶ")
    args = parser.parse_args(argv)
    topopt = ["--topopt"] if args.topopt else []
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8")

    deps = Deps.load()
    if args.record or deps is None:
        if args.list:
            print("各テストが実行した関数の記録がまだありません(--record で全件を記録つきで回す)。", file=sys.stderr)
            return 1
        if deps is None:
            print("各テストが実行した関数の記録がまだ無いので、全件を記録つきで回します。", file=sys.stderr)
        return _pytest([*topopt, *passthrough])

    changed, gone = changed_files(args.base)
    texts = read_repo()
    graph = build_graph(texts, gone)
    selection = select(graph, deps, changed, versions_of({p for p in changed if p.endswith(".py")}, args.base, texts),
                       texts, include_frozen=args.topopt)
    if selection.run_all:
        print(f"{'・'.join(sorted(changed & RUN_ALL))} を変えたので全件(記録つき)。", file=sys.stderr)
        if args.list:
            return 0
        return _pytest([*topopt, *passthrough])

    if not changed and not selection.files():
        print(f"{args.base} から変えたファイルがありません(コミット済みの変更なら --base <変える前の ref>)。", file=sys.stderr)
        return 0
    frozen = f"(凍結中の tests/topopt/ の {len(selection.frozen)} ファイルは --topopt で)" if selection.frozen and not args.topopt else ""
    added = selection.collect - selection.whole
    print(f"変更 {len(changed)} ファイル → テスト {len(selection.nodes)} 件 + ファイル丸ごと {len(selection.whole)} 本"
          + (f" + 記録に無いテストを {len(added)} 本のファイルから" if added else "") + frozen, file=sys.stderr)
    if args.list:
        for target in sorted(selection.whole) + sorted(selection.nodes):
            print(f"{target}\t{selection.why.get(target, '')}")
        for path in sorted(added):
            print(f"{path}\t記録に無いテストだけ({selection.why.get(path, '変えたテストファイル')})")
        return 0
    files = sorted(path for path in selection.files() if (ROOT / path).is_file())
    if not files:
        return 0
    seconds = estimated_seconds(selection, deps)
    workers = []
    if not any(arg.startswith("-n") for arg in passthrough):
        workers = ["-n", "4"] if seconds > PARALLEL_ABOVE_SECONDS else ["-n", "0"]
    print(f"見積もり {seconds:.0f} 秒 → {'4ワーカー' if workers == ['-n', '4'] else '直列'}", file=sys.stderr)
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as handle:
        recorded = sorted(nodeid for nodeid in deps.tests if nodeid.split("::", 1)[0] in files)
        json.dump({"whole": sorted(selection.whole), "nodes": sorted(selection.nodes), "recorded": recorded}, handle)
    try:
        return _pytest([*workers, f"--related-selection={handle.name}", *files, *topopt, *passthrough])
    finally:
        os.unlink(handle.name)


if __name__ == "__main__":
    sys.exit(main())

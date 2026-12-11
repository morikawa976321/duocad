"""`run_script` の子プロセスが走らせる、Python の一部(AST の許可リスト)の実行器。

**標準ライブラリだけ・duocad を import しない**。子プロセスは `python -I engine.py` で起動され、文書にもカーネルにも触れない。
ツールの呼び出しは標準入出力の JSON 行(ASCII)で親(`host.py`)へ返す:

    親 -> 子(1行目)  {"code", "tools": {名前: [引数名...]}, "seconds", "ticks"}
    子 -> 親          {"call": 名前, "kwargs": {...}}      親 -> 子  {"ok": 結果} か {"error": 文}
    子 -> 親(最後)    {"done": {"value", "output", "ticks"}} か {"fail": 文, "line", "output", "kind"}

許可リストは**LLM が書く素直なコードを通し、事故を止める**ためのもので、悪意のある入力への防壁は子プロセスの分離と上限(`host.py`)が持つ。
"""
from __future__ import annotations

import ast
import json
import math
import sys
import time
from types import SimpleNamespace
from typing import Any, Callable, Optional

#: 繰り返し(`for` の1周・内包表記の1要素・`while` の1判定)の上限。実測では sin/cos を 10 万回回して 0.02 秒。
MAX_TICKS = 400_000
#: `range` の長さの上限。
MAX_RANGE = 100_000
#: `print` の出力(と最後の式の値の JSON)を残す上限(文字)。
MAX_OUTPUT_CHARS = 4_000


class ScriptError(BaseException):
    """スクリプトの失敗。`kind` は "error"(既定)・"timeout"・"memory"。

    **`Exception` の外に置く**: スクリプトが `except Exception` で受けて、繰り返しの上限と期限を握りつぶして走り続けないため。
    """

    def __init__(self, message: str, line: Optional[int] = None, kind: str = "error") -> None:
        super().__init__(message)
        self.line = line
        self.kind = kind


class ToolFailed(RuntimeError):
    """呼んだツールが失敗した。スクリプトの中で `except Exception` で受けられる。"""


_ALLOWED = (
    ast.Module, ast.Expr, ast.Assign, ast.AugAssign, ast.AnnAssign, ast.For, ast.While, ast.If, ast.Break, ast.Continue,
    ast.Pass, ast.FunctionDef, ast.Return, ast.Lambda, ast.arguments, ast.arg, ast.Call, ast.keyword, ast.BinOp, ast.BoolOp,
    ast.UnaryOp, ast.Compare, ast.IfExp, ast.Name, ast.Load, ast.Store, ast.Constant, ast.JoinedStr, ast.FormattedValue,
    ast.List, ast.Tuple, ast.Dict, ast.Set, ast.Subscript, ast.Slice, ast.Starred, ast.NamedExpr, ast.ListComp,
    ast.DictComp, ast.SetComp, ast.GeneratorExp, ast.comprehension, ast.Attribute, ast.Try, ast.ExceptHandler, ast.Raise,
    ast.Assert, ast.Import, ast.ImportFrom, ast.alias,
    ast.Add, ast.Sub, ast.Mult, ast.Div, ast.FloorDiv, ast.Mod, ast.Pow, ast.USub, ast.UAdd, ast.Not, ast.And, ast.Or,
    ast.Eq, ast.NotEq, ast.Lt, ast.LtE, ast.Gt, ast.GtE, ast.In, ast.NotIn, ast.Is, ast.IsNot,
)

#: `math.` 以外で使ってよい属性(組み込みの型のメソッドだけ)。`format` は `"{0.__class__}"` で属性を辿れるので入れない(f 文字列を使う)。
_METHODS = frozenset({
    "append", "extend", "insert", "pop", "remove", "clear", "reverse", "sort", "index", "count", "copy",
    "items", "keys", "values", "get", "setdefault", "update", "add", "discard", "union", "intersection", "difference",
    "join", "split", "strip", "lstrip", "rstrip", "upper", "lower", "startswith", "endswith", "replace", "zfill", "isdigit",
})

_DEGREES = {
    "sind": lambda x: math.sin(math.radians(x)),
    "cosd": lambda x: math.cos(math.radians(x)),
    "tand": lambda x: math.tan(math.radians(x)),
    "asind": lambda x: math.degrees(math.asin(x)),
    "acosd": lambda x: math.degrees(math.acos(x)),
    "atand": lambda x: math.degrees(math.atan(x)),
    "atan2d": lambda y, x: math.degrees(math.atan2(y, x)),
}
_MATH = {**{name: getattr(math, name) for name in dir(math) if not name.startswith("_")}, **_DEGREES}

_EXCEPTIONS = {
    cls.__name__: cls
    for cls in (Exception, ValueError, TypeError, KeyError, IndexError, ZeroDivisionError, ArithmeticError, RuntimeError, AssertionError)
}


def to_json(value: Any, digits: Optional[int] = None) -> Any:
    """JSON にできる形へ。`digits` を渡すと小数をその桁で丸める(結果の値用。ツールへ渡す引数は丸めない)。"""
    if value is None or isinstance(value, (bool, str)):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if value != value or value in (math.inf, -math.inf) or digits is None:
            return value
        rounded = round(value, digits)
        return int(rounded) if rounded == int(rounded) and abs(rounded) < 1e15 else rounded
    if isinstance(value, (list, tuple, range, set, frozenset)):
        return [to_json(item, digits) for item in value]
    if isinstance(value, dict):
        return {str(key): to_json(item, digits) for key, item in value.items()}
    return repr(value)


class Engine:
    """スクリプト1本を走らせる。`tools` は呼べるようにする関数(名前 -> 関数)。"""

    def __init__(
        self,
        *,
        max_ticks: int = MAX_TICKS,
        max_seconds: float = 60.0,
        max_output: int = MAX_OUTPUT_CHARS,
        tools: Optional[dict[str, Callable]] = None,
    ) -> None:
        self.max_ticks = max_ticks
        self.max_seconds = max_seconds
        self.max_output = max_output
        self.tools = tools or {}
        self.ticks = 0
        self._deadline = 0.0
        self._out: list[str] = []
        self._out_kept = 0
        self._out_total = 0

    # ------------------------------------------------------------------ 検査・変換
    @staticmethod
    def _check(tree: ast.AST) -> None:
        for node in ast.walk(tree):
            line = getattr(node, "lineno", None)
            if not isinstance(node, _ALLOWED):
                raise ScriptError(f"{type(node).__name__} は使えない文法", line)
            if isinstance(node, ast.Name) and node.id.startswith("_") and node.id != "_":
                raise ScriptError(f"名前 {node.id} は使えない(先頭が _ の名前は使えない)", line)
            if isinstance(node, ast.Attribute):
                if not isinstance(node.ctx, ast.Load):
                    raise ScriptError("属性への代入は使えない", line)
                on_math = isinstance(node.value, ast.Name) and node.value.id == "math"
                if on_math and node.attr not in _MATH:
                    raise ScriptError(f"math.{node.attr} は無い", line)
                if not on_math and node.attr not in _METHODS:
                    raise ScriptError(f".{node.attr} は使えない(使えるのは math の関数と、リスト・辞書・文字列の基本のメソッド)", line)
            if isinstance(node, ast.Import) and any(alias.name != "math" or alias.asname for alias in node.names):
                raise ScriptError("import できるのは `import math` だけ(math は最初から使える)", line)
            if isinstance(node, ast.ImportFrom) and (node.module != "math" or node.level):
                raise ScriptError("import できるのは math だけ(math の関数は最初から使える)", line)
            if isinstance(node, ast.FunctionDef) and node.decorator_list:
                raise ScriptError("デコレータは使えない", line)

    @staticmethod
    def _transform(tree: ast.Module) -> ast.Module:
        """繰り返しに目盛りを足し(`__iter` / `__tick`)、最後の式の値を `__last` へ取る。import は捨てる(`math` は最初から名前空間にある)。"""

        def hook(name: str, args: list) -> ast.Call:
            return ast.Call(func=ast.Name(name, ast.Load()), args=args, keywords=[])

        class Ticks(ast.NodeTransformer):
            def visit_Import(self, node):  # noqa: N802
                return ast.copy_location(ast.Pass(), node)

            visit_ImportFrom = visit_Import

            def visit_ExceptHandler(self, node):  # noqa: N802
                # 裸の `except:` は BaseException 系の ScriptError(目盛り・期限の停止)まで受けてしまうので、`except Exception:` に書き換える。
                self.generic_visit(node)
                if node.type is None:
                    node.type = ast.copy_location(ast.Name("Exception", ast.Load()), node)
                return node

            def visit_For(self, node):  # noqa: N802
                self.generic_visit(node)
                node.iter = hook("__iter", [node.iter])
                return node

            def visit_comprehension(self, node):  # noqa: N802
                self.generic_visit(node)
                node.iter = hook("__iter", [node.iter])
                return node

            def visit_While(self, node):  # noqa: N802
                self.generic_visit(node)
                node.test = ast.Subscript(
                    value=ast.Tuple(elts=[hook("__tick", []), node.test], ctx=ast.Load()), slice=ast.Constant(1), ctx=ast.Load()
                )
                return node

        tree = Ticks().visit(tree)
        if tree.body and isinstance(tree.body[-1], ast.Expr):
            last = tree.body[-1]
            tree.body[-1] = ast.copy_location(ast.Assign(targets=[ast.Name("__last", ast.Store())], value=last.value), last)
        ast.fix_missing_locations(tree)
        return tree

    # ------------------------------------------------------------------ 実行
    def _tick(self) -> None:
        self.ticks += 1
        if self.ticks > self.max_ticks:
            raise ScriptError(f"繰り返しが多すぎる(上限 {self.max_ticks} 回)")
        if time.monotonic() > self._deadline:
            raise ScriptError(f"実行が {self.max_seconds:g} 秒を超えた", kind="timeout")

    def _write(self, text: str) -> None:
        self._out_total += len(text)
        room = self.max_output - self._out_kept
        if room > 0:
            self._out.append(text[:room])
            self._out_kept += min(room, len(text))

    @property
    def output(self) -> str:
        """`print` の出力。上限を超えた分は捨て、末尾に省略した字数を書く。"""
        text = "".join(self._out)
        if self._out_total > self._out_kept:
            text += f"…(以降 {self._out_total - self._out_kept} 字省略)"
        return text

    def _namespace(self) -> dict:
        engine = self

        def _print(*args, sep=" ", end="\n"):
            engine._write((" " if sep is None else sep).join(str(arg) for arg in args) + ("\n" if end is None else end))

        def _range(*args):
            result = range(*args)
            try:
                length = len(result)
            except OverflowError:
                length = MAX_RANGE + 1
            if length > MAX_RANGE:
                raise ScriptError(f"range が長すぎる(上限 {MAX_RANGE})")
            return result

        def _iter(iterable):
            for item in iterable:
                engine._tick()
                yield item

        builtins = {
            "abs": abs, "min": min, "max": max, "sum": sum, "round": round, "len": len, "range": _range, "enumerate": enumerate,
            "zip": zip, "sorted": sorted, "reversed": reversed, "list": list, "tuple": tuple, "dict": dict, "set": set,
            "float": float, "int": int, "str": str, "bool": bool, "any": any, "all": all, "divmod": divmod, "pow": pow,
            "map": map, "filter": filter, "isinstance": isinstance, "print": _print, "True": True, "False": False, "None": None,
            **_EXCEPTIONS,
        }
        namespace: dict[str, Any] = {"__builtins__": builtins, "__iter": _iter, "__tick": self._tick}
        namespace.update(_MATH)
        namespace["math"] = SimpleNamespace(**_MATH)
        namespace.update(self.tools)
        return namespace

    def run(self, code: str) -> Any:
        """スクリプトを走らせ、最後の式の値を返す(`print` の出力は `output`)。失敗は `ScriptError`。"""
        self.ticks = 0
        self._deadline = time.monotonic() + self.max_seconds
        self._out, self._out_kept, self._out_total = [], 0, 0
        try:
            tree = ast.parse(code, mode="exec")
        except SyntaxError as error:
            raise ScriptError(f"構文エラー: {error.msg}", error.lineno) from None
        except (ValueError, RecursionError, MemoryError) as error:
            raise ScriptError(f"コードを読めない: {type(error).__name__}", None) from None
        self._check(tree)
        try:
            compiled = compile(self._transform(tree), "<script>", "exec")
        except (RecursionError, MemoryError):
            raise ScriptError("式の入れ子が深すぎる") from None
        namespace = self._namespace()
        try:
            exec(compiled, namespace)  # noqa: S102 —— `_check` を通った AST だけ
        except ScriptError as error:
            if error.line is None:
                error.line = _script_line(error)
            raise
        except RecursionError as error:
            raise ScriptError("再帰が深すぎる", _script_line(error)) from None
        except ToolFailed as error:
            raise ScriptError(str(error), _script_line(error)) from None
        except MemoryError as error:
            raise ScriptError("メモリが足りない", _script_line(error), kind="memory") from None
        except Exception as error:  # noqa: BLE001 —— スクリプトの失敗は行番号つきで返す
            raise ScriptError(f"{type(error).__name__}: {error}", _script_line(error)) from None
        return namespace.get("__last")


def _script_line(error: BaseException) -> Optional[int]:
    """例外の経路にあるスクリプトの最後の行。"""
    line = None
    trace = error.__traceback__
    while trace is not None:
        if trace.tb_frame.f_code.co_filename == "<script>":
            line = trace.tb_lineno
        trace = trace.tb_next
    return line


# ---------------------------------------------------------------------- 子プロセスの入口
def _send(message: dict) -> None:
    sys.stdout.write(json.dumps(message) + "\n")
    sys.stdout.flush()


def _read() -> dict:
    line = sys.stdin.readline()
    if not line:
        raise SystemExit(0)  # 親が居なくなった
    return json.loads(line)


def _tool(name: str, order: list[str]) -> Callable:
    def call(*args, **kwargs):
        if len(args) > len(order):
            raise TypeError(f"{name} の引数が多すぎる(引数名: {order})")
        for key, value in zip(order, args):
            if key in kwargs:
                raise TypeError(f"{name}: {key} を2回渡した")
            kwargs[key] = value
        _send({"call": name, "kwargs": to_json(kwargs)})
        reply = _read()
        if "error" in reply:
            raise ToolFailed(reply["error"])
        return reply["ok"]

    call.__name__ = name
    return call


def main() -> None:
    request = _read()
    engine = Engine(
        max_ticks=request["ticks"],
        max_seconds=request["seconds"],
        tools={name: _tool(name, order) for name, order in request["tools"].items()},
    )
    try:
        value = engine.run(request["code"])
        text = json.dumps(to_json(value, 9), ensure_ascii=False)
        if len(text) > engine.max_output:
            text = text[: engine.max_output] + f"…(以降 {len(text) - engine.max_output} 字省略)"
            value = text
        else:
            value = to_json(value, 9)
        _send({"done": {"value": value, "output": engine.output, "ticks": engine.ticks}})
    except ScriptError as error:
        _send({"fail": str(error), "line": error.line, "kind": error.kind, "output": engine.output})
    except MemoryError:
        _send({"fail": "メモリが足りない", "line": None, "kind": "memory", "output": ""})


if __name__ == "__main__":
    main()

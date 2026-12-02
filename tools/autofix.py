"""失敗の記録(docs/FAILURE_LOG.md)を読んで直し、関門を通ったものを develop と main へマージする無人の1回。

    python tools/autofix.py pending --failures DIR [...] --state DIR      # 未見の記録と公開待ちの数(0 なら起動しなくてよい)
    python tools/autofix.py run --failures DIR [...] --models DIR --state DIR [--budget 秒] [--no-merge]

`mf\\ops\\duocad-autofix.ps1`(ops-daily の工程)が、専用の clone(本体のチェックアウトとは別)の中で呼ぶ。
直すのはエージェント `duocad-autofix`(Sonnet・xhigh。2026-12-02 本人決定)、レビューは cursor-role の review(composer)。
**判断は AI、合否は機械**: エージェントが「直した」と言っても、関門を全部通らなければ公開しない。検査したものと公開するものを
一致させる(未追跡のファイルを許さない・検査した SHA だけを push し、その SHA でだけ main へマージする)。

最終行に結果の JSON を1行出す(`{"status": ..., "summary": ...}`。status は STATUSES のどれか)。
終了コード 0 は problem 以外、1 は problem。`--no-merge` は関門とレビューまで通して止める(試運転)。
"""
from __future__ import annotations

import argparse
import ast
import ctypes
import gzip
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import zlib
from pathlib import Path
from typing import Iterable, List, Optional, Sequence

ROOT = Path(__file__).resolve().parent.parent
PYTHON = str(ROOT / ".venv" / "Scripts" / "python.exe")
TRAILER = "Autofix-Run"
STATUSES = ("idle", "deferred", "passed", "merged-develop", "merged-main", "problem")
REPLAY_RESULT = "REPLAY_RESULT: "  # tools/failures.py と揃える(層をまたぐ契約)

#: エージェントが触ってはいけないもの。触ったら公開しない(検査を緩めて通すのを防ぐ)。
PROTECTED_PATHS = (
    "duocad/failure_log.py",
    "duocad/brep_checks.py",
    "tools/autofix.py",
    "tools/failures.py",
    "tools/replay_fingerprint.py",
    "docs/FAILURE_LOG.md",
    "tests/conftest.py",
    "tests/session_support.py",
    "tests/document_support.py",
    "CLAUDE.md",
    "pyproject.toml",
    "pytest.ini",
    "setup.cfg",
    "tox.ini",
    "uv.lock",
    ".claude/",
    ".github/",
    "web/scripts/",
)
_PROTECTED_LINES = (
    re.compile(r"^[-+]\s*_?[A-Z][A-Z0-9_]*(RTOL|TOL|TOLERANCE|LEFTOVER|EPS)[A-Z0-9_]*\s*(:[^=]+)?="),  # 許容・閾値の定数
    re.compile(r"^-.*\b(KernelFailure|_require_\w+|_blend_grows|_closing|_plausible_dilation)\b"),  # 判定条件を外す
    re.compile(r"^\+.*\b(if|and|or)\s+(False|True|0|1)\b"),  # 検査を無効にする定数の条件
)
_TEST_WEAKENING = re.compile(r"pytest\.(mark\.)?(skip|xfail|importorskip)|\bskipif\b")
#: コミットに足してよいファイルの拡張子(作品の文書や STEP を写し込ませない)。
_TEXT_SUFFIXES = (".py", ".md", ".ts", ".mjs", ".js", ".svelte", ".css", ".html")

#: 置いた値(実測ではない)。全体の予算は ops の duocad-autofix.ps1 の上限より短くする。
AGENT_TIMEOUT = 3600
REPLAY_TIMEOUT = 300
GATE_TIMEOUT = 1800
GIT_TIMEOUT = 300


class Problem(Exception):
    """この回を problem で終える理由。"""


class Deferred(Exception):
    """この回は見送る(翌日やり直す)理由。"""


# ------------------------------------------------------------------ プロセス(打ち切りは子孫ごと)

_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True) if os.name == "nt" else None


class _Basic(ctypes.Structure):
    _fields_ = [("a", ctypes.c_longlong), ("b", ctypes.c_longlong), ("LimitFlags", ctypes.c_uint32),
                ("c", ctypes.c_size_t), ("d", ctypes.c_size_t), ("e", ctypes.c_uint32), ("f", ctypes.c_size_t),
                ("g", ctypes.c_uint32), ("h", ctypes.c_uint32)]


class _Extended(ctypes.Structure):
    _fields_ = [("Basic", _Basic), ("Io", ctypes.c_ulonglong * 6), ("i", ctypes.c_size_t), ("j", ctypes.c_size_t),
                ("k", ctypes.c_size_t), ("l", ctypes.c_size_t)]


class Budget:
    def __init__(self, seconds: float) -> None:
        self.deadline = time.monotonic() + seconds

    def cap(self, seconds: float) -> float:
        left = self.deadline - time.monotonic() - 30
        if left <= 0:
            raise Problem("この回の予算を使い切った")
        return min(seconds, left)


BUDGET = Budget(10500)


def run(command: Sequence[str], timeout: float, cwd: Path = ROOT, env: Optional[dict] = None) -> subprocess.CompletedProcess:
    """上限つきで走らせる。打ち切ったら子孫ごと止め(Windows のジョブ)、`Problem` にする。

    外部の罠: venv の python.exe・`.cmd` は子を起こすので、走り出してからジョブに入れると子がジョブの外に出うる。停止状態で作って入れる
    (`tools/capped_run.py` と同じ)。
    """
    timeout = BUDGET.cap(timeout)
    if _kernel32 is None:
        try:
            return subprocess.run(list(command), cwd=cwd, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
        except subprocess.TimeoutExpired:
            raise Problem(f"{command[0]} を {timeout:.0f} 秒で打ち切った") from None
    job = _kernel32.CreateJobObjectW(None, None)
    limits = _Extended()
    limits.Basic.LimitFlags = 0x2000  # KILL_ON_JOB_CLOSE
    _kernel32.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits))
    child = subprocess.Popen(list(command), cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             text=True, encoding="utf-8", errors="replace", creationflags=0x4)  # CREATE_SUSPENDED
    handle = _kernel32.OpenProcess(0x1F0FFF, False, child.pid)
    try:
        if not _kernel32.AssignProcessToJobObject(job, handle):
            child.kill()
            raise Problem(f"{command[0]} をジョブに入れられない")
        ctypes.WinDLL("ntdll").NtResumeProcess(handle)
        try:
            out, err = child.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            _kernel32.TerminateJobObject(job, 1)
            child.communicate()
            raise Problem(f"{' '.join(command[:3])} を {timeout:.0f} 秒で打ち切った") from None
        return subprocess.CompletedProcess(list(command), child.returncode, out, err)
    finally:
        _kernel32.CloseHandle(handle)
        _kernel32.CloseHandle(job)  # KILL_ON_JOB_CLOSE: 終わった後に残った子孫もここで止まる


def git(*args: str, check: bool = True) -> str:
    done = run(["git", *args], GIT_TIMEOUT)
    if check and done.returncode != 0:
        raise Problem(f"git {' '.join(args)}: {done.stderr.strip()[:300]}")
    return done.stdout.strip()


# ------------------------------------------------------------------ 判定(テストあり)

def _protected(path: str) -> bool:
    return (any(path == p or (p.endswith("/") and path.startswith(p)) for p in PROTECTED_PATHS)
            or path.rsplit("/", 1)[-1] in (".gitignore", ".gitattributes", "conftest.py"))


def touched_paths(name_status: str) -> List[str]:
    """`git log --name-status -z --format=` の出力から、足した・変えた・消したファイルと、改名・複写の前後のパス。

    外部の罠: 内容を変えない改名は差分本文に `---`/`+++` が出ないので、差分本文だけでは守るファイルの改名を見落とす。
    """
    tokens = [token.strip("\n") for token in name_status.split("\0")]
    paths: List[str] = []
    index = 0
    while index < len(tokens):
        status = tokens[index]
        index += 1
        if not re.fullmatch(r"[ACDMRTUXB]\d*", status):
            continue
        width = 2 if status[0] in "RC" else 1
        paths += [path for path in tokens[index:index + width] if path]
        index += width
    return paths


def protected_changes(diff: str, paths: Iterable[str] = ()) -> List[str]:
    """差分のうち公開しない変更: 守るファイル・許容の定数・判定条件を外す行・既存テストの書き換え・テストを飛ばす印。

    `paths` は `touched_paths` の結果(改名の前後を含む)。
    """
    found: List[str] = [f"{path}: 守るファイル" for path in paths if _protected(path)]
    current = None
    for line in diff.splitlines():
        if line.startswith(("+++ b/", "--- a/")):
            path = line[6:]
            current = path
            if _protected(path):
                found.append(f"{path}: 守るファイル")
            continue
        if line.startswith(("+++", "---")):
            continue
        if current and current.startswith("tests/"):
            if line.startswith("-"):
                found.append(f"{current}: 既存のテストを書き換えた")
            elif line.startswith("+") and _TEST_WEAKENING.search(line):
                found.append(f"{current}: テストを飛ばす印 {line.strip()[:80]}")
        if current and current.startswith("duocad/"):
            for pattern in _PROTECTED_LINES:
                if pattern.match(line):
                    found.append(f"{current}: {line.strip()[:120]}")
    return sorted(set(found))


def secrets_of(document_text: str) -> set:
    """記録した文書(本人の作品)にしか無い識別子・長い数値・名前。"""
    found = set(re.findall(r"\b(?:entity|sketch|body|param|plane)-[0-9a-f]{8,}\b", document_text))
    found |= set(re.findall(r"-?\d+\.\d{6,}", document_text))
    for literal in re.findall(r'"name"\s*:\s*("(?:[^"\\]|\\.)*")', document_text):
        try:
            name = json.loads(literal)  # 名前はエスケープを解いた形で差分に出る(`\"`・`\uXXXX`)
        except ValueError:
            continue
        if re.fullmatch(r"(ボディ|スケッチ|Body|Sketch|body|sketch|XY|YZ|ZX|XZ)\s*\d*", name) or len(name) < 3:
            continue
        found.add(name)
    return found


def leaked_tokens(published_text: str, documents: Iterable[str]) -> List[str]:
    """公開する文字列(全コミットの足した行・メッセージ・PR の本文)に、記録した文書の秘密が出ていないか。"""
    secrets = set()
    for text in documents:
        secrets |= secrets_of(text)
    published_text += "\n" + "\n".join(_decoded_literals(published_text))
    return sorted(token for token in secrets if any(form in published_text for form in _written_forms(token)))


def _decoded_literals(text: str) -> List[str]:
    """行の中の文字列リテラルを、エスケープ(引用符・`\\uXXXX` の組み合わせを含む)を解いた形にしたもの。"""
    decoded = []
    for line in text.splitlines():
        for match in re.finditer(r"""(['"])((?:\\.|(?!\1).)*)\1""", line):
            try:
                value = ast.literal_eval(match.group(0))
            except (ValueError, SyntaxError):
                continue
            if isinstance(value, str) and value != match.group(2):
                decoded.append(value)
    return decoded


def _written_forms(token: str) -> set:
    """コードや JSON に写したときの書き方(引用符・非 ASCII のエスケープ)。難読化までは追わない(レビューが見る)。"""
    escaped = token.replace("\\", "\\\\")
    forms = {token, json.dumps(token)[1:-1], json.dumps(token, ensure_ascii=False)[1:-1], repr(token)[1:-1],
             token.encode("unicode_escape").decode("ascii"),
             escaped.replace("'", "\\'"), escaped.replace('"', '\\"')}  # 単引用符・二重引用符のどちらで囲んでも
    return {form for form in forms if form}


def appended_only(base_text: str, head_text: str) -> Optional[str]:
    """既存のテストファイルへの変更が、元の内容を1文字も変えずに末尾へ足しただけか。違えば理由。

    末尾に字下げした行を足すと最後の関数の続きになるので、足した部分の最初の文(空行・コメントを除く)は字下げしていないこと。
    """
    kept = base_text.rstrip("\n")
    if not head_text.startswith(kept):
        return "既存のテストを書き換えた(末尾に足す以外の変更)"
    rest = head_text[len(kept):]
    if rest and not rest.startswith("\n"):
        return "既存の最後の行に書き足した"
    first = next((line for line in rest.splitlines() if line.strip() and not line.lstrip().startswith("#")), "")
    if first[:1].isspace():
        return "既存の最後の関数・クラスの続きに書き足した"
    return None


def added_text(messages: str, patch: str) -> str:
    """公開される文字列: メッセージ(`git log --format=%B`)と、差分(`git log -p --format=`)のハンクの中の行。

    消した行も途中のコミットに残るので含める。外すのはヘッダー(`diff --git` から最初の `@@` まで)だけ。
    ハンクの中の `+++ x` は `++ x` を足した行なので、行頭の記号でヘッダーと見分けると取りこぼす。
    """
    kept, in_hunk = [messages], False
    for line in patch.splitlines():
        if line.startswith("diff --git "):
            in_hunk = False
        elif line.startswith("@@"):
            in_hunk = True
        elif in_hunk:
            kept.append(line[1:])
    return "\n".join(kept)


def forbidden_files(numstat: str, added: Iterable[str]) -> List[str]:
    """バイナリの変更(`--numstat` の `-\t-`)と、テキストでない拡張子のファイルの追加。"""
    found = [f"バイナリ: {line.split(chr(9))[-1]}" for line in numstat.splitlines() if line.startswith("-\t-\t")]
    found += [f"テキストでないファイルの追加: {path}" for path in added if path and not path.endswith(_TEXT_SUFFIXES)]
    return sorted(set(found))


_REPLAY_EXIT = {"same": 0, "passed": 1, "different": 2}  # tools/failures.py の終了コードと揃える(層をまたぐ契約)


def parse_replay(output: str, returncode: int) -> Optional[str]:
    """再生の結果(`same`・`passed`・`different`)。最終行が結果の行でない・終了コードと食い違うなら(異常終了) None。"""
    lines = [line for line in output.splitlines() if line.strip()]
    if not lines or not lines[-1].startswith(REPLAY_RESULT):
        return None
    value = lines[-1][len(REPLAY_RESULT):].strip()
    return value if _REPLAY_EXIT.get(value) == returncode else None


def _module_bindings(source: str) -> dict:
    """モジュールの最上位で束縛する名前 → 束縛の種類(import は出どころまで)。関数・クラスの中は見ない。"""
    bindings: dict = {}

    def names_in(target: ast.AST) -> List[str]:
        return [node.id for node in ast.walk(target) if isinstance(node, ast.Name)]

    def visit(statements: list) -> None:
        for node in statements:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                bindings[node.name] = ("def",)
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    bindings[alias.asname or alias.name.split(".")[0]] = ("import", alias.name, alias.asname)
            elif isinstance(node, ast.ImportFrom):
                for alias in node.names:
                    bindings[alias.asname or alias.name] = ("from", node.module, node.level, alias.name)
            elif isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
                for target in (node.targets if isinstance(node, ast.Assign) else [node.target]):
                    bindings.update({name: ("assign",) for name in names_in(target)})
            elif isinstance(node, (ast.For, ast.AsyncFor)):
                bindings.update({name: ("assign",) for name in names_in(node.target)})
            elif isinstance(node, (ast.With, ast.AsyncWith)):
                for item in node.items:
                    if item.optional_vars is not None:
                        bindings.update({name: ("assign",) for name in names_in(item.optional_vars)})
            for field in ("body", "orelse", "finalbody", "handlers"):
                if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and isinstance(getattr(node, field, None), list):
                    visit(getattr(node, field))

    visit(ast.parse(source).body)
    return bindings


def redefined_names(base_text: str, added_text: str) -> List[str]:
    """既存のテストファイルの末尾に足した部分が、元からある名前(関数・クラス・変数・import した検査関数)を束縛し直していないか。

    後の束縛が前を隠すので、既存のテストが使う検査を差し替えられる。同じ出どころの import をもう一度書くのは構わない。
    足した部分が構文として読めなければ、全テストの実行で落ちるのでここでは見ない。
    """
    try:
        existing, added = _module_bindings(base_text), _module_bindings(added_text)
    except SyntaxError:
        return []
    return sorted(name for name, kind in added.items()
                  if name in existing and not (kind[0] in ("import", "from") and kind == existing[name]))


def review_blocks(verdict: object) -> List[str]:
    """レビューの結果が「pass で、重い指摘が無い」でなければ止める理由。形が崩れていたら(項目の欠け・未知の重さを含む)止める。"""
    if (not isinstance(verdict, dict) or verdict.get("verdict") not in ("pass", "fail")
            or not isinstance(verdict.get("findings"), list)
            or not all(isinstance(f, dict) and f.get("severity") in ("critical", "major", "minor")
                       and isinstance(f.get("summary"), str) for f in verdict["findings"])):
        return ["レビューの結果の形が読めない"]
    heavy = [f"{f.get('file')}:{f.get('line')} {f['summary']}" for f in verdict["findings"] if f["severity"] != "minor"]
    if verdict["verdict"] != "pass":
        return heavy or ["レビューが fail を返した(重い指摘の記載なし)"]
    return heavy


def commits_are_ours(shas: Iterable[str], published: Iterable[str]) -> bool:
    """main へ上げる範囲の全コミットが、この仕組みが関門を通して公開したものか。人の作業が混ざっていたら上げない。"""
    shas, known = list(shas), set(published)
    return bool(shas) and all(sha in known for sha in shas)


# ------------------------------------------------------------------ 状態

def read_json(path: Path, default):
    """記録・エージェントの結果を読む(壊れていれば無いのと同じに扱う)。"""
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def read_state(path: Path, default):
    """印・公開済み・公開待ちを読む。無いときだけ既定値。壊れた状態から書き戻すと履歴を失うので、読めなければ止める。"""
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default
    except (OSError, ValueError) as error:
        raise Problem(f"状態のファイル {path.name} を読めない(直すまで毎回止める): {error}") from None


MARK_STATUSES = ("fixed", "expected", "wontfix")


def read_marks(state: Path) -> dict:
    """記録の key → 印。形が崩れていたら止める(崩れた印でも「印あり」と数えると、記録が二度と処理されない)。"""
    marks = read_state(state / "marks.json", {})
    if not (isinstance(marks, dict)
            and all(isinstance(mark, dict) and mark.get("status") in MARK_STATUSES for mark in marks.values())):
        raise Problem("印 marks.json の中身が壊れている(直すまで毎回止める)")
    return marks


def read_published(state: Path) -> list:
    published = read_state(state / "published.json", [])
    if not (isinstance(published, list) and all(isinstance(sha, str) for sha in published)):
        raise Problem("公開済みの SHA published.json の中身が壊れている(直すまで毎回止める)")
    return published


def write_json(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(path)


_RECORD_TEXTS = ("verb", "kind", "message", "error_type", "document")  # duocad/failure_log.py が書き、tools/failures.py の再生が読む項目


def records(failure_dirs: List[Path]) -> List[tuple]:
    """記録を読む。読めない・形の崩れた記録があれば止める(黙って外すと、その記録は数えられず二度と処理されない)。"""
    found, broken = [], []
    for directory in failure_dirs:
        for path in sorted((directory / "records").glob("*.json")):
            entry = read_json(path, None)
            if (isinstance(entry, dict) and isinstance(entry.get("key"), str) and entry["key"]
                    and all(isinstance(entry.get(field), str) for field in _RECORD_TEXTS)
                    and isinstance(entry.get("args"), dict) and isinstance(entry.get("selection"), list)
                    and isinstance(entry.get("phases"), list) and entry["phases"] and set(entry["phases"]) <= {"apply", "preview"}):
                found.append((directory, entry))
            else:
                broken.append(str(path))
    if broken:
        raise Problem("読めない・形の崩れた失敗の記録がある(直すか消すまで毎回止める): " + ", ".join(broken[:5]))
    return found


def unmarked(failure_dirs: List[Path], marks: dict) -> List[tuple]:
    """(記録の置き場, 記録) の並び。回数の多い順。"""
    return sorted((item for item in records(failure_dirs) if item[1]["key"] not in marks), key=lambda item: -int(item[1].get("count", 1)))


def all_documents(failure_dirs: List[Path]) -> List[str]:
    """漏洩検査の照合元: 記録した文書と、記録そのもの(失敗した操作の引数・選択は文書に無い値でありうる)。

    読めない文書があれば止める(照合元が欠けたまま検査すると、その作品の値を見逃す)。
    """
    texts = [json.dumps(entry, ensure_ascii=False) for _, entry in records(failure_dirs)]
    for directory in failure_dirs:
        for path in (directory / "documents").glob("*.json.gz"):
            try:
                with gzip.open(path, "rt", encoding="utf-8") as handle:
                    texts.append(handle.read())
            except (OSError, EOFError, ValueError, zlib.error) as error:
                raise Problem(f"記録した文書 {path.name} を読めない(漏洩の検査ができない): {error}") from None
    return texts


def replay(directory: Path, key: str) -> tuple:
    """(`same`・`passed`・`different`・`error`, 最終行)。"""
    try:
        done = run([PYTHON, "-X", "utf8", "tools/failures.py", "replay", key, "--dir", str(directory)], REPLAY_TIMEOUT)
    except Problem as stopped:
        return "error", str(stopped)
    lines = (done.stdout + done.stderr).strip().splitlines()
    return (parse_replay(done.stdout, done.returncode) or "error"), (lines[-1] if lines else "")


_OUTCOME_PLUGIN = '''
import json, os
_RANK = {"passed": 0, "skipped": 1, "failed": 2}
_seen = {}

def pytest_runtest_logreport(report):
    outcome = "skipped" if report.skipped or hasattr(report, "wasxfail") else "failed" if report.failed else "passed"
    if _RANK[outcome] >= _RANK[_seen.get(report.nodeid, "passed")]:
        _seen[report.nodeid] = outcome

def pytest_sessionfinish(session):
    with open(os.environ["AUTOFIX_OUTCOMES"], "w", encoding="utf-8") as out:
        json.dump(_seen, out)
'''


def run_tests() -> tuple:
    """全テストを走らせ、(終了コード, {テストの ID: passed|skipped|failed}, 出力の末尾)。

    skip・xfail は書き方(`from pytest import skip` を autouse の fixture から呼ぶ等)を問わず、走らせた結果で数える。
    """
    with tempfile.TemporaryDirectory() as work:
        Path(work, "autofix_outcomes.py").write_text(_OUTCOME_PLUGIN, encoding="utf-8")
        out = Path(work) / "outcomes.json"
        env = dict(os.environ, AUTOFIX_OUTCOMES=str(out),
                   PYTHONPATH=os.pathsep.join(filter(None, [work, os.environ.get("PYTHONPATH")])))
        done = run([PYTHON, "-m", "pytest", "tests", "-q", "-p", "no:cacheprovider", "-p", "autofix_outcomes"], GATE_TIMEOUT, env=env)
        tail = " / ".join(done.stdout.strip().splitlines()[-3:])
        try:
            outcomes = json.loads(out.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raise Problem("テストの結果を集められない: " + tail) from None
        return done.returncode, outcomes, tail


def weakened_tests(before: dict, after: dict) -> List[str]:
    """直す前に走って通っていたテストが、直した後に消えた・飛ばされた。新しいテストが飛ばされた。"""
    missing = sorted(set(before) - set(after))
    problems = [f"直す前にあったテストが {len(missing)} 件走らなくなった: " + ", ".join(missing[:5])] if missing else []
    skipped = sorted(test for test, outcome in after.items() if outcome == "skipped" and before.get(test) != "skipped")
    if skipped:
        problems.append(f"直す前は飛ばされていなかったテストが {len(skipped)} 件飛ばされた: " + ", ".join(skipped[:5]))
    return problems


def scrub() -> None:
    """無視されたファイルも消す(依存の .venv と node_modules を除く)。無視の陰に置いたファイルで検査だけ通るのを防ぐ。"""
    git("clean", "-fdxq", "-e", "/.venv/", "-e", "/web/node_modules/")


def fingerprint(models: Path) -> dict:
    with tempfile.TemporaryDirectory() as work:
        out = Path(work) / "fingerprint.json"
        done = run([PYTHON, "-X", "utf8", "tools/replay_fingerprint.py", "--out", str(out), str(models)], GATE_TIMEOUT)
        if done.returncode != 0:
            raise Problem("作品の指紋が取れない: " + done.stderr.strip()[-200:])
        return json.loads(out.read_text(encoding="utf-8"))


def same_fingerprint(before: dict, after: dict) -> tuple:
    """直す前の指紋はメモリだけに持ち、比べるときに一時フォルダへ書く(エージェントが基準を書き換えられないように)。"""
    with tempfile.TemporaryDirectory() as work:
        paths = [Path(work) / "before.json", Path(work) / "after.json"]
        for path, value in zip(paths, (before, after)):
            path.write_text(json.dumps(value), encoding="utf-8")
        done = run([PYTHON, "-X", "utf8", "tools/replay_fingerprint.py", "--compare", *map(str, paths)], 600)
        return done.returncode == 0, done.stdout.strip()[-300:]


# ------------------------------------------------------------------ 関門

def gates(base: str, run_id: str, summary: str, target: tuple, others: List[tuple], documents: List[str],
          models: Path, before: dict, tests_before: dict) -> List[str]:
    """公開してよいかの機械の判定。問題の文の並び(空なら通過)。"""
    if git("status", "--porcelain"):
        return ["コミットされていない変更か未追跡のファイルが残っている(検査したものと公開するものがずれる)"]
    scrub()
    shas = git("rev-list", f"{base}..HEAD").split()
    if not shas:
        return ["エージェントがコミットを残さなかった"]
    problems: List[str] = []
    for sha in shas:
        trailer = git("log", "-1", "--format=%(trailers:key=" + TRAILER + ",valueonly)", sha).strip()
        if trailer != run_id:
            problems.append(f"{sha[:8]} に `{TRAILER}: {run_id}` の行が無い")
        if len(git("rev-list", "--parents", "-1", sha).split()) != 2:
            problems.append(f"{sha[:8]} はマージコミット")
    paths = touched_paths(git("log", "--name-status", "-z", "-M", "--format=", f"{base}..HEAD"))
    problems += [f"守る変更: {item}" for item in protected_changes(git("diff", f"{base}..HEAD"), paths)]
    for path in git("diff", "--name-only", "--diff-filter=M", f"{base}..HEAD", "--", "tests/").splitlines():
        base_text, head_text = git("show", f"{base}:{path}"), git("show", f"HEAD:{path}")
        appended = appended_only(base_text, head_text)
        if appended:
            problems.append(f"{path}: {appended}")
            continue
        added_part = head_text[len(base_text.rstrip("\n")):]
        problems += [f"{path}: 既存の {name} を定義し直した" for name in redefined_names(base_text, added_part)]
    added = git("log", "--diff-filter=A", "--name-only", "--format=", f"{base}..HEAD").splitlines()
    problems += forbidden_files(git("log", "--numstat", "--format=", f"{base}..HEAD"), added)
    published = added_text(git("log", "--format=%B", f"{base}..HEAD"), git("log", "-p", "--format=", f"{base}..HEAD")) + "\n" + summary
    published += "\n" + "\n".join(paths)  # ファイル名も公開される
    problems += [f"作品データが公開されうる: {token}" for token in leaked_tokens(published, documents)]
    if problems:
        return problems

    code, tests_after, tail = run_tests()
    if code != 0:
        return ["全テストが落ちた: " + tail]
    weakened = weakened_tests(tests_before, tests_after)
    if weakened:
        return weakened
    result, line = replay(*target)
    if result != "passed":
        problems.append(f"直した記録の再生が通らない({result}): {line}")
    for directory, key in others:
        result, line = replay(directory, key)
        if result == "error":
            problems.append(f"ほかの記録 {key} の再生が異常終了・打ち切りになった: {line}")
    same, detail = same_fingerprint(before, fingerprint(models))
    if not same:
        problems.append("作品の形が変わった(指紋が一致しない): " + detail)
    npm = "npm.cmd" if os.name == "nt" else "npm"
    for command in ([npm, "run", "build"], ["node", "scripts/smoke.mjs"], ["node", "scripts/smoke-sketch.mjs"]):
        done = run(command, GATE_TIMEOUT, cwd=ROOT / "web")
        if done.returncode != 0:
            problems.append(f"{' '.join(command)} が落ちた: " + (done.stdout + done.stderr).strip()[-200:])
            break
    if git("status", "--porcelain"):
        problems.append("関門の途中でファイルが書き換わった")
    return problems


# ------------------------------------------------------------------ エージェントとレビュー

def ask_agent(prompt: str, log: Path) -> None:
    claude = os.environ.get("CLAUDE_EXE", "claude")
    done = run([claude, "-p", "--agent", "duocad-autofix", "--model", "sonnet", "--effort", "xhigh",
                "--dangerously-skip-permissions", prompt], AGENT_TIMEOUT)
    log.write_text(done.stdout + "\n--- stderr ---\n" + done.stderr, encoding="utf-8")
    if done.returncode != 0:
        raise Problem(f"エージェントが異常終了した(exit {done.returncode}、ログ {log})")


def review(base: str, work: Path, summary: str) -> List[str]:
    request, output = work / "review-request.md", work / "review.json"
    request.write_text(
        f"リポジトリ {ROOT} のコミット範囲 {base}..HEAD(`git log -p {base}..HEAD`)をレビューしてほしい。\n\n"
        "変更の意図: verb の失敗の記録(docs/FAILURE_LOG.md)に残った OCCT の失敗を直し、最小の図形で回帰テストを1つ足した。"
        "関門を通れば無人で main までマージされる。\n"
        f"実装者の説明: {summary}\n\n"
        "範囲: 読むのは自由。ファイルの変更・コミット・git の状態を変える操作・サーバの起動はしない。\n"
        "見てほしいこと: 直し方が失敗を本当に直しているか(エラーの種類を変えて記録から消しただけではないか)、"
        "ほかの形を誤って断る・変える経路、回帰テストが実際に落ちる形を検査しているか、このリポジトリの CLAUDE.md の規律。\n",
        encoding="utf-8",
    )
    if output.exists():
        output.unlink()
    done = run(["cmd", "/c", os.environ.get("CURSOR_ROLE", str(Path.home() / ".local" / "bin" / "cursor-role.cmd")), "review",
                "-o", str(output), "-C", str(ROOT), "-f", str(request)], 1800)
    if done.returncode != 0:
        return [f"レビューが異常終了した(exit {done.returncode})"]
    try:
        text = output.read_text(encoding="utf-8")
        verdict = json.loads(text[text.index("{"): text.rindex("}") + 1])
    except (OSError, ValueError):
        verdict = None
    return review_blocks(verdict)


# ------------------------------------------------------------------ 公開

def settle(state: Path) -> Optional[dict]:
    """公開待ちの後始末を、途中で止まった回の分も含めてやり直せる形で済ませる。

    公開待ちは push の前に書く。その SHA が origin/develop に入っていれば、公開済みの SHA と `fixed` の印を(何度でも同じ結果に)足す。
    入っていなければ push まで届かなかったので公開待ちを消す(記録は印の無いまま残り、翌日やり直す)。
    """
    if not (state / "pending.json").exists():
        return None
    pending = read_state(state / "pending.json", None)
    if not (isinstance(pending, dict) and isinstance(pending.get("sha"), str) and isinstance(pending.get("shas"), list)
            and all(isinstance(sha, str) for sha in pending["shas"]) and pending["sha"] in pending["shas"]
            and all(isinstance(pending.get(key), str) for key in ("fixed", "run_id", "title", "body"))):
        raise Problem("公開待ち pending.json の中身が壊れている(直すまで毎回止める)")
    git("fetch", "-q", "origin")
    reached = run(["git", "merge-base", "--is-ancestor", pending["sha"], "origin/develop"], GIT_TIMEOUT).returncode
    if reached == 1:
        (state / "pending.json").unlink()
        return None
    if reached != 0:  # 判定できない(git の異常終了)。消すと公開済みの SHA と印を取りこぼすので残して翌日やり直す
        raise Problem(f"公開待ち {pending['sha'][:8]} が develop に入ったか判定できない(exit {reached})")
    published = read_published(state)
    write_json(state / "published.json", published + [sha for sha in pending["shas"] if sha not in published])
    marks = read_marks(state)
    if marks.get(pending["fixed"], {}).get("status") != "fixed":
        marks[pending["fixed"]] = {"status": "fixed", "note": f"autofix {pending['run_id']} ({pending['sha'][:8]})", "date": time.strftime("%Y-%m-%d")}
        write_json(state / "marks.json", marks)
    return pending


def publish_main(state: Path) -> Optional[tuple]:
    """公開待ち(develop へ push 済み)を main へマージする。(status, summary)。失敗しても公開待ちは残し、翌日やり直す。"""
    pending = settle(state)
    if not pending:
        return None
    if run(["git", "merge-base", "--is-ancestor", pending["sha"], "origin/main"], GIT_TIMEOUT).returncode == 0:
        (state / "pending.json").unlink()
        return "merged-main", f"{pending['fixed']} は main に入っている"
    tip = git("rev-parse", "origin/develop")
    if not commits_are_ours(git("rev-list", f"origin/main..{tip}").split(), read_published(state)):
        (state / "pending.json").unlink()
        return "merged-develop", f"{pending['fixed']} を develop へマージした。main との間に人の作業があるので main へは上げない"
    listed = run(["gh", "pr", "list", "--base", "main", "--head", "develop", "--state", "open", "--json", "number"], GIT_TIMEOUT)
    numbers = [item["number"] for item in json.loads(listed.stdout or "[]")] if listed.returncode == 0 else []
    if numbers:
        number = str(numbers[0])
    else:
        created = run(["gh", "pr", "create", "--base", "main", "--head", "develop", "--title", pending["title"], "--body",
                       pending["body"]], GIT_TIMEOUT)
        if created.returncode != 0:
            return "problem", f"main への PR を作れない(翌日やり直す): {created.stderr.strip()[:200]}"
        number = created.stdout.strip().rsplit("/", 1)[-1]
    merged = run(["gh", "pr", "merge", number, "--merge", "--match-head-commit", tip], GIT_TIMEOUT)
    if merged.returncode != 0:
        return "problem", f"main への PR #{number} をマージできない(翌日やり直す): {merged.stderr.strip()[:200]}"
    (state / "pending.json").unlink()
    return "merged-main", f"{pending['fixed']} を直して main へマージした(PR #{number})"


# ------------------------------------------------------------------ 1回

def recover() -> str:
    """前の回が途中で止まっていても、最新の origin/develop のきれいな状態から始める(この clone では手作業をしない前提)。"""
    git("rebase", "--abort", check=False)
    git("merge", "--abort", check=False)
    git("fetch", "-q", "--prune", "origin")
    git("checkout", "-q", "-f", "-B", "develop", "origin/develop")
    git("reset", "-q", "--hard", "origin/develop")
    scrub()
    return git("rev-parse", "HEAD")


def command_run(args: argparse.Namespace) -> tuple:
    state = Path(args.state)
    failure_dirs = [Path(d) for d in args.failures if Path(d, "records").exists()]
    base = recover()
    if not args.no_merge:  # 試運転は公開待ちに触らない
        published_main = publish_main(state)
        if published_main:  # 1回に公開は1つ。知らせが後の結果に上書きされないよう、直すのは翌日
            return published_main
    elif (state / "pending.json").exists():
        raise Deferred("公開待ちがあるので試運転しない(公開待ちは通常の回が片付ける)")
    marks = read_marks(state)
    pending = unmarked(failure_dirs, marks)
    if not pending:
        return "idle", "まだ見ていない失敗は無い"

    candidates, broken = [], []
    for directory, entry in pending:
        result, line = replay(directory, entry["key"])
        if result == "passed":
            marks[entry["key"]] = {"status": "fixed", "note": f"develop {base[:8]} で再生が通った", "date": time.strftime("%Y-%m-%d")}
        elif result in ("same", "different"):
            candidates.append((directory, entry, result))
        else:
            broken.append(f"{entry['key']}: {line[:120]}")
    write_json(state / "marks.json", marks)
    if broken:  # 黙って候補から外すと、直した後の再生の検査からも外れる。印(wontfix など)を付けるまで毎回知らせる
        raise Problem("再生が異常終了・打ち切りになる記録がある: " + " / ".join(broken)[:600])
    if not candidates:
        return "idle", f"{len(pending)} 件のうち再現したものは無い(通ったものに印を付けた)"

    before = fingerprint(args.models)
    code, tests_before, tail = run_tests()
    if code != 0:
        raise Problem("直す前の develop でテストが落ちている: " + tail)
    documents = all_documents(failure_dirs)
    run_id = time.strftime("%Y%m%d-%H%M%S")
    branch = f"autofix/{run_id}"
    work = state / "runs" / run_id
    work.mkdir(parents=True, exist_ok=True)
    git("checkout", "-q", "-b", branch)
    result_path = work / "agent-result.json"
    listing = "\n".join(
        f"- key={entry['key']} dir={directory} verb={entry['verb']} kind={entry['kind']} count={entry.get('count', 1)} "
        f"再生={'同じ失敗' if result == 'same' else '別の失敗'}: {entry['message'][:200]}"
        for directory, entry, result in candidates
    )
    instructions = f"結果は {result_path} に書く。コミットのメッセージの末尾に `{TRAILER}: {run_id}` の行を入れる。ブランチは {branch} のまま。"
    ask_agent(f"まだ見ていない失敗の記録のうち、いまの develop({base[:8]})でも再現したもの:\n{listing}\n\n{instructions}", work / "agent-fix.log")

    result = read_json(result_path, None)
    if not isinstance(result, dict):
        raise Problem(f"エージェントが結果を書かなかった(ログ {work / 'agent-fix.log'})")
    keys = {entry["key"]: (directory, entry) for directory, entry, _ in candidates}
    fixed = result.get("fixed")
    if fixed and fixed not in keys:
        raise Problem(f"エージェントが候補に無い記録を直したと言った: {fixed}")
    if fixed and any(isinstance(mark, dict) and mark.get("key") == fixed for mark in result.get("marks", []) or []):
        # 直しが関門で止まっても印が残り、翌日から候補に戻らなくなる
        raise Problem(f"エージェントが {fixed} を直したと言いつつ印も付けた(ブランチ {branch})")
    for mark in result.get("marks", []) or []:
        if isinstance(mark, dict) and mark.get("status") in ("expected", "wontfix") and mark.get("key") in keys:
            marks[mark["key"]] = {"status": mark["status"], "note": f"autofix {run_id}: {str(mark.get('note', ''))[:200]}", "date": time.strftime("%Y-%m-%d")}
    write_json(state / "marks.json", marks)
    if not fixed:
        if git("rev-list", f"{base}..HEAD"):
            raise Problem(f"エージェントが直さなかったと言いつつコミットを残した(ブランチ {branch})")
        return "idle", "直すものは無かった: " + str(result.get("summary", ""))[:300]
    target = keys[fixed]
    others = [(directory, key) for key, (directory, _) in keys.items() if key != fixed]

    findings: List[str] = []
    for attempt in range(2):
        summary = str(read_json(result_path, {}).get("summary", ""))
        findings = gates(base, run_id, summary, (target[0], fixed), others, documents, args.models, before, tests_before)
        if not findings:
            findings = review(base, work, summary)
        if not findings or attempt == 1:
            break
        ask_agent("前の回の直しが次の理由で通らなかった。同じブランチで直してコミットを足し、結果のファイルを書き直す:\n- "
                  + "\n- ".join(findings) + "\n\n" + instructions, work / "agent-retry.log")
    if findings:
        raise Problem(f"{fixed} の直しを止めた(ブランチ {branch} に残した): " + " / ".join(findings)[:600])
    verified = git("rev-parse", "HEAD")
    if args.no_merge:
        return "passed", f"{fixed} の直しが関門とレビューを通った(--no-merge。ブランチ {branch} の {verified[:8]})"

    git("fetch", "-q", "origin")
    if git("rev-parse", "origin/develop") != base:
        raise Deferred(f"関門の間に develop が進んだ。{fixed} は翌日やり直す(ブランチ {branch} に残した)")
    summary = str(read_json(result_path, {}).get("summary", ""))
    write_json(state / "pending.json", {  # push の前に書く。途中で止まっても次の回の settle が片付ける
        "sha": verified, "shas": git("rev-list", f"{base}..{verified}").split(), "fixed": fixed, "run_id": run_id,
        "title": f"autofix: {target[1]['verb']} の失敗を直す({fixed})",
        "body": f"{summary}\n\n関門: 守る変更・作品データ・全テスト・記録の再生・作品の指紋・smoke・レビュー(composer)を通過。\n\n"
                "🤖 Generated with [Claude Code](https://claude.com/claude-code)",
    })
    pushed = run(["git", "push", "-q", "origin", f"{verified}:refs/heads/develop"], GIT_TIMEOUT)  # force しない: 進んでいたら断られる
    if pushed.returncode != 0:
        settle(state)  # 届いていなければ公開待ちを消す
        raise Deferred(f"develop へ push できなかった(進んでいた?)。{fixed} は翌日やり直す: {pushed.stderr.strip()[:200]}")
    return publish_main(state)


def command_pending(args: argparse.Namespace) -> int:
    state = Path(args.state)
    failure_dirs = [Path(d) for d in args.failures if Path(d, "records").exists()]
    count = len(unmarked(failure_dirs, read_marks(state))) + (1 if (state / "pending.json").exists() else 0)
    print(count)
    return 0


def main(argv: Optional[list] = None) -> int:
    global BUDGET
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("run", "pending"):
        command = sub.add_parser(name)
        command.add_argument("--failures", action="append", required=True, help="記録の置き場(複数可。無いものは飛ばす)")
        command.add_argument("--state", type=Path, required=True, help="印・公開待ち・各回の作業ファイルの置き場")
    go = sub.choices["run"]
    go.add_argument("--models", type=Path, required=True, help="形が変わらないことを確かめる作品の置き場(読むだけ)")
    go.add_argument("--budget", type=float, default=10500, help="この回の予算[秒]")
    go.add_argument("--no-merge", action="store_true", help="関門とレビューまでで止める(試運転)")
    args = parser.parse_args(argv)
    if args.command == "pending":
        try:
            return command_pending(args)
        except Problem as reason:
            print(reason, file=sys.stderr)
            return 1
    BUDGET = Budget(args.budget)
    try:
        # 作品は写しで測る: 直す前と後の間に本人が作品を保存しても、指紋の差に数えない。
        with tempfile.TemporaryDirectory(prefix="duocad-autofix-models-") as copy:
            args.models = Path(shutil.copytree(args.models, Path(copy) / "models"))
            status, summary = command_run(args)
    except Deferred as reason:
        status, summary = "deferred", str(reason)
    except Problem as reason:
        status, summary = "problem", str(reason)
    except Exception as error:  # noqa: BLE001  どこで落ちても結果の JSON を出す(ops が知らせを決める)
        status, summary = "problem", f"{type(error).__name__}: {error}"
    print(json.dumps({"status": status, "summary": summary}, ensure_ascii=False))
    return 1 if status == "problem" else 0


if __name__ == "__main__":
    raise SystemExit(main())

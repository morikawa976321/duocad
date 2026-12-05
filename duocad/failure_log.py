"""verb がカーネルの都合で失敗したときの入力を、後で再生できる形で残す(方針と見方は docs/FAILURE_LOG.md)。

残すのは文書(操作ログ)・選択・verb・引数・例外・コミット。入力の誤りとして断ったもの(`classify` が None)は残さない。
同じ文書・同じ verb・同じ引数・同じ例外は1件にまとめ、回数と最後に起きた時刻を更新する(プレビューは引数を打つたびに走る)。
文書は中身のハッシュで1回だけ gzip で置く(同じ文書の失敗が何件あっても1つ)。
文書が抱える STEP の本文は文書から抜き、`steps/` に1回だけ置く(同じ STEP を抱えた文書が何件あっても1つ)。

**記録の失敗で verb の失敗を隠さない**: `record` は例外を投げない(書けなければ標準エラーへ1行出して捨てる)。
"""
from __future__ import annotations

import base64
import gzip
import hashlib
import json
import os
import re
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path
from typing import Any, Callable, Iterable, Optional

from . import brep_checks, embedded_step, kernel_worker, selection
from .paths import REPO_ROOT

RECORDS = "records"
DOCUMENTS = "documents"
STEPS = "steps"
#: STEP を `steps/` に分けた文書の名前の末尾(`documents/<digest>` に続く)。STEP を中に持つ文書は `.json.gz` のまま。
#: 名前で分けるので、読むときに置き場の名前へ戻すのはこちらだけ(元の文書の文字列が同じ形を含んでいても取り違えない)。
SPLIT_SUFFIX = ".steps.json.gz"

#: 分けた文書で `embedded_step.ARG` の値の代わりに置く、`steps/` の中のファイル名。ファイルの中身は値の base64 を解いた
#: gzip のバイト列そのもので、名前はその sha256。
_STEP_REFERENCE = re.compile(r'"steps/([0-9a-f]{64})\.step\.gz"')
_GZIP_MAGIC = b"\x1f\x8b"

#: 起きた場所(例外を投げた duocad の一番内側のフレーム)がこの名前で始まるモジュールの ValueError は、カーネルの失敗とみなす。
#: それ以外(verbs/・catalog・selection など)の ValueError は入力の検査で断ったものとして残さない。
_KERNEL_MODULES = ("kernel", "brep_", "worker_process")

_LOCK = threading.Lock()
_COMMIT: Optional[str] = None


def classify(error: BaseException) -> Optional[str]:
    """残す種別。`invariant`(verb の検査が誤った形を見つけた)・`kernel`(OCCT・子プロセスが失敗した)・`timeout`・
    `crash`(ValueError 以外の例外)。入力の誤りとして断ったもの・取り消しは None。"""
    if isinstance(error, kernel_worker.TimedOut):
        return "timeout"
    if isinstance(error, brep_checks.KernelFailure):
        return "invariant"
    if "取り消" in str(error):
        return None
    if isinstance(error, kernel_worker.Refused):
        return "kernel"
    if isinstance(error, (brep_checks.Unchanged, selection.SelectionEmpty, selection.SelectionAmbiguous, LookupError)):
        return None
    if not isinstance(error, ValueError):
        return "crash"
    frame = _innermost(error)
    return "kernel" if frame is not None and ".".join(frame[0].with_suffix("").parts).startswith(_KERNEL_MODULES) else None


def _innermost(error: BaseException) -> Optional[tuple]:
    """例外を投げた duocad の一番内側のフレーム `(duocad/ からの相対パス, 行, 関数名)`。"""
    root = (REPO_ROOT / "duocad").resolve()
    found = None
    for frame in traceback.extract_tb(error.__traceback__):
        try:
            relative = Path(frame.filename).resolve().relative_to(root)
        except ValueError:
            continue
        found = (relative, frame.lineno, frame.name)
    return found


def _site(error: BaseException) -> Optional[str]:
    """`duocad/<path>:<行> <関数>`。集計で同じ失敗をまとめる手がかり。"""
    frame = _innermost(error)
    return None if frame is None else f"duocad/{frame[0].as_posix()}:{frame[1]} {frame[2]}"


def _commit() -> Optional[str]:
    global _COMMIT
    if _COMMIT is None:
        try:
            _COMMIT = subprocess.run(
                ["git", "rev-parse", "HEAD"], cwd=REPO_ROOT, capture_output=True, text=True, timeout=5, check=True
            ).stdout.strip()
        except Exception:  # noqa: BLE001  git が無い・リポジトリでない環境でも記録は続ける
            _COMMIT = ""
    return _COMMIT or None


def _json_text(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=repr)


def record(directory: Optional[Path], *, phase: str, verb: str, args: Optional[dict], document: Any, error: BaseException) -> Optional[Path]:
    """失敗を1件残し、記録のファイルを返す(残さなかったら None)。`phase` は `apply` か `preview`。"""
    if directory is None:
        return None
    kind = classify(error)
    if kind is None:
        return None
    try:
        return _write(Path(directory), phase=phase, verb=verb, args=dict(args or {}), document=document, error=error, kind=kind)
    except Exception as failure:  # noqa: BLE001  記録の失敗で verb の失敗を隠さない
        print(f"failure_log: 記録できなかった({type(failure).__name__}: {failure})", file=sys.stderr)
        return None


def _write(directory: Path, *, phase: str, verb: str, args: dict, document: Any, error: BaseException, kind: str) -> Path:
    text = document.log.to_json()
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    items = selection.get_selection(document).to_dict()["items"]
    message = str(error)
    key = hashlib.sha256(
        _json_text([digest, items, verb, args, type(error).__name__, message]).encode("utf-8")
    ).hexdigest()[:16]
    now = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    with _LOCK:
        documents = directory / DOCUMENTS
        documents.mkdir(parents=True, exist_ok=True)
        whole, split = documents / f"{digest}.json.gz", documents / f"{digest}{SPLIT_SUFFIX}"
        if not (whole.exists() or split.exists()):
            kept, steps = _without_steps(text, document.log.entries)
            # STEP を先に置く: 途中で止まっても、文書が指す STEP が無い状態にはならない(どこからも指されない STEP が残るだけ)。
            for name, data in steps.items():
                _place_step(directory / STEPS / f"{name}.step.gz", data)
            stored = split if steps else whole
            temporary = _temporary(stored)
            with gzip.open(temporary, "wt", encoding="utf-8") as handle:
                handle.write(kept)
            temporary.replace(stored)
        records = directory / RECORDS
        records.mkdir(parents=True, exist_ok=True)
        target = records / f"{key}.json"
        if target.exists():
            entry = json.loads(target.read_text(encoding="utf-8"))
            entry["count"] = int(entry.get("count", 1)) + 1
            entry["last_seen"] = now
            if phase not in entry.get("phases", []):
                entry.setdefault("phases", []).append(phase)
        else:
            entry = {
                "key": key,
                "kind": kind,
                "verb": verb,
                "args": args,
                "selection": items,
                "phases": [phase],
                "error_type": type(error).__name__,
                "message": message,
                "site": _site(error),
                "traceback": "".join(traceback.format_exception(type(error), error, error.__traceback__)),
                "document": digest,
                "commit": _commit(),
                "first_seen": now,
                "last_seen": now,
                "count": 1,
            }
        temporary = _temporary(target)
        temporary.write_text(json.dumps(entry, ensure_ascii=False, indent=2, default=repr), encoding="utf-8")
        temporary.replace(target)
    return target


def _without_steps(text: str, operations: Iterable) -> tuple:
    """(STEP の本文を `steps/` のファイル名に置き換えた文書, {名前: そのファイルに書くバイト列})。

    置き換えは文書の文字列の上で行う(`to_json` の書式に頼らない)。置き場の名前と同じ形の文字列を元から含む文書と、
    読み戻して元と1字でも違う文書は、置き換えずに返す。
    """
    if _STEP_REFERENCE.search(text):
        return text, {}
    steps: dict = {}
    kept = text
    for operation in operations:
        packed = operation.args.get(embedded_step.ARG)
        if not isinstance(packed, str):
            continue
        try:
            data = base64.b64decode(packed, validate=True)
        except ValueError:  # binascii.Error も、ASCII でない文字の ValueError もここ
            continue
        if not data.startswith(_GZIP_MAGIC):
            continue
        name = hashlib.sha256(data).hexdigest()
        if name not in steps:
            steps[name] = data
            kept = kept.replace(f'"{packed}"', f'"steps/{name}.step.gz"')
    if steps and _with_steps(kept, steps.__getitem__) != text:
        return text, {}
    return kept, steps


def _place_step(target: Path, data: bytes) -> None:
    if target.exists():
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = _temporary(target)
    temporary.write_bytes(data)
    try:
        temporary.replace(target)
    except PermissionError:
        # Windows では、別のプロセスが同じ名前へ同時に置き換えると片方が断られる(4プロセスで120回中6回、実測)。
        # 中身は名前で決まるので、先に置かれた方を使う。
        temporary.unlink(missing_ok=True)
        if not target.exists():
            raise


def _with_steps(text: str, read: Callable[[str], bytes]) -> str:
    """`_without_steps` の逆。`read` は名前からファイルのバイト列を返す。"""
    return _STEP_REFERENCE.sub(lambda found: '"' + base64.b64encode(read(found.group(1))).decode("ascii") + '"', text)


def _temporary(target: Path) -> Path:
    """書き換え中の一時ファイル。プロセスとスレッドごとに名前を分ける(同じ置き場を2つのサーバが使っても書き込みが衝突しない。
    回数の更新はプロセスをまたいで失われうるが、記録そのものは残る)。"""
    return target.with_name(f"{target.name}.{os.getpid()}.{threading.get_ident()}.tmp")


def load_records(directory: Path) -> list:
    """残した失敗を全部読む(壊れたファイルは飛ばす)。"""
    found = []
    for path in sorted((Path(directory) / RECORDS).glob("*.json")):
        try:
            found.append(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            continue
    return found


def document_text(directory: Path, digest: str) -> str:
    """失敗した時点の文書(記録したときの `to_json` と同じ文字列。STEP を分けた文書は `steps/` から本文を戻す)。"""
    directory = Path(directory)
    split = directory / DOCUMENTS / f"{digest}{SPLIT_SUFFIX}"
    if not split.exists():
        with gzip.open(directory / DOCUMENTS / f"{digest}.json.gz", "rt", encoding="utf-8") as handle:
            return handle.read()
    with gzip.open(split, "rt", encoding="utf-8") as handle:
        text = handle.read()
    return _with_steps(text, lambda name: (directory / STEPS / f"{name}.step.gz").read_bytes())

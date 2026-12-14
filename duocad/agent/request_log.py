"""アプリ内AIの依頼を1件1行で残す(JSON Lines)。時間切れのあとで、何往復して何を呼んだかを調べるため(項目は docs/AI_INTEGRATION.md)。

発話・返答・ツールの引数と結果・エラーの本文は残さない(HTTP の応答本文は依頼の中身を含みうる)。

**記録の失敗で依頼を止めない**: `record` は例外を投げない(書けなければ標準エラーへ1行出して捨てる)。
"""
from __future__ import annotations

import json
import sys
import threading
import time
from pathlib import Path
from typing import Any, Optional

FILE_NAME = "ai_requests.jsonl"

#: ツール名はモデルが書いた文字列なので、壊れた名前に本文が紛れても長くは残さない。
NAME_MAX_CHARS = 64

_LOCK = threading.Lock()


def record(
    directory: Optional[Path],
    *,
    started: float,
    seconds: float,
    provider: str,
    model: str,
    status: str = "",
    run: Any = None,
    error_type: Optional[str] = None,
) -> None:
    """依頼1件を `directory` の `FILE_NAME` へ足す。`run` は `AgentRun`。結果の無い終わり方は `status` で名乗る。`directory` が None なら何もしない。"""
    if directory is None:
        return
    try:
        line = {
            "time": time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(started)),
            "provider": provider,
            "model": model,
            "status": status if run is None else run.status,
            # 例外で落ちた依頼は `AgentRun` が無く、往復数を数えられない。
            "turns": (0 if status == "not_started" else None) if run is None else run.turns,
            "seconds": round(seconds, 1),
            "tools": [] if run is None else [_tool(outcome) for outcome in run.tool_calls],
            "usage": {} if run is None else run.usage,
        }
        if error_type is not None:
            line["error_type"] = error_type
        text = json.dumps(line, ensure_ascii=False, allow_nan=False) + "\n"
        with _LOCK:
            Path(directory).mkdir(parents=True, exist_ok=True)
            with open(Path(directory) / FILE_NAME, "a", encoding="utf-8") as handle:
                handle.write(text)
    except Exception as failure:  # noqa: BLE001
        print(f"request_log: 記録できなかった({type(failure).__name__}: {failure})", file=sys.stderr)


def _tool(outcome: Any) -> dict:
    """呼んだツール1件の名前と成否。失敗は封筒の `code` だけ(`message` は引数の値を含みうる)。"""
    entry = {"name": str(outcome.name)[:NAME_MAX_CHARS], "ok": outcome.ok}
    if not outcome.ok:
        error = outcome.result.get("error") if isinstance(outcome.result, dict) else None
        entry["code"] = error.get("code") if isinstance(error, dict) else None
    return entry

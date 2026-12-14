"""アプリ内AIの依頼の記録(`duocad/agent/request_log.py`): 終わり方ごとに1行残り、本文と引数は入らない。

落ちたら、時間切れのあとで何往復して何をしたかを調べられないか、公開したくない本文が手元のファイルに溜まっている。
"""
from __future__ import annotations

import asyncio
import json
import threading

import pytest

from duocad.agent import Limits, ProviderError
from duocad.agent.providers import ProviderReply, ProviderTimeout, ToolCall
from duocad.mcp_server import DocumentTools, parse_args
from duocad.net import ws
from duocad.server import Server, Session
from agent_support import RecordedProvider, spoke, tool_use

PROMPT = "秘密の依頼文"
ANSWER = "秘密の返答"
ARGUMENT = "秘密の引数"


def said(text: str, stop: str) -> ProviderReply:
    return ProviderReply(text=text, stop_reason=stop, stop=stop, usage={"input_tokens": 100, "output_tokens": 7})


def looked(name: str = "describe_document", arguments: dict | None = None) -> ProviderReply:
    return ProviderReply(
        tool_calls=(ToolCall("c1", name, arguments or {}),),
        stop_reason="tool_use",
        stop="tool_use",
        usage={"input_tokens": 100, "output_tokens": 7},
    )


def ask(monkeypatch, session: Session, log_dir, provider, *, limits: Limits | None = None, cancel: bool = False) -> list[dict]:
    """依頼を1件送り、終わるまで待って、記録の行を返す。"""
    monkeypatch.setattr("duocad.server.build_provider", lambda *a, **k: provider)
    if limits is not None:
        monkeypatch.setitem(ws.AI_LIMITS, "openai_compat", limits)

    async def scenario():
        server = Server(session, ai_log_dir=log_dir)
        server.bind_loop(asyncio.get_running_loop())
        server.bind_agent_tools(DocumentTools(session))

        class Screen:
            async def send(self, raw):
                pass

        screen = Screen()
        await server._dispatch(screen, json.dumps({"cmd": "ai_send", "message": PROMPT}))
        if cancel:
            server._ai_cancel()
        async with asyncio.timeout(10):
            while server._pending_ai_runs or server._pending_pushes:
                await asyncio.gather(*server._pending_ai_runs, *server._pending_pushes, return_exceptions=True)
                await asyncio.sleep(0)

    asyncio.run(scenario())
    path = log_dir / "ai_requests.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []


ENDINGS = {
    "completed": (lambda: [said(ANSWER, "end_turn")], None),
    "empty_reply": (lambda: [said("", "end_turn")], None),
    "max_turns": (lambda: [looked(), looked()], Limits(max_turns=2)),
    "timeout": (lambda: [looked()], Limits(max_total_seconds=0.0)),
    "max_tokens": (lambda: [said(ANSWER, "max_tokens")], None),
    "refusal": (lambda: [said(ANSWER, "refusal")], None),
    "stopped": (lambda: [said(ANSWER, "pause_turn")], None),
    "provider_error": (lambda: [looked(), ProviderError(f"HTTP 500 {PROMPT}")], None),
    "context_overflow": (lambda: [ws_overflow()], None),
}


def ws_overflow():
    from duocad.agent.providers import ProviderContextOverflow

    return ProviderContextOverflow(f"exceeds {PROMPT}")


@pytest.mark.parametrize("status", ENDINGS)
def test_every_ending_leaves_one_line(monkeypatch, tmp_path, box_session: Session, status: str):
    replies, limits = ENDINGS[status]
    [line] = ask(monkeypatch, box_session, tmp_path / "logs", RecordedProvider(replies()), limits=limits)

    assert line["status"] == status
    assert line["provider"] == "openai_compat" and line["model"] == "recorded"
    assert isinstance(line["turns"], int) and line["seconds"] >= 0
    assert set(line) == {"time", "provider", "model", "status", "turns", "seconds", "tools", "usage"}


def test_a_cancelled_request_leaves_one_line(monkeypatch, tmp_path, box_session: Session):
    release = threading.Event()

    class Waiting(RecordedProvider):
        def complete(self, **request):
            release.wait(10)
            raise ProviderError("切断")

        def abort(self):
            release.set()

    [line] = ask(monkeypatch, box_session, tmp_path / "logs", Waiting([]), cancel=True)

    assert line["status"] == "cancelled"


def test_a_request_that_crashed_leaves_one_line_without_the_message(monkeypatch, tmp_path, box_session: Session):
    [line] = ask(monkeypatch, box_session, tmp_path / "logs", RecordedProvider([RuntimeError(PROMPT)]))

    assert line["status"] == "crashed" and line["error_type"] == "RuntimeError"
    assert PROMPT not in json.dumps(line, ensure_ascii=False)


def test_a_request_that_never_started_leaves_one_line(monkeypatch, tmp_path, box_session: Session):
    def no_provider(*a, **k):
        raise ProviderError("APIキーが未設定")

    monkeypatch.setattr("duocad.server.build_provider", no_provider)

    async def scenario():
        server = Server(box_session, ai_log_dir=tmp_path / "logs")
        server.bind_loop(asyncio.get_running_loop())
        server.bind_agent_tools(DocumentTools(box_session))

        class Screen:
            async def send(self, raw):
                pass

        await server._dispatch(Screen(), json.dumps({"cmd": "ai_send", "message": PROMPT}))

    asyncio.run(scenario())
    [line] = [json.loads(text) for text in (tmp_path / "logs" / "ai_requests.jsonl").read_text(encoding="utf-8").splitlines()]
    assert line["status"] == "not_started" and line["turns"] == 0


def test_the_line_names_the_tools_and_the_usage_but_no_text(monkeypatch, tmp_path, box_session: Session):
    """落ちたら、発話・返答・引数・結果・エラーの本文が記録に混ざる。"""
    provider = RecordedProvider([
        looked("describe_document"),
        looked("set_visible", {"body_id": ARGUMENT, "visible": True}),
        said(ANSWER, "end_turn"),
    ])
    [line] = ask(monkeypatch, box_session, tmp_path / "logs", provider)

    assert line["tools"] == [{"name": "describe_document", "ok": True}, {"name": "set_visible", "ok": False, "code": line["tools"][1]["code"]}]
    assert line["tools"][1]["code"]
    assert line["turns"] == 3
    assert line["usage"] == {"input_tokens": 300, "output_tokens": 21}
    text = json.dumps(line, ensure_ascii=False)
    for secret in (PROMPT, ANSWER, ARGUMENT, "box"):
        assert secret not in text


def test_a_log_that_cannot_be_written_does_not_stop_the_request(monkeypatch, tmp_path, box_session: Session, capsys):
    blocked = tmp_path / "file-not-directory"
    blocked.write_text("x", encoding="utf-8")
    provider = RecordedProvider([spoke(ANSWER)])

    assert ask(monkeypatch, box_session, blocked, provider) == []

    assert not provider.replies, "依頼が走っていない"
    assert "request_log" in capsys.readouterr().err


def test_the_log_goes_beside_the_data_it_belongs_to(tmp_path):
    """落ちたら、検査用のサーバの記録が本人の記録に混ざる(または安定版の記録がリポジトリに落ちる)。"""
    assert parse_args(["--data-dir", str(tmp_path / "data")]).ai_log_dir == tmp_path / "data" / "logs"
    assert parse_args(["--models-dir", str(tmp_path / "work" / "models")]).ai_log_dir == tmp_path / "work" / "logs"
    assert parse_args([]).ai_log_dir.name == "logs"

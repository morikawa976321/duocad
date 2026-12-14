"""外部 MCP のクライアントが知らないうちに選び直された選択へ、操作を掛けない契約。"""
from __future__ import annotations

import asyncio

import pytest

from duocad import selection
from duocad.mcp_server import DocumentTools, McpServer
from duocad.net.tools_on_loop import ToolsOnLoop
from duocad.server import Session
from mcp_support import call, call_error

ALL_EDGES = {"kind": "edge", "where": []}


def pick(session: Session, kind: str = "edge", index: int = 1) -> None:
    """人が画面で選び直す(MCP を通らない)。"""
    session.set_selection(refs=[{"body": "box", "kind": kind, "index": index}])


@pytest.fixture()
def server(box_session: Session) -> McpServer:
    return McpServer(DocumentTools(box_session))


@pytest.mark.parametrize(
    ("name", "arguments"),
    [
        ("fillet", {"radius": 1}),
        ("shell_body", {"thickness": 1}),
        ("delete", {}),
        ("sketch_create", {}),
        ("measure", {}),
        ("check_interference", {}),
        ("modify_selection", {"add": [{"body": "box", "kind": "edge", "index": 2}]}),
        ("toggle_selection", {"refs": [{"body": "box", "kind": "edge", "index": 2}]}),
    ],
)
def test_what_reads_the_selection_is_refused_after_someone_reselected(
    server: McpServer, box_session: Session, name: str, arguments: dict
):
    """落ちたら、クライアントが選んだ後に人が選び直すと、選び直した側へ黙って掛かる。"""
    call(server, "set_selection", {"predicate": ALL_EDGES})
    pick(box_session, "face")
    before = (selection.fingerprint(box_session.document), len(box_session.document.log.entries))

    error = call_error(server, name, arguments)

    assert error["code"] == "selection_changed"
    assert (selection.fingerprint(box_session.document), len(box_session.document.log.entries)) == before


def test_reading_the_selection_again_lets_the_operation_through(server: McpServer, box_session: Session):
    """落ちたら、「画面で人が選んで AI に適用させる」が、読み直しても通らない。"""
    call(server, "set_selection", {"predicate": ALL_EDGES})
    pick(box_session)
    assert call_error(server, "fillet", {"radius": 1})["code"] == "selection_changed"

    assert call(server, "get_selection")["selection"]["count"] == 1
    call(server, "fillet", {"radius": 1})


def test_calls_that_do_not_read_the_selection_neither_stop_nor_forgive(server: McpServer, box_session: Session):
    """落ちたら、選び直しの後の無関係な呼び出しが止まるか、その呼び出しで選び直しが「見た」扱いになる。"""
    call(server, "set_selection", {"predicate": ALL_EDGES})
    pick(box_session)

    call(server, "describe_document")
    call(server, "sketch_create", {"base_plane": "XZ"})  # 形の操作は選択を空にする
    pick(box_session)

    assert call_error(server, "fillet", {"radius": 1})["code"] == "selection_changed"


def test_a_failed_selection_call_does_not_count_as_having_seen(server: McpServer, box_session: Session):
    """落ちたら、述語の書き損じ1回で、見ていない選び直しへ次の操作が掛かる。"""
    call(server, "set_selection", {"predicate": ALL_EDGES})
    pick(box_session)
    call_error(server, "set_selection", {"predicate": {"kind": "edge", "where": [{"op": "no_such_op"}]}})

    assert call_error(server, "fillet", {"radius": 1})["code"] == "selection_changed"


def test_the_client_is_not_stopped_by_its_own_operations(server: McpServer):
    """落ちたら、verb が選択を空にしたことを他人の選び直しと取り違える。"""
    call(server, "set_selection", {"predicate": ALL_EDGES})
    call(server, "fillet", {"radius": 1})

    assert call_error(server, "fillet", {"radius": 1})["code"] == "selection_empty"


def test_a_client_that_never_looked_at_the_selection_is_not_checked(server: McpServer, box_session: Session):
    """落ちたら、人が選んで AI に適用させるだけの依頼に、読み取りの往復が要る。"""
    call(server, "describe_document")
    pick(box_session)

    call(server, "fillet", {"radius": 1})


def test_a_script_is_held_to_the_same_check(server: McpServer, box_session: Session):
    """落ちたら、`run_script` 経由で選び直した側へ掛かる(または自分で選び直すスクリプトまで止まる)。"""
    call(server, "set_selection", {"predicate": ALL_EDGES})
    pick(box_session)

    error = call_error(server, "run_script", {"code": "sketch_create(base_plane='XZ')\nfillet(radius=1)"})
    assert error["code"] == "script_error" and "selection_changed" in error["message"]
    assert box_session.document.log.entries == [] and box_session.document.sketches == []

    pick(box_session)
    call(server, "run_script", {"code": f"set_selection(predicate={ALL_EDGES!r})\nfillet(radius=1)"})
    assert len(box_session.document.log.entries) == 1


def test_what_a_script_selected_counts_as_seen(server: McpServer):
    """落ちたら、スクリプトで選んだ直後の操作が、他人の選び直しと取り違えられて止まる。"""
    call(server, "run_script", {"code": f"set_selection(predicate={ALL_EDGES!r})"})

    call(server, "fillet", {"radius": 1})


def test_switching_documents_forgets_what_was_seen(server: McpServer, box_session: Session):
    """落ちたら、切り替えを確かめた後も、前の文書の選択を根拠に止まる。"""
    box_session.new_document()
    call(server, "describe_document")
    sketch_id = call(server, "sketch_create", {"base_plane": "XY"})["sketch_id"]
    call(server, "add_circle", {"sketch_id": sketch_id, "center": [0, 0], "diameter": 8})
    call(server, "set_selection", {"refs": [{"sketch": sketch_id, "index": 1}]})
    box_session.new_document()

    call(server, "describe_document")

    assert call(server, "measure")["count"] == 0


def test_the_http_wrapper_passes_the_check_through(box_session: Session):
    """落ちたら、HTTP の MCP だけ照合が抜ける(または呼び出しが引数違いで全部落ちる)。"""

    async def scenario() -> dict:
        server = McpServer(ToolsOnLoop(DocumentTools(box_session), asyncio.get_running_loop()))
        call(server, "set_selection", {"predicate": ALL_EDGES})
        pick(box_session)
        return call_error(server, "fillet", {"radius": 1})

    assert asyncio.run(scenario())["code"] == "selection_changed"


def test_the_screen_and_the_app_ai_are_not_checked(box_session: Session):
    """落ちたら、MCP のための照合が画面の操作やアプリ内AIの実行に漏れている。"""
    tools = DocumentTools(box_session)
    server = McpServer(tools)
    call(server, "set_selection", {"predicate": ALL_EDGES})
    pick(box_session)

    tools.call("fillet", {"radius": 1})
    pick(box_session)
    box_session.fillet(0.5)

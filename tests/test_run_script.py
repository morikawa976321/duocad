"""`run_script`(`DocumentTools.run_script`): 計算と反映を1回にまとめ、全部成功か全部取り消し。MCP とアプリ内AIの両方から呼ぶ。"""
from __future__ import annotations

import pytest

from duocad.agent import AgentLoop
from duocad.mcp_server import DocumentTools, McpServer, ToolError
from duocad.server import Session
from agent_support import RecordedProvider, spoke, tool_use
from mcp_support import call, call_error, request


def tools() -> DocumentTools:
    return DocumentTools(Session(0.2))


def run_script(surface: DocumentTools, code: str, **options) -> dict:
    return surface.call("run_script", {"code": code}, **options)


def failure(surface: DocumentTools, code: str, **options) -> ToolError:
    with pytest.raises(ToolError) as error:
        run_script(surface, code, **options)
    return error.value


def logged(surface: DocumentTools) -> list[str]:
    return [operation.verb for operation in surface.session.document.log.entries]


RING = """
sid = sketch_create(base_plane='XY')['sketch_id']
for i in range(6):
    add_circle(sketch_id=sid, center=[10 * cosd(60 * i), 10 * sind(60 * i)], diameter=2)
print(len(describe_document(sketch_id=sid)['entities']['circle']['rows']))
sid
"""


def test_a_script_computes_and_adds_in_one_call_and_each_added_operation_is_undone_one_at_a_time():
    surface = tools()
    result = run_script(surface, RING)

    assert result["ok"] is True and result["output"] == "6\n" and result["value"] == "s1"
    assert result["calls"] == {"sketch_create": 1, "add_circle": 6, "describe_document": 1}
    assert logged(surface) == ["sketch_create"] + ["add_circle"] * 6
    surface.call("undo", {})
    assert logged(surface) == ["sketch_create"] + ["add_circle"] * 5


def test_a_failing_call_undoes_everything_the_script_added_and_names_the_line():
    surface = tools()
    surface.call("sketch_create", {"base_plane": "XZ"})
    code = "sid = sketch_create(base_plane='XY')['sketch_id']\nadd_circle(sketch_id=sid, center=[0, 0], diameter=2)\nadd_circle(sketch_id=sid, bogus=1)\n"

    error = failure(surface, code)

    assert error.code == "script_error" and "3 行目" in error.message and "invalid_argument" in error.message
    assert error.extra["rolled_back"] == 2 and "全部取り消した" in error.message
    assert logged(surface) == ["sketch_create"] and len(surface.session.document.sketches) == 1


def test_a_failed_script_leaves_no_redo_tail():
    """落ちたら、失敗したスクリプトの途中の操作が `redo` で戻せてしまう。"""
    surface = tools()
    surface.call("sketch_create", {"base_plane": "XY"})
    surface.call("undo", {})
    failure(surface, "sketch_create(base_plane='XY')\nraise ValueError('x')")
    assert logged(surface) == [] and surface.session.document.log.redo_count == 0


def test_a_script_that_fails_before_changing_anything_keeps_the_redo_tail():
    surface = tools()
    surface.call("sketch_create", {"base_plane": "XY"})
    surface.call("undo", {})
    failure(surface, "x = (")
    assert surface.session.document.log.redo_count == 1


def test_an_error_the_script_catches_does_not_undo_anything():
    surface = tools()
    code = "sketch_create(base_plane='XY')\ntry:\n    add_circle(sketch_id='nope', center=[0, 0], diameter=1)\nexcept Exception as e:\n    print('caught')\n"
    assert run_script(surface, code)["output"] == "caught\n"
    assert logged(surface) == ["sketch_create"]


@pytest.mark.parametrize("name", ["run_script", "undo", "redo"])
def test_the_tools_that_would_break_the_rollback_cannot_be_called_from_a_script(name):
    surface = tools()
    error = failure(surface, f"sketch_create(base_plane='XY')\n{name}()")
    assert error.code == "script_error" and "NameError" in error.message
    assert logged(surface) == []


def test_a_script_cannot_reach_outside_its_allowlist():
    error = failure(tools(), "import os\nos.remove('x')")
    assert error.code == "script_error" and "1 行目" in error.message


def test_a_verb_result_drops_the_log_bookkeeping_but_describe_document_keeps_its_own_keys():
    surface = tools()
    code = "r = sketch_create(base_plane='XY')\nprint(sorted(r))\nprint('bodies' in describe_document())"
    output = run_script(surface, code)["output"]
    assert "seq" not in output and "changed_bodies" not in output and "sketch_id" in output
    assert output.endswith("True\n")


def test_a_value_too_big_for_a_reply_is_cut_and_says_so():
    result = run_script(tools(), "list(range(5000))")
    assert isinstance(result["value"], str) and "省略" in result["value"]


def test_an_inner_check_stops_the_whole_script_and_undoes_what_ran_before_it():
    surface = tools()
    seen = []

    def check(name, arguments):
        seen.append(name)
        return "diameter の値を人が指示していない。" if name == "add_circle" else None

    error = failure(surface, RING, inner_check=check)

    assert error.code == "dimension_not_given" and error.extra["rolled_back"] == 1
    assert seen == ["sketch_create", "add_circle"]
    assert logged(surface) == [] and surface.session.document.log.redo_count == 0


def test_an_inner_check_is_not_applied_to_another_tool():
    """`inner_check` は `run_script` だけが受ける(他のツールに渡しても無視される)。"""
    assert tools().call("describe_document", {}, inner_check=lambda *_: "x")["body_count"] == 0


def test_the_script_runs_through_the_same_gate_so_a_closed_document_refuses_its_verbs():
    session = Session(0.2)
    session.close_document()
    error = failure(DocumentTools(session), "sketch_create(base_plane='XY')")
    assert error.code == "script_error" and "文書を開いていない" in error.message


# ---------------------------------------------------------------------- MCP
def test_run_script_is_listed_and_runs_through_mcp():
    server = McpServer(tools())
    listed = {tool["name"]: tool for tool in request(server, "tools/list")["result"]["tools"]}
    assert listed["run_script"]["inputSchema"]["required"] == ["code"]
    assert call(server, "run_script", {"code": RING})["calls"]["add_circle"] == 6


def test_a_failed_script_is_a_structured_error_over_mcp():
    server = McpServer(tools())
    error = call_error(server, "run_script", {"code": "sketch_create(base_plane='XY')\n1 / 0"})
    assert error["code"] == "script_error" and error["rolled_back"] == 1 and "2 行目" in error["message"]


# ---------------------------------------------------------------------- アプリ内AI
def test_the_dimension_guard_reaches_the_calls_inside_a_script():
    """落ちたら、寸法を言わない依頼がスクリプトの中で素通しになる(実測: 止めた割合が 12/12 から 6/12 に落ちた)。"""
    surface = tools()
    code = "sid = sketch_create(base_plane='XY')['sketch_id']\nfor i in range(3):\n    add_circle(sketch_id=sid, center=[10 * i, 0], diameter=4)\n"
    provider = RecordedProvider([tool_use("run_script", {"code": code}, "c0"), spoke("寸法を教えてください")])

    run = AgentLoop(surface, provider).run("円を何個か並べて")

    assert run.tool_calls[0].ok is False
    assert run.tool_calls[0].result["error"]["code"] == "dimension_not_given"
    assert "diameter" in run.tool_calls[0].result["error"]["message"]
    assert logged(surface) == []


def test_a_script_passes_the_guard_when_the_person_gave_the_quantity():
    surface = tools()
    code = "sid = sketch_create(base_plane='XY')['sketch_id']\nadd_circle(sketch_id=sid, center=[0, 0], diameter=4)\n"
    provider = RecordedProvider([tool_use("run_script", {"code": code}, "c0"), spoke("描きました")])

    run = AgentLoop(surface, provider).run("直径4mmの円を描いて")

    assert run.tool_calls[0].ok is True
    assert logged(surface) == ["sketch_create", "add_circle"]


def test_the_guard_inside_a_script_can_read_the_document_through_the_loop_wrapper_without_deadlock():
    """本番の道筋: エージェントは別スレッド、道具は `ToolsOnLoop` 越し。スクリプトはループ上で走り、その中の検査がまた道具を呼ぶ。
    落ちたら(固まったら)、アプリ内AIで `run_script` を呼んだ時点で画面ごと止まる。"""
    import asyncio

    from duocad.server import ToolsOnLoop

    surface = tools()
    code = "sid = sketch_create(base_plane='XY')['sketch_id']\nadd_circle(sketch_id=sid, center=[0, 0], diameter=4)\n"
    provider = RecordedProvider([tool_use("run_script", {"code": code}, "c0"), spoke("描きました")])

    async def scenario():
        loop = asyncio.get_running_loop()
        agent = AgentLoop(ToolsOnLoop(surface, loop), provider)
        return await asyncio.wait_for(loop.run_in_executor(None, agent.run, "直径4mmの円を描いて"), 60)

    run = asyncio.run(scenario())

    assert run.tool_calls[0].ok is True
    assert logged(surface) == ["sketch_create", "add_circle"]

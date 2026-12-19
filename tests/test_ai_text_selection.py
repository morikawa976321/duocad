"""AI へ渡す本文で、大きな選択をまとめ書きにする(`wire.ai_text`。issue #346)。展開すれば、選んだ順の1件ずつの項目に戻る。"""
from __future__ import annotations

import json

from duocad import selection
from duocad.mcp_server import DocumentTools, McpServer
from duocad.net import wire
from mcp_support import call
from session_support import session_with_box

ABOVE = wire.SELECTION_GROUP_ABOVE


def edge(body: str, index: int) -> dict:
    return {"body": body, "kind": "edge", "index": index}


def read(items: list) -> dict:
    return json.loads(wire.ai_text({"selection": {"items": items, "count": len(items)}}))["selection"]


def test_a_large_selection_is_grouped_and_expands_back_to_the_same_items_in_order():
    """落ちたら、まとめた本文を展開すると元の選択とずれる(AI が別の項目・別の順で読む)か、まとめ方が変わっている。"""
    items = (
        [edge("A", index) for index in range(1, ABOVE)]
        + [{"body": "A", "kind": "face", "index": 3}, {"body": "A", "kind": "face", "index": 1}]
        + [edge("B", 4), edge("B", 2)]
        + [{"body": "A", "kind": "body", "index": None}]
        + [edge("A", 7), {"datum": "X"}, edge("A", 9), edge("A", 8)]
        + [{"sketch": "s", "entity": "e1", "point": None}, {"sketch": "s", "entity": "e2", "point": None}]
        + [{"sketch": "s", "entity": "e3", "point": "x0"}]
        + [{"sketch": "s", "index": 2}, {"sketch": "s", "index": 1}]
        + [{"body": "A", "kind": "vertex", "index": 5}]
    )
    got = read(items)
    assert got["count"] == len(items)
    assert got["items"] == [
        {"body": "A", "edges": list(range(1, ABOVE))},
        {"body": "A", "faces": [3, 1]},
        {"body": "B", "edges": [4, 2]},
        {"body": "A", "kind": "body", "index": None},
        edge("A", 7),
        {"datum": "X"},
        {"body": "A", "edges": [9, 8]},
        {"sketch": "s", "entities": ["e1", "e2"]},
        {"sketch": "s", "entity": "e3", "point": "x0"},
        {"sketch": "s", "regions": [2, 1]},
        {"body": "A", "kind": "vertex", "index": 5},
    ]
    assert selection.expand_grouped_refs(got["items"]) == items


def test_up_to_the_threshold_the_items_stay_one_by_one():
    """落ちたら、少ない選択までまとめている(辺ごとに値を変える依頼で、モデルが何番目かを数え違える形になる)。"""
    items = [edge("A", index) for index in range(1, ABOVE + 1)]
    assert read(items)["items"] == items


def test_mcp_returns_the_grouped_text_but_a_script_and_the_session_keep_one_item_each(monkeypatch):
    """落ちたら、まとめ書きが MCP の本文に届いていないか、AI の本文の外(スクリプト・画面へ配る選択)まで形が変わっている。"""
    monkeypatch.setattr(wire, "SELECTION_GROUP_ABOVE", 5)
    session = session_with_box()
    server = McpServer(DocumentTools(session))
    body = session.document.bodies[0].id
    each = [edge(body, index) for index in range(1, 13)]

    selected = call(server, "set_selection", {"predicate": {"kind": "edge", "body": body, "where": []}})["selection"]

    assert selected == {"items": [{"body": body, "edges": list(range(1, 13))}], "count": 12}
    assert session.get_selection()["items"] == each
    script = "print(get_selection()['selection']['items'] == " + repr(each) + ")"
    assert server.tools.call("run_script", {"code": script})["output"].strip() == "True"

"""まとめ書きの参照(`{"body": B, "edges": [...]}` など)の契約。展開した結果は、同じものを1件ずつ書いた順に並べたのと同じ。"""
from __future__ import annotations

import pytest

from duocad import selection
from duocad.document import Document
from duocad.mcp_server import DocumentTools, McpServer
from duocad.sketch import add_circle, sketch_create
from mcp_support import call
from session_support import session_with_box


def edge(index: int) -> dict:
    return {"body": "box", "kind": "edge", "index": index}


@pytest.fixture()
def two_circles():
    """離れた2つの円を持つスケッチ(領域2・図形2)。"""
    document = Document()
    sketch_id = sketch_create(document, "XY")
    first = add_circle(document, sketch_id, (0.0, 0.0), 10.0)
    second = add_circle(document, sketch_id, (50.0, 0.0), 10.0)
    return document, sketch_id, first, second


def test_grouped_refs_select_the_same_items_in_the_written_order(doc: Document):
    """落ちたら、まとめ書きが1件ずつの書き方と別の選択・別の順序になっている(辺ごとの半径の対応がずれる)。"""
    grouped = [{"body": "box", "edges": [5, 2]}, {"body": "box", "kind": "face", "index": 3}, {"body": "box", "edges": [9]}]
    singles = [edge(5), edge(2), {"body": "box", "kind": "face", "index": 3}, edge(9)]

    expected = list(selection.set_selection(doc, refs=singles).items)
    assert list(selection.set_selection(doc, refs=grouped).items) == expected
    assert [item["index"] for item in expected] == [5, 2, 3, 9]


def test_sketch_regions_and_entities_can_be_grouped(two_circles):
    """落ちたら、スケッチの領域・図形のまとめ書きが1件ずつの書き方と違う選択になっている。"""
    document, sketch_id, first, second = two_circles

    entities = selection.set_selection(document, refs=[{"sketch": sketch_id, "entities": [second, first]}]).items
    assert [item["entity"] for item in entities] == [second, first]
    assert all(item["point"] is None for item in entities)

    regions = selection.set_selection(document, refs=[{"sketch": sketch_id, "regions": [2, 1]}]).items
    assert regions == [{"sketch": sketch_id, "index": 2}, {"sketch": sketch_id, "index": 1}]


def test_modify_and_toggle_accept_grouped_refs(doc: Document):
    """落ちたら、差分の編集と付け外しの口だけがまとめ書きを受けない。"""
    selection.modify_selection(doc, add=[{"body": "box", "edges": [1, 2, 3]}])
    selection.modify_selection(doc, remove=[{"body": "box", "edges": [2]}])
    assert [item["index"] for item in selection.get_selection(doc).items] == [1, 3]

    selection.toggle_selection(doc, [{"body": "box", "edges": [3, 4]}])
    assert [item["index"] for item in selection.get_selection(doc).items] == [1, 4]


@pytest.mark.parametrize(
    "bad, hint",
    [
        ({"body": "box", "edges": [1, 99]}, "out of range"),
        ({"body": "box", "edges": [1], "faces": [2]}, "one list"),
        ({"body": "box", "kind": "edge", "edges": [1]}, "extra key"),
        ({"edges": [1]}, 'missing "body"'),
        ({"body": "box", "edges": 1}, "must be a list"),
        ({"body": "box", "kind": "edge", "index": [1, 2]}, '"edges"'),
        ({"sketch": "s", "entity": ["e1", "e2"], "point": None}, '"entities"'),
        ({"body": "box", "kind": ["edge"], "index": [1, 2]}, "unknown shape kind"),
    ],
)
def test_bad_grouped_refs_are_refused_without_changing_the_selection(doc: Document, bad: dict, hint: str):
    """落ちたら、まとめ書きの誤りが黙って通るか、直し方の無い文で断っているか、断る途中で選択を書き換えている。"""
    selection.set_selection(doc, refs=[edge(7)])
    with pytest.raises(ValueError, match=hint):
        selection.set_selection(doc, refs=[bad])
    assert selection.get_selection(doc).items == [edge(7)]


def test_mcp_set_selection_takes_grouped_refs():
    """落ちたら、MCP の入口(引数の型の検査)がまとめ書きを通さない。"""
    session = session_with_box()
    server = McpServer(DocumentTools(session))
    body_id = session.document.bodies[0].id
    result = call(server, "set_selection", {"refs": [{"body": body_id, "edges": [3, 1]}]})["selection"]
    assert [item["index"] for item in result["items"]] == [3, 1]

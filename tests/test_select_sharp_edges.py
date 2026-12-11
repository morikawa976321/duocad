"""`select_sharp_edges`: 二面角の表(`kernel_dihedral`)と、それを選択に写す規則(`selection.select_sharp_edges`)。"""
from __future__ import annotations

import pytest
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCone
from OCP.gp import gp_Pnt

from duocad import kernel, kernel_dihedral, selection
from duocad.document import Body, Document
from duocad.mcp_server import DocumentTools
from duocad.verbs import add_mesh_body
from document_support import box_shape
from session_support import browser, select, session_with_box

#: 原点まわりの単位四面体(`tests/test_mesh_body.py` と同じ。メッシュのボディを1つ作るだけに使う)。
_TETRA_POSITIONS = [0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0]
_TETRA_INDICES = [0, 2, 1, 0, 1, 3, 0, 3, 2, 1, 2, 3]


def _angles(shape) -> list:
    return sorted(round(angle, 3) for angle in kernel_dihedral.sharp_edge_angles(shape).values())


def test_box_corners_are_90_whether_convex_or_concave() -> None:
    """落ちたら、凹の辺の角度が 270° や 90° 以外で出る(凸・凹を区別せず「2面のなす角」で測る契約が崩れた)。"""
    box = BRepPrimAPI_MakeBox(20.0, 20.0, 20.0).Shape()
    assert _angles(box) == [90.0] * 12
    notch = BRepAlgoAPI_Cut(box, BRepPrimAPI_MakeBox(gp_Pnt(10.0, 10.0, -1.0), 20.0, 20.0, 22.0).Shape()).Shape()
    assert _angles(notch) == [90.0] * 18, "L 字の柱。凹の1本を含む18本すべて 90°"


def test_a_chamfer_leaves_135_degree_edges_and_a_fillet_leaves_none() -> None:
    """落ちたら、面取りの切り口が 135° で出ない、またはフィレットの継ぎ目(接線連続)が鋭い辺として出る。"""
    box = BRepPrimAPI_MakeBox(20.0, 20.0, 20.0).Shape()
    assert _angles(kernel.chamfer_edges(box, {1: 3.0})["shape"]) == [90.0] * 13 + [135.0] * 2
    assert _angles(kernel.fillet_edges(box, {1: 3.0})["shape"]) == [90.0] * 13, "丸めた辺は消え、継ぎ目は滑らか"
    rounded = kernel.fillet_edges(box, {index: 3.0 for index in range(1, 13)})["shape"]
    assert _angles(rounded) == [], "全辺を丸めた箱に鋭い辺は残らない"


def test_the_sharpest_point_of_an_edge_decides_its_angle() -> None:
    """落ちたら、辺の上で角度が変わる辺(円錐と平面)が、片端の値などで測られる。"""
    cone = BRepPrimAPI_MakeCone(10.0, 5.0, 20.0).Shape()
    assert _angles(cone) == [75.964, 104.036], "底の円の縁は鋭角、上の円の縁は鈍角(半頂角 14.04°)"


def _two_bodies() -> tuple[Document, dict]:
    doc = Document()
    for body_id in ("a", "b"):
        doc.add_body(Body(id=body_id, name=body_id, kind="solid", shape=box_shape()))
    tables = {"a": {1: 90.0, 2: 135.0, 3: 75.0}, "b": {5: 60.0}}
    return doc, tables


def _picked(doc: Document) -> list:
    return [(item["body"], item["index"]) for item in selection.selected_items(doc, kind="edge")]


@pytest.mark.parametrize(
    "angle, expected",
    [
        (75, [("b", 5)]),
        (90, [("a", 3), ("b", 5)]),
        (91, [("a", 1), ("a", 3), ("b", 5)]),
        (135, [("a", 1), ("a", 3), ("b", 5)]),
        (136, [("a", 1), ("a", 2), ("a", 3), ("b", 5)]),
        (180, [("a", 1), ("a", 2), ("a", 3), ("b", 5)]),
    ],
)
def test_only_edges_sharper_than_the_angle_are_picked(angle, expected) -> None:
    """落ちたら、境の上の辺(90 を渡して 90° の箱の角)が入る・外れる、または複数ボディの辺が全部は入らない。"""
    doc, tables = _two_bodies()
    selection.select_sharp_edges(doc, angle, tables.__getitem__)
    assert _picked(doc) == expected


def test_an_edge_within_the_tolerance_of_the_angle_counts_as_on_the_boundary() -> None:
    """落ちたら、丸めで 89.98° になった 90° の辺が、90 を渡すと選ばれたり選ばれなかったりする(境の上は選ばない側に倒す約束)。"""
    doc, _ = _two_bodies()
    selection.select_sharp_edges(doc, 90, {"a": {1: 89.98, 2: 89.9}, "b": {}}.__getitem__)
    assert _picked(doc) == [("a", 2)]


def test_the_selection_is_replaced_and_zero_matches_empties_it() -> None:
    """落ちたら、選んでいた面が残る(置き換えでなく足している)、または0件のとき古い選択が残る。"""
    doc, tables = _two_bodies()
    selection.set_selection(doc, refs=[{"body": "a", "kind": "face", "index": 1}])
    selection.select_sharp_edges(doc, 91, tables.__getitem__)
    assert [item["kind"] for item in selection.selected_items(doc)] == ["edge"] * 3
    selection.select_sharp_edges(doc, 30, tables.__getitem__)
    assert selection.selected_items(doc) == []


@pytest.mark.parametrize("bad", [0, -5, 180.5, float("nan"), float("inf"), True, "90", None])
def test_a_bad_angle_is_refused_without_touching_the_selection(bad) -> None:
    """落ちたら、不正な角度で選択が空になる・変わる(断る前に選択を置き換えている)。"""
    doc, tables = _two_bodies()
    selection.set_selection(doc, refs=[{"body": "a", "kind": "face", "index": 1}])
    with pytest.raises(ValueError):
        selection.select_sharp_edges(doc, bad, tables.__getitem__)
    assert [(item["kind"], item["index"]) for item in selection.selected_items(doc)] == [("face", 1)]


def test_hidden_bodies_and_meshes_are_not_measured() -> None:
    """落ちたら、隠したボディやメッシュの辺を測りに行く(隠したものの辺は配れず、メッシュには辺が無い)。"""
    doc, tables = _two_bodies()
    doc.get_body("b").visible = False
    add_mesh_body(doc, _TETRA_POSITIONS, _TETRA_INDICES, name="tetra")
    selection.select_sharp_edges(doc, 180, tables.__getitem__)  # 表に無いボディを引くと KeyError で落ちる
    assert _picked(doc) == [("a", 1), ("a", 2), ("a", 3)]


def test_a_real_box_and_a_shape_that_changed() -> None:
    """落ちたら、箱の12辺が選べない・90 で箱の角が入る、または形が変わった後も古い角度の表が使われる(キャッシュの取り違え)。"""
    session = session_with_box()
    session.select_sharp_edges(180.0)
    assert len(selection.selected_items(session.document, kind="edge")) == 12
    session.select_sharp_edges(90.0)
    assert selection.selected_items(session.document) == []
    session.select_sharp_edges(90.5)
    assert len(selection.selected_items(session.document, kind="edge")) == 12

    select(session, [{"body": "box", "kind": "edge", "index": 1}])
    session.fillet(3.0)
    session.select_sharp_edges(180.0)
    assert len(selection.selected_items(session.document, kind="edge")) == 13, "丸めた辺は消え、切り口の2本が増える"


def test_the_websocket_command_needs_an_angle_and_answers_the_client_op() -> None:
    """落ちたら、画面の確定が角度なしで通る(既定値が黙って入る)、または返事が `client_op` を返さず画面が待ち続ける。"""
    session = session_with_box()

    async def script(send):
        picked = await send({"cmd": "select_sharp_edges", "angle": 91, "client_op": 4})
        missing = await send({"cmd": "select_sharp_edges", "client_op": 5})
        return picked, missing

    ((picked, missing), _clients) = browser(session, script)
    assert picked["applied"]["client_op"] == 4
    assert (missing["type"], missing["kind"], missing["client_op"]) == ("error", "refusal", 5)
    assert len(selection.selected_items(session.document, kind="edge")) == 12, "断られた要求は選択を変えない"


def test_the_mcp_tool_defaults_to_180() -> None:
    """落ちたら、AI が `angle` を省いたときに滑らかでない辺が全部は選ばれない。"""
    session = session_with_box()
    DocumentTools(session).select_sharp_edges()
    assert len(selection.selected_items(session.document, kind="edge")) == 12

"""断られたフィレットの文面に足す切り分け(`kernel_fillet_faults`)。通る・断るは変えず、場所を知らせるだけ。"""
from __future__ import annotations

import pytest

from duocad import brep_checks, brep_topology, kernel, kernel_fillet_faults, query

from test_fillet_short_support import _lip_beside_a_strip, _lip_edge


def _far_edge(shape) -> int:
    """帯と関係の無い凸の辺(x=8・z=5、長さ 10)。"""
    (found,) = [
        edge["index"] for edge in query.describe_edges(shape)
        if all(abs(p[0] - 8.0) < 1e-6 and abs(p[2] - 5.0) < 1e-6 for p in (edge["start"], edge["end"]))
    ]
    return found


def test_a_refused_fillet_says_which_chain_fails_and_where_the_face_gets_narrow():
    """断りの文面に、落ちる連なりと通る連なり、落ちる方の近くの帯の幅と場所が出る。落ちると、どこを直せば通るかが分からない。"""
    shape = _lip_beside_a_strip(0.003, below=0.3)
    lip, far = _lip_edge(shape), _far_edge(shape)

    with pytest.raises(ValueError) as refused:
        kernel.fillet_edges(shape, {lip: 0.5, far: 0.5})

    text = str(refused.value)
    _, _, note = text.partition("連なりごとに掛け直すと: ")
    assert f"辺 {lip}: 落ちる(StartsolFailure)。近くに幅 0.003 mm の所 (0.00, 0.00, 0.00)" in note, text
    assert f"辺 {far}: 単独では通る" in note, text
    assert "はみ出しの吸収もできない" in text, "元の断りが残る"


def test_narrow_places_are_looked_for_only_near_the_failure_point():
    """失敗点があるときはその近くだけを挙げる。落ちると、丸めに関係の無い所の短い辺や穴の周りまで文面に並ぶ。"""
    shape = _lip_beside_a_strip(0.003, below=0.3)
    edge_map, lip = brep_topology._edge_map(shape), _lip_edge(shape)

    along = kernel_fillet_faults.narrow_spots(shape, edge_map, [lip], [], 0.5)
    at_one_end = kernel_fillet_faults.narrow_spots(shape, edge_map, [lip], [(0.0, 10.0, 0.0)], 0.5)

    assert sorted(spot.point[1] for spot in along) == pytest.approx([0.0, 10.0])
    assert [spot.point[1] for spot in at_one_end] == pytest.approx([10.0])
    assert at_one_end[0].width == pytest.approx(0.003)
    assert at_one_end[0].edge is not None, "帯の端の短い辺を名指しする"


@pytest.mark.parametrize("width, listed", [(0.48, True), (0.495, False)])
def test_a_face_about_as_wide_as_the_fillet_reaches_is_not_called_narrow(width, listed):
    """届く幅とほぼ同じ幅の面は挙げない。落ちると、半径 0.5001 の失敗で幅 0.5 の段まで並ぶ。"""
    shape = _lip_beside_a_strip(width, below=6.0)

    spots = kernel_fillet_faults.narrow_spots(shape, brep_topology._edge_map(shape), [_lip_edge(shape)], [], 0.5)

    assert bool(spots) is listed, spots


def test_the_note_keeps_the_kind_of_the_refusal():
    """足すのは文面だけで、例外の型は変えない。落ちると、失敗の記録の分類(`failure_log`)が変わる。"""
    shape = _lip_beside_a_strip(0.003, below=0.3)
    radii = {_lip_edge(shape): 0.5}

    with pytest.raises(brep_checks.KernelFailure) as refused:
        with kernel_fillet_faults.annotating(shape, brep_topology._edge_map(shape), radii):
            raise brep_checks.KernelFailure("元の理由")

    assert str(refused.value).startswith("元の理由。連なりごとに掛け直すと: ")


@pytest.mark.parametrize("times", [
    [kernel_fillet_faults.START_BY_S] * 3,  # 掛け始めから時間が経っている
    [0.0] + [kernel_fillet_faults.SPEND_S] * 2,  # 切り分けに時間を使い切った
])
def test_no_chain_is_tried_once_the_time_is_used_up(times):
    """期限が近いときと切り分けが長引いたときは組み直さない。落ちると、40 秒の期限が切れて断りの理由が失われるか、
    断りのたびに長く待たせる。"""
    shape = _lip_beside_a_strip(0.003, below=0.3)
    radii = {_lip_edge(shape): 0.5, _far_edge(shape): 0.5}

    note = kernel_fillet_faults.describe(shape, brep_topology._edge_map(shape), radii, 0.0, clock=iter(times).__next__)

    assert note == "。連なりごとに掛け直すと: 2 個の連なりは時間が足りず調べていない"

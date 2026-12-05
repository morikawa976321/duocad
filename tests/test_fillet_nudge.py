"""フィレットの半径の微調整(`kernel_nudge`): 指定の半径で断られたら ±0.0001〜0.0002mm ずらして掛け直す。"""
from __future__ import annotations

import importlib

import pytest
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox

from duocad import kernel, kernel_chains, kernel_nudge, kernel_shell, query
from duocad.document import Document
from duocad.oplog import OpLog
from duocad.server import Session
from session_support import pad, select

from duocad import (
    brep_geometry as _brep_geometry,
    brep_topology as _brep_topology,
)

fillet_verb = importlib.import_module("duocad.verbs.fillet")


class _Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def _attempts(outcomes, *, seconds: float = 0.0, clock: _Clock | None = None):
    """`outcomes` の順に、例外なら投げ、辞書なら返す `attempt`。呼ばれた半径は `calls` に残る。"""
    calls: list = []
    remaining = iter(outcomes)

    def attempt(radii):
        calls.append(dict(radii))
        if clock is not None:
            clock.now += seconds
        outcome = next(remaining)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome

    return attempt, calls


def test_a_radius_that_works_is_not_touched():
    """落ちたら: 通る半径まで掛け直しているか、ずらしていないのに使った半径を載せている。"""
    attempt, calls = _attempts([{"shape": 1}])

    assert kernel_nudge.with_nudges({3: 0.5}, attempt) == {"shape": 1}
    assert calls == [{3: 0.5}]


def test_the_nudges_are_tried_in_order_and_the_used_radii_are_reported():
    """落ちたら: ずらす順(+δ、−δ、−2δ)が変わったか、使った半径を辺の順に載せていない。"""
    refusal = ValueError("no")
    attempt, calls = _attempts([refusal, refusal, refusal, {"shape": 1}])

    result = kernel_nudge.with_nudges({7: 0.5, 2: 1.0}, attempt)

    assert calls == [{7: 0.5, 2: 1.0}, {7: 0.5001, 2: 1.0001}, {7: 0.4999, 2: 0.9999}, {7: 0.4998, 2: 0.9998}]
    assert result == {"shape": 1, "used_radii": [[7, 0.4998], [2, 0.9998]]}
    assert max(abs(offset) for offset in kernel_nudge.OFFSETS) <= 0.001


def test_when_every_nudge_fails_the_refusal_of_the_asked_radius_is_raised():
    """落ちたら: 掛け直しの断りや例外が、指定の半径の理由を置き換えた。"""
    first = ValueError("asked radius")
    attempt, calls = _attempts([first, ValueError("other"), RuntimeError("occt"), ValueError("last")])

    with pytest.raises(ValueError) as caught:
        kernel_nudge.with_nudges({1: 0.5}, attempt)

    assert caught.value is first
    assert len(calls) == 1 + len(kernel_nudge.OFFSETS)


def test_an_error_that_is_not_a_refusal_is_not_retried():
    """落ちたら: 断り(ValueError)でない失敗まで掛け直して、同じ異常を繰り返している。"""
    attempt, calls = _attempts([RuntimeError("bug")])

    with pytest.raises(RuntimeError):
        kernel_nudge.with_nudges({1: 0.5}, attempt)

    assert len(calls) == 1


@pytest.mark.parametrize("seconds, expected_calls", [(1.0, 4), (12.0, 2), (20.0, 1)])
def test_retries_stop_before_the_interactive_deadline(seconds, expected_calls):
    """落ちたら: 重い丸めの掛け直しが対話の期限を越え、断りの理由が「返事が無かった」に変わる。"""
    clock = _Clock()
    attempt, calls = _attempts([ValueError("no")] * 4, seconds=seconds, clock=clock)

    with pytest.raises(ValueError):
        kernel_nudge.with_nudges({1: 0.5}, attempt, clock)

    assert len(calls) == expected_calls


def test_a_nudge_that_would_make_the_radius_zero_or_less_is_skipped():
    """落ちたら: 半径 0 以下を OCCT に渡している。"""
    attempt, calls = _attempts([ValueError("no")] * 2)

    with pytest.raises(ValueError):
        kernel_nudge.with_nudges({1: 5.0e-5}, attempt)

    assert calls == [{1: 5.0e-5}, {1: 1.5e-4}]


#: 開いた箱の壁厚。縁の幅と同じ半径のフィレットは、縁を過不足なく食い尽くす。
WALL = 2.0


def _open_box():
    shape = BRepPrimAPI_MakeBox(30.0, 30.0, 40.0).Shape()
    top = [face["index"] for face in query.describe_faces(shape) if face["normal"][2] > 0.9]
    return kernel_shell.shell_solid(shape, top, WALL)["shape"]


def _rim(shape, *, outer_only: bool) -> list:
    """開口の縁の辺。`outer_only` は外周の4本だけ。"""

    def on_outline(edge):
        return any(
            abs(edge["start"][axis] - edge["end"][axis]) < 1e-6 and min(abs(edge["start"][axis]), abs(edge["start"][axis] - 30.0)) < 1e-6
            for axis in (0, 1)
        )

    return [
        edge["index"]
        for edge in query.describe_edges(shape)
        if abs(edge["start"][2] - 40.0) < 1e-6 and abs(edge["end"][2] - 40.0) < 1e-6 and (not outer_only or on_outline(edge))
    ]


def test_a_radius_that_consumes_a_face_exactly_is_rounded_with_a_nudged_radius(monkeypatch):
    """落ちたら: 面を食い尽くす半径ちょうどを断ったままか、掛け直す半径を食い尽くしの事前検査に通していない。"""
    shape = _open_box()
    edges = _rim(shape, outer_only=True)
    assert len(edges) == 4
    checked: list = []
    guard = kernel_chains.fillet_consumes_face

    def spy(shape, edge_map, radii):
        checked.append(set(radii.values()))
        return guard(shape, edge_map, radii)

    monkeypatch.setattr(kernel_chains, "fillet_consumes_face", spy)

    result = kernel.fillet_edges(shape, {edge: WALL for edge in edges})

    assert result["used_radii"] == [[edge, 1.9999] for edge in edges]
    assert checked == [{2.0}, {2.0001}, {1.9999}]
    assert result["volume_after"] < result["volume_before"]
    assert BRepCheck_Analyzer(result["shape"]).IsValid()


def test_the_refusal_stays_about_the_asked_radius_when_no_nudge_helps():
    """落ちたら: どのずらし幅でも丸められない選び方の断りが、指定の半径の理由でなくなった。"""
    shape = _open_box()

    with pytest.raises(ValueError, match="fillet radius 2 on edge .* would consume"):
        kernel.fillet_edges(shape, {edge: WALL for edge in _rim(shape, outer_only=False)})


def _line_edge_along_y(shape, x: float, z: float) -> int:
    (found,) = [
        edge["index"]
        for edge in query.describe_edges(shape)
        if edge["kind"] == "line"
        and all(abs(edge[end][0] - x) < 1e-6 and abs(edge[end][2] - z) < 1e-6 for end in ("start", "end"))
    ]
    return found


def _front_chain_edge(shape) -> int:
    """y = 0 の面の、いちばん長い辺の連なりの1本。前に丸めた面の縁を通る。"""
    front = [
        edge["index"]
        for edge in query.describe_edges(shape)
        if abs(edge["start"][1]) < 1e-6 and abs(edge["end"][1]) < 1e-6
    ]
    return max(set(kernel_chains.BlendChains(shape).of(front).values()), key=len)[0]


#: 薄い箱の奥行き。丸め半径より薄いので、後追いの丸めは OCCT では通らず吸収へ回る。
DEPTH, RADIUS = 0.45, 0.5001


def test_a_follow_up_at_the_radius_of_the_previous_fillet_is_rounded_with_a_nudged_radius():
    """落ちたら: 先の丸めと同じ半径の後追い(吸収が「曲面に収まらない」と断る形)を、ずらして通せていない。"""
    shape = BRepPrimAPI_MakeBox(10.0, DEPTH, 10.0).Shape()
    shape = kernel.fillet_edges(shape, {_line_edge_along_y(shape, 0.0, 0.0): RADIUS})["shape"]
    edge = _front_chain_edge(shape)
    with pytest.raises(ValueError, match="does not fit inside a curved face of radius 0.5001"):
        kernel._fillet_at(shape, _brep_topology._edge_map(shape), {edge: RADIUS}, [edge], _brep_geometry.volume(shape))

    result = kernel.fillet_edges(shape, {edge: RADIUS})

    assert result["used_radii"] == [[edge, 0.5]]
    assert result["volume_after"] < result["volume_before"]
    assert BRepCheck_Analyzer(result["shape"]).IsValid()


def test_the_nudged_radius_is_recorded_told_and_replayed(monkeypatch):
    """落ちたら: ずらした半径が黙って使われた(応答・通知・ログに無い)か、再生・やり直しが指定の半径で掛け直している。"""
    session = Session(0.2)
    body = pad(session, 10.0, DEPTH, 10.0)
    select(session, [{"body": body.id, "kind": "edge", "index": _line_edge_along_y(body.shape, 0.0, 0.0)}])
    first = session.apply("fillet", {"radius": RADIUS})
    assert "used_radius" not in first and "warning" not in first
    shape = session.document.get_body(body.id).shape
    select(session, [{"body": body.id, "kind": "edge", "index": _front_chain_edge(shape)}])
    session.take_warnings()

    session.preview("fillet", {"radius": RADIUS})
    assert session.take_warnings() == []
    applied = session.apply("fillet", {"radius": RADIUS})

    assert applied["used_radius"] == 0.5
    assert session.take_warnings() == [applied["warning"]]
    assert "0.5001" in applied["warning"] and "0.5 " in applied["warning"]
    recorded = session.document.log.entries[-1].args
    assert (recorded["radius"], recorded["used_radius"]) == (RADIUS, 0.5)
    done = session.document.get_body(body.id).shape

    asked: list = []
    blend = fillet_verb.blend_edges

    def spy(shape, values, **options):
        asked.append(sorted(values.values()))
        return blend(shape, values, **options)

    monkeypatch.setattr(fillet_verb, "blend_edges", spy)
    session.undo()
    session.redo()
    assert asked == [[0.5]]
    assert session.document.get_body(body.id).shape is done  # 覚えた結果が当たる

    replayed = Document()
    OpLog.from_json(session.document.log.to_json()).replay(replayed)
    assert asked[1:] == [[RADIUS], [0.5]]
    assert _brep_geometry.volume(replayed.get_body(body.id).shape) == pytest.approx(_brep_geometry.volume(done), abs=1e-6)

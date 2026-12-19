"""プレビューの `removal`(削られる部分 = 変える前 − 変えた後。画面は赤いゴーストで重ねる。issue #357)。"""
from __future__ import annotations

import math

import numpy as np
import pytest

from duocad import query
from duocad.server import Session
from session_support import select

SIDE = 20.0


def _box(session: Session, size=(SIDE, SIDE, SIDE), corner=(0.0, 0.0), z: float = 0.0) -> str:
    """底面の角が `(corner, z)` で、大きさ `size`(x, y, z)の直方体を新しいボディとして作る。"""
    sketch_id = session.sketch_create_offset(z, "XY")["sketch_id"] if z else session.sketch_create("XY")["sketch_id"]
    session.add_rectangle(sketch_id, list(corner), size[0], size[1])
    select(session, [{"sketch": sketch_id, "index": 1}])
    body_id = session.apply("extrude", {"distance": size[2], "mode": "new"})["body_id"]
    session.clear_selection()
    return body_id


def _plane(session: Session, body_id: str, axis: int, value: float, sign: float) -> int:
    found = [
        face["index"]
        for face in query.describe_faces(session.document.get_body(body_id).shape)
        if face["kind"] == "plane" and abs(face["center"][axis] - value) < 1e-6 and abs(face["normal"][axis] - sign) < 1e-9
    ]
    assert len(found) == 1, found
    return found[0]


def _mesh_volume(geometry: dict) -> float:
    """三角形の閉じた面群が囲む体積(原点との符号つき四面体の和)。"""
    total = 0.0
    for face in geometry["faces"]:
        points = np.asarray(face["positions"], dtype=float).reshape(-1, 3)
        triangles = points[np.asarray(face["indices"], dtype=np.int64).reshape(-1, 3)]
        total += float(np.einsum("ij,ij->i", triangles[:, 0], np.cross(triangles[:, 1], triangles[:, 2])).sum()) / 6.0
    return total


def _previewed(session: Session, verb: str, args: dict) -> tuple[dict, float]:
    """本番の経路(`preview_job`)のプレビューと、確定したときに減る体積(変える前 − 変えた後)を返す。文書は変えない。"""
    before = {body.id: query.volume(body.shape) for body in session.document.bodies}
    result = session.preview_job(verb, args).run()
    lost = sum(before[body["body_id"]] - body["volume"] for body in result["bodies"] if body["body_id"] in before)
    return result, lost


def _only_removal(result: dict) -> dict:
    assert len(result["removal"]) == 1, result["removal"]
    return result["removal"][0]


def _extrude_cut(session: Session) -> tuple[str, str, dict]:
    body_id = _box(session)
    sketch_id = session.sketch_create_offset(SIDE, "XY")["sketch_id"]
    session.add_rectangle(sketch_id, [5.0, 5.0], 5.0, 5.0)
    select(session, [{"sketch": sketch_id, "index": 1}])
    return body_id, "extrude", {"distance": -5.0, "mode": "cut"}


def _extrude_face_cut(session: Session) -> tuple[str, str, dict]:
    body_id = _box(session)
    select(session, [{"body": body_id, "kind": "face", "index": _plane(session, body_id, 2, SIDE, 1.0)}])
    return body_id, "extrude", {"distance": -3.0, "mode": "cut"}


def _revolve_cut(session: Session) -> tuple[str, str, dict]:
    body_id = _box(session, (40.0, 40.0, 40.0), (-20.0, -20.0))
    sketch_id = session.sketch_create("XZ")["sketch_id"]
    session.add_rectangle(sketch_id, [12.0, 5.0], 4.0, 5.0)
    select(session, [{"sketch": sketch_id, "index": 1}])
    return body_id, "revolve", {"axis_line": {"datum": "Z"}, "mode": "cut"}


def _loft_cut(session: Session) -> tuple[str, str, dict]:
    body_id = _box(session)
    low = session.sketch_create_offset(5.0, "XY")["sketch_id"]
    session.add_circle(low, [10.0, 10.0], 6.0)
    high = session.sketch_create_offset(25.0, "XY")["sketch_id"]
    session.add_rectangle(high, [7.0, 7.0], 6.0, 6.0)
    select(session, [{"sketch": low, "index": 1}, {"sketch": high, "index": 1}])
    return body_id, "loft", {"mode": "cut"}


def _offset_inward(session: Session) -> tuple[str, str, dict]:
    body_id = _box(session)
    select(session, [{"body": body_id, "kind": "face", "index": _plane(session, body_id, 2, SIDE, 1.0)}])
    return body_id, "offset_faces", {"distance": -2.0}


def _boolean(mode: str):
    def build(session: Session) -> tuple[str, str, dict]:
        target = _box(session)
        tool = _box(session, corner=(10.0, 10.0), z=10.0)
        select(session, [{"body": tool, "kind": "face", "index": 1}])
        return target, "boolean_body", {"target_ref": {"body": target, "kind": "body", "index": None}, "mode": mode}

    return build


def _shell(session: Session) -> tuple[str, str, dict]:
    body_id = _box(session)
    select(session, [{"body": body_id, "kind": "face", "index": _plane(session, body_id, 2, SIDE, 1.0)}])
    return body_id, "shell_body", {"thickness": 2.0}


@pytest.mark.parametrize(
    ("build", "expected"),
    [
        (_extrude_cut, 5.0 * 5.0 * 5.0),
        (_extrude_face_cut, SIDE * SIDE * 3.0),
        (_revolve_cut, math.pi * (16.0**2 - 12.0**2) * 5.0),
        (_loft_cut, None),  # 断面が円から正方形へ変わる: 確定で減る体積と比べる
        (_offset_inward, SIDE * SIDE * 2.0),
        (_boolean("cut"), 10.0 * 10.0 * 10.0),
        (_boolean("intersect"), SIDE**3 - 10.0 * 10.0 * 10.0),
        (_shell, 16.0 * 16.0 * 18.0),
    ],
    ids=["extrude-region", "extrude-face", "revolve", "loft", "offset-inward", "boolean-cut", "boolean-intersect", "shell"],
)
def test_a_cutting_preview_carries_the_volume_it_removes(session: Session, build, expected) -> None:
    """落ちたら、削る操作のプレビューに削られる部分が載らない(画面に赤いゴーストが出ない)か、載った形が削られる体積と違う。"""
    body_id, verb, args = build(session)
    result, lost = _previewed(session, verb, args)

    removal = _only_removal(result)
    assert removal["body_id"] == body_id
    if expected is not None:
        assert lost == pytest.approx(expected, rel=1e-6)
    # 曲面は画面の粗さ(偏差 0.2 mm)で測った三角形なので、平面だけの形より緩く比べる
    assert _mesh_volume(removal["geometry"]) == pytest.approx(lost, rel=2e-2)


def test_shrinking_a_box_end_to_end_shows_only_what_goes_away(session: Session) -> None:
    """落ちたら、面のオフセットの「端ごと引き伸ばす」で縮めるとき、消える端の壁と柱の1区間が赤く出ない。

    下が開いた箱(外形 40×30×20、壁と天板の厚さ 2)の +X の壁を外面と内面ごと 3 縮める。消えるのは元の壁(30×20×2)と、
    壁の内側にあった柱の 1 mm(断面は外形 30×20 から内側 26×18 を引いた 132 mm²)。移った壁の位置(x 35..37)は前の柱を含むので出ない。
    """
    body_id = _box(session, (40.0, 30.0, 20.0))
    select(session, [{"body": body_id, "kind": "face", "index": _plane(session, body_id, 2, 0.0, -1.0)}])
    session.apply("shell_body", {"thickness": 2.0})
    walls = [_plane(session, body_id, 0, 40.0, 1.0), _plane(session, body_id, 0, 38.0, -1.0)]
    select(session, [{"body": body_id, "kind": "face", "index": index} for index in walls])

    result, _ = _previewed(session, "offset_faces", {"distance": -3.0})

    assert _mesh_volume(_only_removal(result)["geometry"]) == pytest.approx(30.0 * 20.0 * 2.0 + 132.0, rel=1e-9)


def _extrude_join(session: Session) -> tuple[str, dict]:
    _box(session)
    sketch_id = session.sketch_create_offset(SIDE, "XY")["sketch_id"]
    session.add_rectangle(sketch_id, [5.0, 5.0], 5.0, 5.0)
    select(session, [{"sketch": sketch_id, "index": 1}])
    return "extrude", {"distance": 5.0, "mode": "join"}


def _offset_outward(session: Session) -> tuple[str, dict]:
    body_id = _box(session)
    select(session, [{"body": body_id, "kind": "face", "index": _plane(session, body_id, 2, SIDE, 1.0)}])
    return "offset_faces", {"distance": 2.0}


def _boolean_union(session: Session) -> tuple[str, dict]:
    _body, verb, args = _boolean("union")(session)
    return verb, {**args, "mode": "union"}


def _fillet(session: Session) -> tuple[str, dict]:
    body_id = _box(session)
    select(session, [{"body": body_id, "kind": "edge", "index": 1}])
    return "fillet", {"radius": 2.0}


@pytest.mark.parametrize(
    "build", [_extrude_join, _offset_outward, _boolean_union, _fillet], ids=["extrude-join", "offset-outward", "boolean-union", "fillet"]
)
def test_adding_or_an_operation_left_out_shows_nothing_removed(session: Session, build) -> None:
    """落ちたら、足すだけの操作に空の赤いゴーストが付く、または見せないと決めた操作(フィレット。削れはする)に赤が出る。"""
    verb, args = build(session)
    result, _ = _previewed(session, verb, args)
    assert result["bodies"]
    assert result["removal"] == []


def test_the_synchronous_preview_carries_the_same_removal(session: Session) -> None:
    """落ちたら、その場で計算するプレビュー(`Session.preview`)だけ削られる部分が載らない・違う。"""
    _body_id, verb, args = _extrude_cut(session)
    direct = session.preview(verb, args)
    forked = session.preview_job(verb, args).run()
    assert [item["body_id"] for item in direct["removal"]] == [item["body_id"] for item in forked["removal"]]
    assert _mesh_volume(_only_removal(direct)["geometry"]) == pytest.approx(_mesh_volume(_only_removal(forked)["geometry"]), rel=1e-9)

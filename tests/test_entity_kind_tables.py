"""図形種別と動かせる点の表が、Python・カーネル・TSで食い違わないこと。"""
from __future__ import annotations

import pytest

from duocad import kernel_sketch, sketch
from duocad.paths import REPO_ROOT
from node_support import run_node


#: 区間にできる種別を1つずつ持つ閉曲線(端はつながっていない。点の名前と位置だけを見る)。
PATH = {
    "segments": [
        {"kind": "line", "params": {"x0": 1.0, "y0": 2.0, "x1": 3.0, "y1": 4.0}},
        {"kind": "arc", "params": {"cx": 5.0, "cy": 6.0, "radius": 1.0, "start_deg": 0.0, "end_deg": 90.0}},
        {"kind": "bezier", "params": {"x0": 1.0, "y0": 1.5, "cx1": 2.0, "cy1": 2.5, "cx2": 3.0, "cy2": 3.5, "x1": 4.0, "y1": 4.5}},
    ]
}


@pytest.fixture(scope="module")
def ts_tables():
    return run_node(REPO_ROOT / "tests" / "eval_entity_kind_tables.mjs", "図形種別の表", stdin=PATH, json_out=True)


@pytest.fixture(scope="module")
def ts_point_keys(ts_tables):
    return ts_tables["points"]


def test_the_three_entity_kind_tables_agree_on_their_key_set(ts_point_keys):
    canonical = set(sketch.ENTITY_KINDS)
    assert canonical, "sketch.ENTITY_KINDS が空"
    assert set(kernel_sketch._KERNEL_ENTITY_KIND_TABLE) == canonical, (
        "duocad/kernel_sketch.py の種別表(辺生成・2D bbox)を確認すること"
    )
    assert set(ts_point_keys) == canonical, (
        "web/src/entityKinds.ts の種別表(fromArgs・toPoints)を確認すること"
    )


def test_the_movable_point_tables_agree(ts_point_keys):
    python_table = {kind: list(map(list, sketch.entity_point_keys(kind))) for kind in sketch.ENTITY_KINDS}
    assert ts_point_keys == python_table, "動かせる点のキーまたは順序がPythonとTSで違う"


def test_the_pointable_points_of_a_path_agree(ts_tables):
    """落ちたら、画面が送る閉曲線の点をコアが断るか、別の位置として読む。"""
    assert {seg["kind"] for seg in PATH["segments"]} == set(kernel_sketch.PATH_SEGMENT_KINDS) == set(sketch.PATH_SEGMENT_POINTS)
    expected = [
        (f"{index}.{name}", *sketch.entity_point_position("path", PATH, f"{index}.{name}"))
        for index, seg in enumerate(PATH["segments"])
        for name in sketch.PATH_SEGMENT_POINTS[seg["kind"]]
    ]
    assert [(item["key"], item["u"], item["v"]) for item in ts_tables["pathHandles"]] == expected

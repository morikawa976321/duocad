"""三角形が要らない潰れた面(`kernel_meshing.collapsed_faces`)。題材はフィレットの端が平面に触れてできた幅 3e-9 mm の
2辺の面のまわりを 1 mm の箱で切り出したもの(面14)。

落ちたら、潰れた面のある形が STL に書けない・割れたまま書かれるか、画面に「表示できない面」の警告が出る。
"""
from __future__ import annotations

import struct
from pathlib import Path

import numpy as np
import pytest
from OCP.BRep import BRep_Builder
from OCP.BRepTools import BRepTools
from OCP.TopoDS import TopoDS_Shape

from duocad import document_snapshot, io_step, kernel, meshbody
from duocad import brep_geometry as _brep_geometry
from duocad.document import Body
from duocad.mcp_server import DocumentTools
from duocad.server import Session

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "collapsed_face_sliver.brep"
COLLAPSED = 14


def _sliver():
    shape = TopoDS_Shape()
    BRepTools.Read_s(shape, str(FIXTURE), BRep_Builder())
    assert not shape.IsNull()
    return shape


def _open_edges(triangles: np.ndarray) -> int:
    _, inverse = np.unique(triangles.reshape(-1, 3), axis=0, return_inverse=True)
    ids = inverse.reshape(-1, 3)
    edges = np.sort(np.concatenate([ids[:, [0, 1]], ids[:, [1, 2]], ids[:, [2, 0]]]), axis=1)
    _, counts = np.unique(edges, axis=0, return_counts=True)
    return int((counts == 1).sum())


@pytest.mark.parametrize("deviation", [io_step.STL_DEVIATION, 0.2])
def test_the_sliver_is_untriangulated_but_classified_collapsed(deviation) -> None:
    payload = kernel.tessellate(_sliver(), deviation)
    assert payload["untriangulated"] == [COLLAPSED]
    assert payload["collapsed"] == [COLLAPSED]


def test_the_sliver_body_is_written_closed(tmp_path) -> None:
    shape = _sliver()
    payload = kernel.tessellate(shape, io_step.STL_DEVIATION)
    unrepaired = meshbody.corners_with_area(meshbody.from_tessellation(payload)).astype(np.float32)
    assert _open_edges(unrepaired), "題材の前提(隣の面どうしの継ぎ目が割れている)が崩れた"

    session = Session(io_step.STL_DEVIATION)
    session.document.add_body(Body(id="part", name="part", kind="solid", shape=shape))
    path = tmp_path / "part.stl"
    DocumentTools(session).call("export_stl", {"path": str(path)})

    data = path.read_bytes()
    count = struct.unpack_from("<I", data, 80)[0]
    record = np.dtype([("normal", "<f4", 3), ("vertices", "<f4", 9), ("attr", "<u2")])
    written = np.frombuffer(data, dtype=record, count=count, offset=84)["vertices"].reshape(-1, 3, 3)
    assert _open_edges(written) == 0
    signed = np.einsum("ij,ij->i", written[:, 0].astype(np.float64), np.cross(written[:, 1], written[:, 2]).astype(np.float64)).sum() / 6.0
    assert signed == pytest.approx(_brep_geometry.volume(shape), rel=1e-3)


def test_the_sliver_does_not_warn_on_screen() -> None:
    session = Session(io_step.STL_DEVIATION)
    session.document.add_body(Body(id="part", name="part", kind="solid", shape=_sliver()))
    session.take_warnings()
    geometry = session.geometry("part")
    assert COLLAPSED in geometry["untriangulated"], "題材の前提(画面でも面が取れない)が崩れた"
    assert not any("表示できない面" in line for line in session.take_warnings())


def test_the_sliver_does_not_warn_after_reopening_from_a_snapshot() -> None:
    """スナップショットの控えから戻した、取れなかった面の経路(`DocumentView.adopt_warm`)。"""
    shape = _sliver()
    first = Session(io_step.STL_DEVIATION)
    first.document.add_body(Body(id="part", name="part", kind="solid", shape=shape))
    first.geometry("part")
    records, *_ = document_snapshot._warm_records(first.document.bodies, first.view.export_warm(), document_snapshot.Memo())
    records[0]["faces"]["blob"] = records[0]["faces"]["blob"].data  # 書き出しは塊を別に出し、読むとバイト列で戻る
    restored = document_snapshot._restored_warm(records, 1)
    assert restored[0]["faces"]["failed"] == [COLLAPSED], "題材の前提(控えに取れなかった面が載る)が崩れた"

    reopened = Session(io_step.STL_DEVIATION)
    reopened.document.add_body(Body(id="part", name="part", kind="solid", shape=shape))
    reopened.view.adopt_warm(restored)
    reopened.take_warnings()
    reopened.geometry("part")
    assert not any("表示できない面" in line for line in reopened.take_warnings())

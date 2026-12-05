"""verb の失敗の記録(`duocad/failure_log.py`)と体積の上下限の検査。"""
from __future__ import annotations

import gzip
import hashlib
import json
import sys

import pytest

from duocad import brep_checks, embedded_step, failure_log
from duocad.document import Document
from duocad.paths import REPO_ROOT
from duocad.server import Session
from session_support import SIDE, box, select

sys.path.insert(0, str(REPO_ROOT / "tools"))
import failures as failures_tool  # noqa: E402


def _cube(tmp_path) -> tuple:
    session = Session(0.2, models_dir=tmp_path / "models", exports_dir=tmp_path / "export", failures_dir=tmp_path / "failures")
    body, _sketch = box(session)
    return session, body


def test_a_kernel_failure_is_kept_once_per_input_and_replays(tmp_path) -> None:
    """立方体の辺を一辺より大きい半径で丸めると OCCT が断る。同じ入力の2回目は回数だけ増え、記録から同じ失敗を再生できる。
    落ちたら、失敗が残らないか、プレビューのたびに記録が増えるか、再生に要る文書・選択が欠けている。"""
    session, body = _cube(tmp_path)
    for _ in range(2):
        select(session, [{"body": body.id, "kind": "edge", "index": 1}])
        with pytest.raises(ValueError):
            session.fillet(SIDE * 5)
    records = failure_log.load_records(tmp_path / "failures")
    assert len(records) == 1
    assert (records[0]["verb"], records[0]["kind"], records[0]["count"]) == ("fillet", "kernel", 2)

    assert failures_tool.main(["replay", records[0]["key"], "--dir", str(tmp_path / "failures")]) == 0


def test_an_input_error_is_not_kept(tmp_path) -> None:
    """何も選ばずに丸めるのは入力の誤り。落ちたら、定期の確認が入力の断りで埋まる。"""
    session, _body = _cube(tmp_path)
    session.clear_selection()
    with pytest.raises(ValueError):
        session.fillet(1.0)
    assert failure_log.load_records(tmp_path / "failures") == []


def test_a_failing_record_does_not_hide_the_verb_error(tmp_path) -> None:
    """記録の置き場が書けない(ファイルが塞いでいる)ときも、verb の失敗はそのまま呼び手へ届く。"""
    (tmp_path / "failures").write_text("not a directory", encoding="utf-8")
    session, body = _cube(tmp_path)
    select(session, [{"body": body.id, "kind": "edge", "index": 1}])
    with pytest.raises(ValueError):
        session.fillet(SIDE * 5)


def test_mark_hides_a_record_from_the_list(tmp_path, capsys) -> None:
    """印を付けた失敗は一覧から消え、`--all` で戻る。落ちたら定期の確認が同じものを毎回出す。"""
    session, body = _cube(tmp_path)
    select(session, [{"body": body.id, "kind": "edge", "index": 1}])
    with pytest.raises(ValueError):
        session.fillet(SIDE * 5)
    key = failure_log.load_records(tmp_path / "failures")[0]["key"]
    where = ["--dir", str(tmp_path / "failures"), "--marks", str(tmp_path / "marks.json")]
    failures_tool.main(["mark", key, "--status", "expected", "--note", "半径が一辺を超える", *where])
    capsys.readouterr()
    failures_tool.main(["list", *where])
    assert key not in capsys.readouterr().out
    failures_tool.main(["list", "--all", *where])
    assert key in capsys.readouterr().out
    assert json.loads((tmp_path / "marks.json").read_text(encoding="utf-8"))[key]["status"] == "expected"


@pytest.mark.parametrize(
    "mode, after, ok",
    [
        ("union", 120.0, True),
        ("union", 90.0, False),  # 大きい方(100)より小さい: 相手が落ちた
        ("union", 150.0, True),  # 離れた2つの和はちょうど合計
        ("union", 151.0, False),
        ("cut", 60.0, True),
        ("cut", 101.0, False),  # 差が元より大きい
        ("cut", 40.0, False),  # 相手(50)を全部引いても 50 は残る
        ("intersect", 50.0, True),
        ("intersect", 51.0, False),  # 積が小さい方より大きい
    ],
)
def test_volume_bounds(mode: str, after: float, ok: bool) -> None:
    """体積 100 の相手に体積 50 を和・差・積したときの、結果の体積の上下限。落ちたら壊れた結果を通すか、正しい結果を断る。"""
    if ok:
        brep_checks._require_volume_bounds(mode, 100.0, 50.0, after, mode)
    else:
        with pytest.raises(brep_checks.KernelFailure):
            brep_checks._require_volume_bounds(mode, 100.0, 50.0, after, mode)


def test_a_step_is_kept_once_outside_the_documents(tmp_path) -> None:
    """STEP を抱えた文書の2つの状態で失敗すると、STEP は `steps/` に1つだけ置き、文書の控えには持たず、読み戻すと元の文書になる。
    落ちたら、失敗のたびに同じ STEP が積み上がるか、控えから失敗した時点の文書を再生できない。"""
    step = "ISO-10303-21;\nDATA;\n" + "#1=CARTESIAN_POINT('',(1.,2.,3.));\n" * 2000
    packed = embedded_step.pack(step)
    document = Document()
    document.log.append("import_step", {"source_name": "part.step", embedded_step.ARG: packed, "body_ids": ["b1"]})
    texts = {}
    for radius in (1.0, 2.0):
        document.log.append("fillet", {"radius": radius})
        text = document.log.to_json()
        texts[hashlib.sha256(text.encode("utf-8")).hexdigest()] = text
        failure_log.record(tmp_path, phase="apply", verb="fillet", args={"radius": radius}, document=document,
                           error=brep_checks.KernelFailure("壊れた形"))
    stored = list((tmp_path / failure_log.STEPS).iterdir())
    assert len(stored) == 1 and gzip.decompress(stored[0].read_bytes()).decode("utf-8") == step, "gunzip で STEP に戻ること"
    for path in (tmp_path / failure_log.DOCUMENTS).iterdir():
        assert packed not in gzip.decompress(path.read_bytes()).decode("utf-8")
    records = failure_log.load_records(tmp_path)
    assert len(records) == 2
    for entry in records:
        assert failure_log.document_text(tmp_path, entry["document"]) == texts[entry["document"]]


def test_a_document_kept_with_its_step_inside_reads_as_written(tmp_path) -> None:
    """STEP を文書の中に持つ控え(この形の前に書いたもの・置き場の名前と同じ形の文字列を元から含むもの)は、書いたとおりに読める。
    落ちたら、既存の控えが再生できないか、名前を取り違えて別の文書を返すか、記録そのものが失われる。"""
    reference = "steps/" + "0" * 64 + ".step.gz"
    packed = embedded_step.pack("ISO-10303-21;")
    old = '{"version":4,"operations":[\n{"args":{"' + embedded_step.ARG + '":"' + packed + '","name":"' + reference + '"}}\n]}'
    (tmp_path / failure_log.DOCUMENTS).mkdir()
    (tmp_path / failure_log.DOCUMENTS / "old.json.gz").write_bytes(gzip.compress(old.encode("utf-8")))
    assert failure_log.document_text(tmp_path, "old") == old
    document = Document()
    document.log.append("import_step", {"source_name": reference, embedded_step.ARG: packed, "body_ids": ["b1"]})
    failure_log.record(tmp_path, phase="apply", verb="fillet", args={}, document=document, error=brep_checks.KernelFailure("壊れた形"))
    assert failure_log.document_text(tmp_path, failure_log.load_records(tmp_path)[0]["document"]) == document.log.to_json()


def test_a_failed_preview_is_kept_once_as_a_preview(tmp_path) -> None:
    """同期のプレビューは中で確定の口を通る。落ちたら、1回のプレビューが確定の失敗としても数えられ、再生が確定の経路を通る。"""
    session, body = _cube(tmp_path)
    select(session, [{"body": body.id, "kind": "edge", "index": 1}])
    with pytest.raises(ValueError):
        session.preview("fillet", {"radius": SIDE * 5})
    records = failure_log.load_records(tmp_path / "failures")
    assert [(r["count"], r["phases"]) for r in records] == [(1, ["preview"])]


def test_revolving_a_rational_bspline_ellipse_passes_the_pappus_check() -> None:
    """有理 B スプラインで表した楕円(半径 5・2、中心が軸から 10)を 360° 回す。落ちたら、既定の積分の誤差(面積・体積とも 0.4%)を
    パップスの検算が壊れた形と取り違えて、正しい回転体を断っている。"""
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakeWire
    from OCP.Geom import Geom_Ellipse
    from OCP.GeomConvert import GeomConvert
    from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt

    from duocad import kernel_extrude

    curve = GeomConvert.CurveToBSplineCurve_s(Geom_Ellipse(gp_Ax2(gp_Pnt(0, 10, 0), gp_Dir(0, 0, 1)), 5.0, 2.0))
    wire = BRepBuilderAPI_MakeWire(BRepBuilderAPI_MakeEdge(curve).Edge()).Wire()
    face = BRepBuilderAPI_MakeFace(wire, True).Face()
    kernel_extrude.revolve_regions([face], (0, 0, 0), (1, 0, 0), (0, 0, 1), 360.0, "new")

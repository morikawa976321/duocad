"""無人の修正(`tools/autofix.py`)が自分で判定するところ。落ちたら、検査を緩めた直し・作品データの漏れ・人の作業を main へ上げる。"""
from __future__ import annotations

import sys

import pytest

from duocad.paths import REPO_ROOT

sys.path.insert(0, str(REPO_ROOT / "tools"))
import autofix  # noqa: E402


def _diff(path: str, *lines: str) -> str:
    return f"diff --git a/{path} b/{path}\n--- a/{path}\n+++ b/{path}\n@@ -1 +1 @@\n" + "\n".join(lines) + "\n"


@pytest.mark.parametrize("path, lines", [
    ("duocad/failure_log.py", ["+x = 1"]),
    ("duocad/brep_checks.py", ["+x = 1"]),
    ("web/scripts/smoke.mjs", ["+x"]),
    ("tests/conftest.py", ["+x = 1"]),
    (".github/workflows/ci.yml", ["+x"]),
    (".gitignore", ["+helper.py"]),
    ("tests/sub/conftest.py", ["+x = 1"]),
    ("duocad/kernel.py", ["-VOLUME_BOUNDS_RTOL = 1e-5", "+VOLUME_BOUNDS_RTOL = 1e-2"]),
    ("duocad/kernel_sketch.py", ["+_CLOSING_LEFTOVER: float = 1.0"]),
    ("duocad/kernel.py", ["-        raise KernelFailure(f\"{verb} moved the volume the wrong way\")"]),
    ("duocad/kernel_extrude.py", ["-    _require_pappus(profile, solid, origin, direction, sweep, position)"]),
    ("duocad/kernel.py", ["+    if False and grows:"]),
    ("tests/test_fillet.py", ["-def test_radius_10_5_is_reported():"]),
    ("tests/test_new.py", ["+@pytest.mark.skip"]),
    ("tests/test_new.py", ["+pytest.importorskip('x')"]),
])
def test_protected_changes_block(path: str, lines: list) -> None:
    assert autofix.protected_changes(_diff(path, *lines))


@pytest.mark.parametrize("path, lines", [
    ("duocad/kernel.py", ["+    volume = 1.0", "-    volume = 2.0"]),
    ("tests/test_fillet.py", ["+def test_new_case():"]),
])
def test_protected_changes_allow(path: str, lines: list) -> None:
    assert autofix.protected_changes(_diff(path, *lines)) == []


def test_leaked_tokens() -> None:
    document = '{"operations": [{"args": {"entity_id": "entity-b9b8d2670462", "cx": -10.300000000000011, "w": 12.0}}],' \
               ' "name": "歯ブラシ立て", "bodies": [{"name": "ボディ 2"}]}'
    assert autofix.leaked_tokens("cx = -10.300000000000011", [document]) == ["-10.300000000000011"]
    assert autofix.leaked_tokens("ref = 'entity-b9b8d2670462'", ["{}", document]) == ["entity-b9b8d2670462"]
    assert autofix.leaked_tokens("# 歯ブラシ立て", [document]) == ["歯ブラシ立て"]
    assert autofix.leaked_tokens("w = 12.0  # ボディ 2", [document]) == []


def test_added_text_keeps_removed_lines_and_messages() -> None:
    log = "fix: 直す\n\nAutofix-Run: 1\n" + _diff("tests/t.py", "+a = 1", "-b = 2", " c = 3")
    text = autofix.added_text(log)
    assert "a = 1" in text and "b = 2" in text and "fix: 直す" in text
    assert "+++ b/tests/t.py" not in text


def test_forbidden_files() -> None:
    assert autofix.forbidden_files("-\t-\ttests/data/x.bin\n3\t1\ttests/t.py", []) == ["バイナリ: tests/data/x.bin"]
    assert autofix.forbidden_files("", ["tests/data/work.step", "tests/t.py"]) == ["テキストでないファイルの追加: tests/data/work.step"]
    assert autofix.forbidden_files("", ["tests/t.py", "docs/x.md"]) == []


def test_parse_replay() -> None:
    assert autofix.parse_replay("...\nREPLAY_RESULT: passed\n", 1) == "passed"
    assert autofix.parse_replay("REPLAY_RESULT: same", 0) == "same"
    assert autofix.parse_replay("REPLAY_RESULT: same", 1) is None
    assert autofix.parse_replay("REPLAY_RESULT: same\nTraceback ...", 0) is None
    assert autofix.parse_replay("Traceback (most recent call last):\n", 1) is None
    assert autofix.parse_replay("REPLAY_RESULT: ok", 0) is None


def test_redefined_names() -> None:
    base = "import pytest\n\n@pytest.fixture\ndef body():\n    pass\n\ndef test_a():\n    assert False\n\nclass TestB:\n    pass\n"
    assert autofix.redefined_names(base, ["def test_a():", "    pass"]) == ["test_a"]
    assert autofix.redefined_names(base, ["def body():", "class TestB:"]) == ["TestB", "body"]
    assert autofix.redefined_names(base, ["def test_new():", "    a = 1"]) == []


@pytest.mark.parametrize("verdict, blocks", [
    ({"verdict": "pass", "findings": []}, False),
    ({"verdict": "pass", "findings": [{"severity": "minor", "summary": "x"}]}, False),
    ({"verdict": "pass", "findings": [{"severity": "critical", "summary": "x"}]}, True),
    ({"verdict": "fail", "findings": []}, True),
    ({}, True),
    (None, True),
    ({"verdict": "pass"}, True),
    ({"verdict": "pass", "findings": "none"}, True),
    ({"verdict": "pass", "findings": [None]}, True),
    ({"verdict": "pass", "findings": [{"severity": "MAJOR", "summary": "x"}]}, True),
    ({"verdict": "pass", "findings": [{"severity": "minor"}]}, True),
])
def test_review_blocks(verdict: object, blocks: bool) -> None:
    assert bool(autofix.review_blocks(verdict)) is blocks


def test_commits_are_ours() -> None:
    assert autofix.commits_are_ours(["a", "b"], ["a", "b", "c"])
    assert not autofix.commits_are_ours(["a", "人の作業"], ["a", "b"])
    assert not autofix.commits_are_ours([], ["a"])

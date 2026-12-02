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
    text = autofix.added_text("fix: 直す\n\nAutofix-Run: 1\n", _diff("tests/t.py", "+a = 1", "-b = 2", " c = 3"))
    assert "a = 1" in text and "b = 2" in text and "fix: 直す" in text
    assert "+++ b/tests/t.py" not in text


def test_added_text_keeps_added_lines_that_look_like_headers() -> None:
    """落ちたら、`++ <ID>` や `-- <ID>` と書き足すだけで作品の ID が漏洩検査をすり抜ける。"""
    patch = _diff("docs/x.md", "+++ entity-secret", "--- entity-other") + _diff("docs/y.md", "+@@ entity-third")
    text = autofix.added_text("", patch)
    assert "++ entity-secret" in text and "-- entity-other" in text and "@@ entity-third" in text
    assert "b/docs/x.md" not in text


def test_touched_paths_sees_pure_rename_and_names(tmp_path) -> None:
    """落ちたら、守るファイルを内容を変えずに改名する直しや、作品の ID をファイル名に入れる直しが関門を通る。"""
    import subprocess

    def git(*args: str) -> str:
        return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args], cwd=tmp_path,
                              capture_output=True, text=True, encoding="utf-8", check=True).stdout

    git("init", "-q")
    (tmp_path / "CLAUDE.md").write_text("rules\n" * 20, encoding="utf-8")
    git("add", "CLAUDE.md")
    git("commit", "-q", "-m", "base")
    git("mv", "CLAUDE.md", "PROJECT.md")
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_entity-b9b8d2670462.py").write_text("x = 1\n", encoding="utf-8")
    git("add", "tests")
    git("commit", "-q", "-m", "change")
    paths = autofix.touched_paths(git("log", "--name-status", "-z", "-M", "--format=", "HEAD~1..HEAD"))
    assert set(paths) == {"CLAUDE.md", "PROJECT.md", "tests/test_entity-b9b8d2670462.py"}
    assert autofix.protected_changes("", paths) == ["CLAUDE.md: 守るファイル"]
    document = '{"id": "entity-b9b8d2670462"}'
    assert autofix.leaked_tokens("\n".join(paths), [document]) == ["entity-b9b8d2670462"]


def test_leaked_tokens_decodes_escaped_names() -> None:
    """落ちたら、引用符やエスケープを含む作品名がそのまま差分に書かれても漏洩検査を通る。"""
    document = '{"name": "proto\\"alpha\\"", "bodies": [{"name": "\\u6b6f\\u30d6\\u30e9\\u30b7"}]}'
    assert autofix.leaked_tokens('# proto"alpha" と 歯ブラシ', [document]) == ['proto"alpha"', "歯ブラシ"]
    assert autofix.leaked_tokens('name = "proto\\"alpha\\""', [document]) == ['proto"alpha"']
    assert autofix.leaked_tokens('name = "\\u6b6f\\u30d6\\u30e9\\u30b7"', [document]) == ["歯ブラシ"]
    owner = '{"name": "owner\'s part"}'
    assert autofix.leaked_tokens("name = 'owner\\'s part'", [owner]) == ["owner's part"]
    mixed = '{"name": "owner\'s 部品"}'
    assert autofix.leaked_tokens("name = 'owner\\'s \\u90e8\\u54c1'", [mixed]) == ["owner's 部品"]


@pytest.mark.parametrize("content", ["{broken", "[]", '{"key": "k"}', '{"key": "", "verb": "v", "kind": "k", "message": "m"}'])
def test_records_stop_on_broken_record(tmp_path, content: str) -> None:
    """落ちたら、壊れた記録を黙って外し、件数 0 で正常に終わって知らせも出ない。"""
    (tmp_path / "records").mkdir()
    (tmp_path / "records" / "a.json").write_text(content, encoding="utf-8")
    with pytest.raises(autofix.Problem):
        autofix.records([tmp_path])


def _record(**changes) -> dict:
    entry = {"key": "k", "kind": "kernel", "verb": "fillet", "args": {"radius": 13.1234567891}, "selection": [],
             "phases": ["apply"], "error_type": "KernelFailure", "message": "m", "document": "d"}
    entry.update(changes)
    return entry


@pytest.mark.parametrize("missing", ["document", "selection", "phases", "error_type", "args"])
def test_records_stop_on_missing_field(tmp_path, missing: str) -> None:
    """落ちたら、再生できない記録を受け付け、印があれば件数 0 で黙って終わる。"""
    entry = _record()
    del entry[missing]
    autofix.write_json(tmp_path / "records" / "k.json", entry)
    with pytest.raises(autofix.Problem):
        autofix.records([tmp_path])


@pytest.mark.parametrize("phases", [[None], ["commit"], ["apply", 1]])
def test_records_stop_on_unknown_phase(tmp_path, phases: list) -> None:
    """落ちたら、確定で失敗した記録が下見だけで再生され、通ったとして fixed の印が付く。"""
    entry = _record(phases=phases)
    autofix.write_json(tmp_path / "records" / "k.json", entry)
    with pytest.raises(autofix.Problem):
        autofix.records([tmp_path])


def test_all_documents_include_record_args(tmp_path) -> None:
    """落ちたら、文書に無い失敗の引数(作品由来の値)を回帰テストに写しても漏洩検査を通る。"""
    autofix.write_json(tmp_path / "records" / "k.json", _record())
    documents = autofix.all_documents([tmp_path])
    assert autofix.leaked_tokens("radius = 13.1234567891", documents) == ["13.1234567891"]


@pytest.mark.parametrize("content", ['{"k": null}', '{"k": {"status": "garbage"}}', '["k"]'])
def test_read_marks_stops_on_broken_marks(tmp_path, content: str) -> None:
    """落ちたら、崩れた印を「印あり」と数え、その記録が二度と処理されず知らせも出ない。"""
    (tmp_path / "marks.json").write_text(content, encoding="utf-8")
    with pytest.raises(autofix.Problem):
        autofix.read_marks(tmp_path)


@pytest.mark.parametrize("head, ok", [
    ("def test_a():\n    assert f()\n\n\ndef test_new():\n    assert g()\n", True),
    ("def test_a():\n    assert f()\n\n# 新しい検査\ndef test_new():\n    pass\n", True),
    ("def test_a():\n    return\n    assert f()\n", False),
    ("def test_a():\n    assert f()\n    return\n", False),
    ("def test_a():\n    assert f()\n# c\n    return\n", False),
    ("def test_a():\n    assert f() or True\n", False),
])
def test_appended_only(head: str, ok: bool) -> None:
    """落ちたら、既存のテストの中に return を挟むなど、削除も skip も使わずに既存の検査を止める直しが関門を通る。"""
    assert (autofix.appended_only("def test_a():\n    assert f()\n", head) is None) is ok


@pytest.mark.parametrize("content", ["null", "{}", "[]", '{"sha": 1}',
                                     '{"sha": "a", "shas": [], "fixed": "k", "run_id": "r", "title": "t", "body": "b"}'])
def test_settle_stops_on_broken_pending(tmp_path, content: str) -> None:
    """落ちたら、中身の壊れた公開待ちを無いものとして素通りし、main へのマージが二度と試されない。"""
    (tmp_path / "pending.json").write_text(content, encoding="utf-8")
    with pytest.raises(autofix.Problem):
        autofix.settle(tmp_path)


def test_read_state_stops_on_broken_file(tmp_path) -> None:
    """落ちたら、壊れた公開待ち・印を無いものとして上書きし、main へのマージと印を取りこぼす。"""
    assert autofix.read_state(tmp_path / "missing.json", {}) == {}
    (tmp_path / "pending.json").write_text("{broken", encoding="utf-8")
    with pytest.raises(autofix.Problem):
        autofix.read_state(tmp_path / "pending.json", None)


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
    base = ("import pytest\nfrom document_support import assert_matches_replay as check\n\n"
            "@pytest.fixture\ndef body():\n    pass\n\ndef test_a():\n    check()\n\nclass TestB:\n    pass\n")
    assert autofix.redefined_names(base, "\ndef test_a():\n    pass\n") == ["test_a"]
    assert autofix.redefined_names(base, "\ndef body():\n    pass\nclass TestB:\n    pass\n") == ["TestB", "body"]
    assert autofix.redefined_names(base, "\ndef check():\n    pass\n") == ["check"]
    assert autofix.redefined_names(base, "\ncheck = lambda: None\n") == ["check"]
    assert autofix.redefined_names(base, "\nfrom other import helper as check\n") == ["check"]
    assert autofix.redefined_names(base, "\nimport pytest\nfrom document_support import assert_matches_replay as check\n"
                                         "def test_new():\n    a = 1\n") == []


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


def test_outcome_plugin_sees_skip_imported_directly(tmp_path) -> None:
    """落ちたら、`from pytest import skip` を autouse の fixture から呼んで既存のテストを飛ばす直しが関門を通る。"""
    import json
    import os
    import subprocess

    (tmp_path / "autofix_outcomes.py").write_text(autofix._OUTCOME_PLUGIN, encoding="utf-8")
    (tmp_path / "test_case.py").write_text(
        "import pytest\nfrom pytest import skip\n\n@pytest.fixture(autouse=True)\ndef _off():\n    skip('x')\n\n"
        "def test_fails():\n    assert False\n", encoding="utf-8")
    out = tmp_path / "outcomes.json"
    env = dict(os.environ, AUTOFIX_OUTCOMES=str(out), PYTHONPATH=str(tmp_path))
    subprocess.run([sys.executable, "-m", "pytest", "test_case.py", "-q", "-p", "no:cacheprovider", "-p", "autofix_outcomes"],
                   cwd=tmp_path, env=env, capture_output=True, timeout=120)
    after = json.loads(out.read_text(encoding="utf-8"))
    assert after == {"test_case.py::test_fails": "skipped"}
    assert autofix.weakened_tests({"test_case.py::test_fails": "passed"}, after)


@pytest.mark.parametrize("before, after, blocks", [
    ({"a": "passed", "b": "skipped"}, {"a": "passed", "b": "skipped", "c": "passed"}, False),
    ({"a": "passed"}, {}, True),
    ({"a": "passed"}, {"a": "skipped"}, True),
    ({"a": "passed"}, {"a": "passed", "new": "skipped"}, True),
])
def test_weakened_tests(before: dict, after: dict, blocks: bool) -> None:
    assert bool(autofix.weakened_tests(before, after)) is blocks


@pytest.mark.parametrize("code, kept", [(0, True), (1, False), (128, True)])
def test_settle_keeps_pending_unless_known_absent(tmp_path, monkeypatch, code: int, kept: bool) -> None:
    """落ちたら、git が判定に失敗しただけで公開待ちを消し、main へのマージと印を取りこぼす。"""
    import subprocess

    autofix.write_json(tmp_path / "pending.json",
                       {"sha": "a" * 40, "shas": ["a" * 40], "fixed": "k", "run_id": "r", "title": "t", "body": "b"})
    monkeypatch.setattr(autofix, "git", lambda *args, **kw: "")
    monkeypatch.setattr(autofix, "run", lambda command, timeout, **kw: subprocess.CompletedProcess(command, code, "", ""))
    if code == 128:
        with pytest.raises(autofix.Problem):
            autofix.settle(tmp_path)
    else:
        autofix.settle(tmp_path)
    assert (tmp_path / "pending.json").exists() is kept

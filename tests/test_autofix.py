"""無人の修正(`tools/autofix.py`)が自分で判定するところ。落ちたら、検査を緩めた直し・作品データの漏れ・人の作業を main へ上げる。"""
from __future__ import annotations

import sys

from duocad.paths import REPO_ROOT

sys.path.insert(0, str(REPO_ROOT / "tools"))
import autofix  # noqa: E402


def _diff(path: str, *lines: str) -> str:
    return f"diff --git a/{path} b/{path}\n--- a/{path}\n+++ b/{path}\n@@ -1 +1 @@\n" + "\n".join(lines) + "\n"


def test_protected_changes() -> None:
    assert autofix.protected_changes(_diff("duocad/kernel.py", "+    volume = 1.0")) == []
    assert autofix.protected_changes(_diff("duocad/failure_log.py", "+x = 1")) == ["duocad/failure_log.py: 守るファイル"]
    assert autofix.protected_changes(_diff("web/scripts/smoke.mjs", "+x")) == ["web/scripts/smoke.mjs: 守るファイル"]
    assert autofix.protected_changes(_diff("duocad/brep_checks.py", "-VOLUME_BOUNDS_RTOL = 1e-5", "+VOLUME_BOUNDS_RTOL = 1e-2"))
    assert autofix.protected_changes(_diff("duocad/kernel_sketch.py", "+_CLOSING_LEFTOVER: float = 1.0"))
    assert autofix.protected_changes(_diff("tests/test_fillet.py", "-def test_radius_10_5_is_reported():"))
    assert autofix.protected_changes(_diff("tests/test_fillet.py", "+def test_new_case():")) == []


def test_leaked_tokens() -> None:
    document = '{"operations": [{"args": {"entity_id": "entity-b9b8d2670462", "cx": -10.300000000000011, "w": 12.0}}],' \
               ' "name": "歯ブラシ立て"}'
    assert autofix.leaked_tokens(_diff("tests/t.py", "+    cx = -10.300000000000011"), document) == ["-10.300000000000011"]
    assert autofix.leaked_tokens(_diff("tests/t.py", "+    ref = 'entity-b9b8d2670462'"), document) == ["entity-b9b8d2670462"]
    assert autofix.leaked_tokens(_diff("tests/t.py", "+    # 歯ブラシ立て"), document) == ["歯ブラシ立て"]
    assert autofix.leaked_tokens(_diff("tests/t.py", "+    w = 12.0"), document) == []
    assert autofix.leaked_tokens(_diff("tests/t.py", "-    cx = -10.300000000000011"), document) == []


def test_only_autofix_commits() -> None:
    mine = f"fix: x\n\n{autofix.TRAILER}: 20261203-040000\n"
    assert autofix.only_autofix_commits([mine, mine])
    assert not autofix.only_autofix_commits([mine, "feat: 人の作業\n"])
    assert not autofix.only_autofix_commits([])

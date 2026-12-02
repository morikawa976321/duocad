"""失敗の記録(docs/FAILURE_LOG.md)を読んで直し、関門を通ったものを develop と main へマージする無人の1回。

    python tools/autofix.py run --failures DIR [--failures DIR ...] --models DIR --marks FILE --state DIR [--no-merge]

`--no-merge` は関門とレビューまで通して止める(push もマージもしない。試運転用)。

`mf\\ops\\duocad-autofix.ps1`(ops-daily の工程)が、専用の clone(本体のチェックアウトとは別)の中で呼ぶ。
直すのはエージェント `duocad-autofix`(Sonnet・xhigh。2026-12-02 本人決定)、レビューは cursor-role の review(composer)。
**判断は AI、合否は機械**: エージェントが「直した」と言っても、下の関門を全部通らなければマージしない。

最終行に結果の JSON を1行出す(`{"status": ..., "summary": ...}`)。終了コード 0 は「何もしなかった・マージした」、
1 は人が見るべき問題(関門で止めた・エージェントが失敗した)。
"""
from __future__ import annotations

import argparse
import gzip
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Iterable, List, Optional

ROOT = Path(__file__).resolve().parent.parent
PYTHON = str(ROOT / ".venv" / "Scripts" / "python.exe")
TRAILER = "Autofix-Run"

#: エージェントが触ってはいけないもの。触ったら自動では進めない(検査を緩めて通すのを防ぐ)。
PROTECTED_PATHS = (
    "duocad/failure_log.py",
    "tools/autofix.py",
    "tools/failures.py",
    "tools/replay_fingerprint.py",
    "docs/FAILURE_LOG.md",
    "CLAUDE.md",
    "pyproject.toml",
    "uv.lock",
    ".claude/",
    "web/scripts/",
)
#: 許容・閾値の定数の書き換え(`VOLUME_BOUNDS_RTOL = ...` など)と、テスト関数の削除。
PROTECTED_LINES = (
    re.compile(r"^[-+]\s*_?[A-Z][A-Z0-9_]*(RTOL|TOL|TOLERANCE|LEFTOVER|EPS)[A-Z0-9_]*\s*(:[^=]+)?="),
    re.compile(r"^-\s*def test_"),
)

#: 1回の上限[秒]。置いた値(実測ではない)。
AGENT_TIMEOUT = 3600
REPLAY_TIMEOUT = 300
GATE_TIMEOUT = 1800


def git(*args: str, check: bool = True) -> str:
    done = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, encoding="utf-8")
    if check and done.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)}: {done.stderr.strip()}")
    return done.stdout.strip()


def run(command: List[str], timeout: int, cwd: Path = ROOT) -> subprocess.CompletedProcess:
    return subprocess.run(command, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)


# ------------------------------------------------------------------ 判定(テストあり)

def protected_changes(diff: str) -> List[str]:
    """差分のうち自動では進めない変更(守るファイル・許容の定数・テストの削除)。"""
    found: List[str] = []
    current = None
    for line in diff.splitlines():
        if line.startswith("+++ b/") or line.startswith("--- a/"):
            path = line[6:]
            if path != "/dev/null":
                current = path
                if any(path == p or (p.endswith("/") and path.startswith(p)) for p in PROTECTED_PATHS):
                    found.append(f"{path}: 守るファイル")
            continue
        if line.startswith(("+++", "---")):
            continue
        for pattern in PROTECTED_LINES:
            if pattern.match(line):
                found.append(f"{current}: {line.strip()[:120]}")
    return sorted(set(found))


def leaked_tokens(diff: str, document_text: str) -> List[str]:
    """足した行に、記録した文書(本人の作品)にしか無い識別子・長い数値が出ていないか。リポジトリは公開している。"""
    secrets = set(re.findall(r"\b(?:entity|sketch|body|param)-[0-9a-f]{8,}\b", document_text))
    secrets |= {n for n in re.findall(r"-?\d+\.\d{6,}", document_text)}
    names = re.findall(r'"name"\s*:\s*"([^"]{4,})"', document_text)
    secrets |= {n for n in names if not re.fullmatch(r"[\x00-\x7f]*(ボディ|スケッチ)?\d*", n)}
    added = "\n".join(line[1:] for line in diff.splitlines() if line.startswith("+") and not line.startswith("+++"))
    return sorted(token for token in secrets if token in added)


def only_autofix_commits(subjects_and_bodies: Iterable[str]) -> bool:
    """main へ上げる範囲(origin/main..develop)が、全部この仕組みのコミットか。人の作業が混ざっていたら上げない。"""
    bodies = list(subjects_and_bodies)
    return bool(bodies) and all(f"{TRAILER}:" in body for body in bodies)


# ------------------------------------------------------------------ 記録

def load_marks(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_marks(path: Path, marks: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(marks, ensure_ascii=False, indent=2), encoding="utf-8")


def unmarked(failure_dirs: List[Path], marks: dict) -> List[tuple]:
    """(記録の置き場, 記録) の並び。回数の多い順。"""
    found = []
    for directory in failure_dirs:
        for path in sorted((directory / "records").glob("*.json")):
            try:
                entry = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if entry.get("key") not in marks:
                found.append((directory, entry))
    return sorted(found, key=lambda item: -int(item[1].get("count", 1)))


def replay(directory: Path, key: str) -> tuple:
    """(終了コード, 出力)。0 は同じ失敗、1 は通った、2 は別の失敗(`tools/failures.py replay`)。打ち切り・異常終了は 3。"""
    try:
        done = run([PYTHON, "-X", "utf8", "tools/failures.py", "replay", key, "--dir", str(directory)], REPLAY_TIMEOUT)
    except subprocess.TimeoutExpired:
        return 3, "打ち切り"
    lines = (done.stdout + done.stderr).strip().splitlines()
    return (done.returncode if done.returncode in (0, 1, 2) else 3), (lines[-1] if lines else "")


def document_text(directory: Path, digest: str) -> str:
    with gzip.open(directory / "documents" / f"{digest}.json.gz", "rt", encoding="utf-8") as handle:
        return handle.read()


# ------------------------------------------------------------------ 関門

def gates(base: str, target: tuple, others: List[tuple], models: Path, state: Path) -> List[str]:
    """マージしてよいかの機械の判定。問題の文の並び(空なら通過)。"""
    problems: List[str] = []
    diff = git("diff", f"{base}..HEAD")
    if not diff:
        return ["エージェントがコミットを残さなかった"]
    if git("status", "--porcelain", "--untracked-files=no"):
        problems.append("コミットされていない変更が残っている")
    problems += [f"守る変更: {item}" for item in protected_changes(diff)]
    directory, entry = target
    problems += [f"作品データが差分に出た: {token}" for token in leaked_tokens(diff, document_text(directory, entry["document"]))]
    if problems:
        return problems

    tests = run([PYTHON, "-m", "pytest", "tests", "-q", "-p", "no:cacheprovider"], GATE_TIMEOUT)
    if tests.returncode != 0:
        return ["全テストが落ちた: " + " / ".join(tests.stdout.strip().splitlines()[-3:])]

    code, line = replay(directory, entry["key"])
    if code != 1:
        problems.append(f"直した記録の再生が通らない(終了コード {code}): {line}")
    for other_dir, other in others:
        code, line = replay(other_dir, other["key"])
        if code == 3:
            problems.append(f"ほかの記録 {other['key']} の再生が打ち切り・異常終了になった: {line}")

    after = state / "fingerprint-after.json"
    printed = run([PYTHON, "-X", "utf8", "tools/replay_fingerprint.py", "--out", str(after), str(models)], GATE_TIMEOUT)
    if printed.returncode != 0:
        problems.append("作品の指紋が取れない: " + printed.stderr.strip()[-200:])
    else:
        compared = run([PYTHON, "-X", "utf8", "tools/replay_fingerprint.py", "--compare", str(state / "fingerprint-before.json"), str(after)], 600)
        if compared.returncode != 0:
            problems.append("作品の形が変わった(指紋が一致しない): " + compared.stdout.strip()[-300:])

    npm = "npm.cmd" if os.name == "nt" else "npm"
    for command in ([npm, "run", "build"], ["node", "scripts/smoke.mjs"], ["node", "scripts/smoke-sketch.mjs"]):
        done = run(command, GATE_TIMEOUT, cwd=ROOT / "web")
        if done.returncode != 0:
            problems.append(f"{' '.join(command)} が落ちた: " + (done.stdout + done.stderr).strip()[-200:])
            break
    return problems


# ------------------------------------------------------------------ エージェントとレビュー

def ask_agent(prompt: str, state: Path, label: str) -> str:
    claude = os.environ.get("CLAUDE_EXE", "claude")
    try:
        done = run([claude, "-p", "--agent", "duocad-autofix", "--model", "sonnet", "--effort", "xhigh",
                    "--dangerously-skip-permissions", prompt], AGENT_TIMEOUT)
        text = done.stdout
    except subprocess.TimeoutExpired as error:
        text = f"(打ち切り){error.stdout or ''}"
    (state / f"agent-{label}.log").write_text(text, encoding="utf-8")
    return text


def review(base: str, state: Path, summary: str) -> Optional[dict]:
    request = state / "review-request.md"
    output = state / "review.json"
    request.write_text(
        f"リポジトリ {ROOT} のコミット範囲 {base}..HEAD(`git diff {base}..HEAD`)をレビューしてほしい。\n\n"
        "変更の意図: verb の失敗の記録(docs/FAILURE_LOG.md)に残った OCCT の失敗を直し、最小の図形で回帰テストを1つ足した。\n"
        f"実装者の説明: {summary}\n\n"
        "範囲: 読むのは自由。ファイルの変更・コミット・git の状態を変える操作・サーバの起動はしない。\n"
        "見てほしいこと: 直し方が失敗を本当に直しているか(エラーの種類を変えて記録から消しただけではないか)、"
        "ほかの形を誤って断る・変える経路、回帰テストが実際に落ちる形を検査しているか、このリポジトリの CLAUDE.md の規律。\n",
        encoding="utf-8",
    )
    if output.exists():
        output.unlink()
    wrapper = os.environ.get("CURSOR_ROLE", "cursor-role.cmd")
    try:
        run(["cmd", "/c", wrapper, "review", "-o", str(output), "-C", str(ROOT), "-f", str(request)], 1800)
    except subprocess.TimeoutExpired:
        return None
    try:
        text = output.read_text(encoding="utf-8")
        return json.loads(text[text.index("{"): text.rindex("}") + 1])
    except (OSError, ValueError):
        return None


def blocking(verdict: Optional[dict]) -> List[str]:
    if verdict is None:
        return ["レビューの結果が読めない"]
    if verdict.get("verdict") == "pass":
        return []
    return [f"{f.get('file')}:{f.get('line')} {f.get('summary')}" for f in verdict.get("findings", [])
            if f.get("severity") in ("critical", "major")] or []


# ------------------------------------------------------------------ 1回

def finish(status: str, summary: str, code: int) -> int:
    print(json.dumps({"status": status, "summary": summary}, ensure_ascii=False))
    return code


def command_run(args: argparse.Namespace) -> int:
    failure_dirs = [Path(d) for d in args.failures if Path(d, "records").exists()]
    marks = load_marks(args.marks)
    pending = unmarked(failure_dirs, marks)
    if not pending:
        return finish("idle", "まだ見ていない失敗は無い", 0)

    git("fetch", "-q", "origin")
    git("checkout", "-q", "-B", "develop", "origin/develop")
    git("clean", "-fdq")
    base = git("rev-parse", "HEAD")
    state = Path(args.state)
    state.mkdir(parents=True, exist_ok=True)

    reproduced = []
    for directory, entry in pending:
        code, line = replay(directory, entry["key"])
        if code == 1:
            marks[entry["key"]] = {"status": "fixed", "note": f"develop {base[:8]} で再生が通った", "date": time.strftime("%Y-%m-%d")}
        else:
            reproduced.append((directory, entry, code, line))
    save_marks(args.marks, marks)
    if not reproduced:
        return finish("idle", f"{len(pending)} 件はどれも develop で通った(印を付けた)", 0)

    printed = run([PYTHON, "-X", "utf8", "tools/replay_fingerprint.py", "--out", str(state / "fingerprint-before.json"), str(args.models)], GATE_TIMEOUT)
    if printed.returncode != 0:
        return finish("problem", "直す前の作品の指紋が取れない: " + printed.stderr.strip()[-200:], 1)

    run_id = time.strftime("%Y%m%d-%H%M%S")
    branch = f"autofix/{run_id}"
    git("checkout", "-q", "-b", branch)
    result_path = state / "agent-result.json"
    if result_path.exists():
        result_path.unlink()
    listing = "\n".join(
        f"- key={entry['key']} dir={directory} verb={entry['verb']} kind={entry['kind']} count={entry.get('count', 1)} "
        f"再生={'同じ失敗' if code == 0 else '別の失敗'}: {entry['message'][:200]}"
        for directory, entry, code, _ in reproduced
    )
    prompt = (
        f"まだ見ていない失敗の記録のうち、いまの develop({base[:8]})でも再現したもの:\n{listing}\n\n"
        f"結果は {result_path} に書く。コミットのメッセージの末尾に `{TRAILER}: {run_id}` の行を入れる。ブランチは {branch} のまま。"
    )
    ask_agent(prompt, state, "fix")
    try:
        result = json.loads(result_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        git("checkout", "-q", "develop")
        return finish("problem", f"エージェントが結果を書かなかった(ログ {state / 'agent-fix.log'})", 1)

    for mark in result.get("marks", []):
        if mark.get("status") in ("expected", "wontfix") and mark.get("key"):
            marks[mark["key"]] = {"status": mark["status"], "note": f"autofix {run_id}: {mark.get('note', '')}", "date": time.strftime("%Y-%m-%d")}
    save_marks(args.marks, marks)
    fixed = result.get("fixed")
    if not fixed:
        git("checkout", "-q", "develop")
        return finish("idle", "直すものは無かった: " + str(result.get("summary", ""))[:300], 0)

    target = next(((d, e) for d, e, _, _ in reproduced if e["key"] == fixed), None)
    if target is None:
        git("checkout", "-q", "develop")
        return finish("problem", f"エージェントが知らない記録を直したと言った: {fixed}", 1)
    others = [(d, e) for d, e, _, _ in reproduced if e["key"] != fixed]

    problems = gates(base, target, others, args.models, state)
    verdict = None if problems else review(base, state, str(result.get("summary", "")))
    findings = problems or blocking(verdict)
    if findings:
        ask_agent(
            "前の回の直しが次の理由で通らなかった。同じブランチで直してコミットし直し、結果のファイルを書き直す:\n- "
            + "\n- ".join(findings) + f"\n\n結果は {result_path} に書く。コミットの末尾に `{TRAILER}: {run_id}`。",
            state, "retry",
        )
        problems = gates(base, target, others, args.models, state)
        verdict = None if problems else review(base, state, str(result.get("summary", "")))
        findings = problems or blocking(verdict)
    if findings:
        git("checkout", "-q", "develop")
        return finish("problem", f"{fixed} の直しを止めた(ブランチ {branch} に残した): " + " / ".join(findings)[:600], 1)

    if args.no_merge:
        git("checkout", "-q", "develop")
        return finish("passed", f"{fixed} の直しが関門とレビューを通った(--no-merge なのでブランチ {branch} に残した)", 0)
    git("fetch", "-q", "origin")
    if git("rev-parse", "origin/develop") != base:
        rebased = subprocess.run(["git", "rebase", "-q", "origin/develop"], cwd=ROOT, capture_output=True, text=True)
        if rebased.returncode != 0:
            git("rebase", "--abort", check=False)
            git("checkout", "-q", "develop")
            return finish("problem", f"develop が進んでいて載せ直せない(ブランチ {branch} に残した)", 1)
        tests = run([PYTHON, "-m", "pytest", "tests", "-q", "-p", "no:cacheprovider"], GATE_TIMEOUT)
        if tests.returncode != 0:
            git("checkout", "-q", "develop")
            return finish("problem", f"載せ直した後に全テストが落ちた(ブランチ {branch} に残した)", 1)
    git("checkout", "-q", "develop")
    git("merge", "-q", "--ff-only", branch)
    git("push", "-q", "origin", "develop")
    marks[fixed] = {"status": "fixed", "note": f"autofix {run_id}", "date": time.strftime("%Y-%m-%d")}
    save_marks(args.marks, marks)

    git("fetch", "-q", "origin")
    bodies = git("log", "--format=%B%x00", "origin/main..origin/develop").split("\x00")
    if not only_autofix_commits(b for b in bodies if b.strip()):
        return finish("merged-develop", f"{fixed} を直して develop へマージした。main との間に人の作業があるので main へは上げない", 0)
    title = f"autofix: {entry_title(target[1])}"
    created = subprocess.run(["gh", "pr", "create", "--base", "main", "--head", "develop", "--title", title, "--body",
                              f"{result.get('summary', '')}\n\n関門: 全テスト・記録の再生・作品の指紋・smoke・レビュー(composer)を通過。\n\n"
                              "🤖 Generated with [Claude Code](https://claude.com/claude-code)"],
                             cwd=ROOT, capture_output=True, text=True, encoding="utf-8")
    url = created.stdout.strip()
    merged = subprocess.run(["gh", "pr", "merge", url or "develop", "--merge"], cwd=ROOT, capture_output=True, text=True, encoding="utf-8")
    if merged.returncode != 0:
        return finish("problem", f"{fixed} を develop へマージしたが main への PR をマージできない: {merged.stderr.strip()[:200]}", 1)
    return finish("merged-main", f"{fixed} を直して main へマージした: {url}", 0)


def entry_title(entry: dict) -> str:
    return f"{entry['verb']} の {entry['kind']} の失敗を直す({entry['key']})"


def main(argv: Optional[list] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    go = sub.add_parser("run")
    go.add_argument("--failures", action="append", required=True, help="記録の置き場(複数可。無いものは飛ばす)")
    go.add_argument("--models", type=Path, required=True, help="形が変わらないことを確かめる作品の置き場(読むだけ)")
    go.add_argument("--marks", type=Path, required=True)
    go.add_argument("--state", type=Path, required=True, help="この回の作業ファイルの置き場")
    go.add_argument("--no-merge", action="store_true", help="関門とレビューまでで止める(試運転)")
    args = parser.parse_args(argv)
    return command_run(args)


if __name__ == "__main__":
    raise SystemExit(main())

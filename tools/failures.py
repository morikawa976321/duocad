"""verb の失敗の記録(`duocad/failure_log.py`)を見る道具。定期の確認の手順は docs/FAILURE_LOG.md。

    python tools/failures.py list   [--dir DIR] [--all]       # まだ見ていない失敗を、同じ種類ごとにまとめて件数順に
    python tools/failures.py show   KEY [--dir DIR]           # 1件の中身(引数・選択・例外・トレースバック)
    python tools/failures.py replay KEY [--dir DIR]           # いまのコードで再生し、同じ失敗が起きるか
    python tools/failures.py mark   KEY... --status S --note N [--dir DIR]   # 見た印(fixed / expected / wontfix)

`--dir` の既定はリポジトリ直下の `failures/`。安定版の記録は `%USERPROFILE%\\mf\\duocad-stable\\data\\failures` を指す
(読むだけ。印は開発用チェックアウトの側に付ける: `--marks` を参照)。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import tempfile
import time
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from duocad import failure_log  # noqa: E402

#: 再生の結果の最終行の頭。終了コード 1 は Python の異常終了とも重なるので、無人の修正(`tools/autofix.py`)はこの行で判定する。
REPLAY_RESULT = "REPLAY_RESULT: "

#: 印の置き場の既定。記録の置き場(安定版の data\ は書かない)と分け、開発用チェックアウトの git の外に置く。
DEFAULT_MARKS = ROOT / "failures" / "marks.json"


def _marks(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _shape_of(message: str) -> str:
    """数値を伏せた例外文(同じ種類の失敗を値の違いを超えてまとめる)。"""
    return re.sub(r"-?\d+(?:\.\d+)?(?:e[-+]?\d+)?", "#", message)[:200]


def command_list(args: argparse.Namespace) -> int:
    marks = _marks(args.marks)
    groups: dict = defaultdict(list)
    for entry in failure_log.load_records(args.dir):
        if not args.all and entry["key"] in marks:
            continue
        groups[(entry["verb"], entry["kind"], entry.get("site"), _shape_of(entry["message"]))].append(entry)
    ranked = sorted(groups.items(), key=lambda item: -sum(e.get("count", 1) for e in item[1]))
    if not ranked:
        print("まだ見ていない失敗は無い")
        return 0
    for (verb, kind, site, shape), entries in ranked:
        total = sum(e.get("count", 1) for e in entries)
        latest = max(e.get("last_seen", "") for e in entries)
        print(f"[{kind}] {verb}  {total} 回 / {len(entries)} 件  最後 {latest}")
        print(f"    {site}")
        print(f"    {shape}")
        print(f"    keys: {' '.join(e['key'] for e in entries[:5])}{' ...' if len(entries) > 5 else ''}")
    return 0


def _find(directory: Path, key: str) -> dict:
    path = Path(directory) / failure_log.RECORDS / f"{key}.json"
    if not path.exists():
        raise SystemExit(f"記録が無い: {path}")
    return json.loads(path.read_text(encoding="utf-8"))


def command_show(args: argparse.Namespace) -> int:
    entry = _find(args.dir, args.key)
    print(json.dumps({k: v for k, v in entry.items() if k != "traceback"}, ensure_ascii=False, indent=2))
    print(entry.get("traceback", ""))
    return 0


def command_replay(args: argparse.Namespace) -> int:
    """記録した文書を使い捨ての置き場で開き、選択を戻して同じ verb を掛ける。終了コード 0 は再現した、1 は再現しなかった。"""
    from duocad import kernel
    from duocad.session import Session

    entry = _find(args.dir, args.key)
    with tempfile.TemporaryDirectory() as work:
        models = Path(work) / "models"
        models.mkdir()
        (models / "replay.json").write_text(failure_log.document_text(args.dir, entry["document"]), encoding="utf-8")
        session = Session(kernel.DEFAULT_DEVIATION, models_dir=models, exports_dir=Path(work) / "export")
        session.open_document("replay.json")
        session.set_selection(refs=entry["selection"])
        started = time.perf_counter()
        try:
            if "apply" in entry["phases"]:
                session.apply(entry["verb"], entry["args"])
            else:
                session.preview(entry["verb"], entry["args"])
        except Exception as error:  # noqa: BLE001
            same = type(error).__name__ == entry["error_type"] and str(error) == entry["message"]
            print(f"{'再現した' if same else '別の失敗になった'}({time.perf_counter() - started:.1f} 秒): {type(error).__name__}: {error}")
            print(REPLAY_RESULT + ("same" if same else "different"))
            return 0 if same else 2
    print(f"再現しなかった(成功した。{time.perf_counter() - started:.1f} 秒)")
    print(REPLAY_RESULT + "passed")
    return 1


def command_mark(args: argparse.Namespace) -> int:
    marks = _marks(args.marks)
    for key in args.keys:
        _find(args.dir, key)
        marks[key] = {"status": args.status, "note": args.note, "date": time.strftime("%Y-%m-%d")}
    args.marks.parent.mkdir(parents=True, exist_ok=True)
    args.marks.write_text(json.dumps(marks, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"{len(args.keys)} 件に印を付けた: {args.status}")
    return 0


def main(argv: list | None = None) -> int:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--dir", type=Path, default=ROOT / "failures", help="記録の置き場")
    common.add_argument("--marks", type=Path, default=DEFAULT_MARKS, help="見た印の置き場")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    listing = sub.add_parser("list", parents=[common])
    listing.add_argument("--all", action="store_true", help="印を付けたものも出す")
    sub.add_parser("show", parents=[common]).add_argument("key")
    sub.add_parser("replay", parents=[common]).add_argument("key")
    mark = sub.add_parser("mark", parents=[common])
    mark.add_argument("keys", nargs="+")
    mark.add_argument("--status", required=True, choices=["fixed", "expected", "wontfix"])
    mark.add_argument("--note", required=True)
    args = parser.parse_args(argv)
    return {"list": command_list, "show": command_show, "replay": command_replay, "mark": command_mark}[args.command](args)


if __name__ == "__main__":
    raise SystemExit(main())

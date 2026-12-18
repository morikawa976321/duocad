"""自分の仕事(job.py の1本)の中で、r3/tasks/*.json の命令を順に取って走らせる。順番待ちをくぐり直さないため。

命令ファイル = JSON の文字列の並び(コマンド)。名前の辞書順に、先に取れた作業者が実行する。
実行中は子プロセスの木の RSS の最大を測って r3/tasks_done/<名前>.json に残す(job.py の --mem の申告を実測に合わせるため)。
空になってから idle 分で終了する(待っている間も申告した資源を握らないように)。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import psutil

HERE = Path(__file__).resolve().parent
TASKS, DONE = HERE / "tasks", HERE / "tasks_done"


def tree_gb(proc: psutil.Process) -> float:
    total = 0
    try:
        for p in [proc] + proc.children(recursive=True):
            try:
                total += p.memory_info().rss
            except psutil.Error:
                pass
    except psutil.Error:
        pass
    return total / 2 ** 30


def run_task(stem: str, cmd: list, who: str) -> None:
    started, peak = time.time(), 0.0
    with open(DONE / f"{stem}.log", "w", encoding="utf-8") as out:
        proc = subprocess.Popen(cmd, cwd=str(HERE.parent), stdout=out, stderr=subprocess.STDOUT, env=dict(os.environ, SURF_IN_WORKER="1"))
        ps = psutil.Process(proc.pid)
        while proc.poll() is None:
            peak = max(peak, tree_gb(ps))
            time.sleep(2)
    (DONE / f"{stem}.json").write_text(json.dumps(dict(cmd=cmd, who=who, exit=proc.returncode,
                                                       seconds=round(time.time() - started, 1), peak_gb=round(peak, 2)),
                                                  ensure_ascii=False), encoding="utf-8")


def loop(who: str, idle_minutes: float = 40.0) -> None:
    TASKS.mkdir(exist_ok=True)
    DONE.mkdir(exist_ok=True)
    idle_since = time.time()
    while time.time() - idle_since < idle_minutes * 60:
        claimed = None
        for p in sorted(TASKS.glob("*.json")):
            target = TASKS / f"{p.stem}.claimed-{who}"
            try:
                p.rename(target)
            except OSError:
                continue
            claimed = (p.stem, target)
            break
        if claimed is None:
            time.sleep(15)
            continue
        stem, path = claimed
        cmd = json.loads(path.read_text(encoding="utf-8"))
        run_task(stem, cmd, who)
        path.replace(DONE / f"{stem}.cmd")
        idle_since = time.time()


if __name__ == "__main__":
    loop(sys.argv[1], float(sys.argv[2]) if len(sys.argv) > 2 else 40.0)

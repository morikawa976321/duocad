"""キュー(1 行 = `<tag> <case> <run3 の引数...>`)を順に走らせ、各形を score2 で採点する。1 つの job の枠で何本も回すため。

    .venv/Scripts/python.exe r3/runq.py r3/queues/<name>.txt

tag の形は <update>_<case>_<setting>(例 quant_dilution120_S0)。out/<tag>.npz・<tag>_time.json・<tag>_s2.json ができたものは飛ばす。
"""
from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
CLONE = HERE.parent
OUT = HERE / "out"
SCORE2 = Path("<lab>/ref/score2.py")


def pending(qfile):
    """キューのファイルを毎回読み直し、まだ終わっていない最初の行を返す(走っている間に行を足せる)。"""
    for ln in Path(qfile).read_text(encoding="utf-8").splitlines():
        if not ln.strip() or ln.startswith("#"):
            continue
        tag, case, *args = ln.split()
        if (tag, "x") in SKIP:
            continue
        done = OUT / (f"{tag}_search.json" if "--search-only" in args else f"{tag}_time.json")
        if not done.exists() or ((OUT / f"{tag}.npz").exists() and not (OUT / f"{tag}_s2.json").exists()):
            return tag, case, args
    return None


SKIP: set = set()


def main():
    idle = float(sys.argv[2]) if len(sys.argv) > 2 else 600.0   # 仕事が尽きてから、行が足されるのを待つ秒数
    t_idle = None
    while True:
        job = pending(sys.argv[1])
        if job is None:
            t_idle = t_idle or time.time()
            if time.time() - t_idle >= idle:
                break
            time.sleep(10)
            continue
        t_idle = None
        tag, case, args = job
        SKIP.add((tag, "x"))  # 失敗しても同じ行を繰り返さない
        t0 = time.time()
        done = OUT / (f"{tag}_search.json" if "--search-only" in args else f"{tag}_time.json")
        if not done.exists():
            r = subprocess.run([sys.executable, str(HERE / "ls" / "run3.py"), case, "--out", str(OUT / f"{tag}.npz"), *args],
                               cwd=CLONE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
            if r.returncode != 0:
                print(f"{tag}: run3 失敗 {r.returncode} {r.stderr[-300:]}", flush=True)
                continue
        t1 = time.time()
        if (OUT / f"{tag}.npz").exists() and not (OUT / f"{tag}_s2.json").exists():
            r = subprocess.run([sys.executable, str(SCORE2), case, str(OUT / f"{tag}.npz"), "--json", str(OUT / f"{tag}_s2.json")],
                               cwd=CLONE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
            if r.returncode != 0:
                print(f"{tag}: score2 失敗 {r.returncode} {r.stderr[-300:]}", flush=True)
        print(f"{tag}: 完了 run {t1 - t0:.0f}s score2 {time.time() - t1:.0f}s", flush=True)


if __name__ == "__main__":
    main()

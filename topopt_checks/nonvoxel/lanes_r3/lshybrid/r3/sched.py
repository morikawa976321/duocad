"""job.py の順番待ちへ、自分の仕事を同時 2 本までの速さで流す係(計算はしない。待って job.py start を呼ぶだけ)。

    python r3/sched.py r3/queue.jsonl

queue.jsonl の 1 行 = {"name": 仕事名, "mem": GB, "threads": n, "cmd": [...], "after": 先に終わるべき仕事名(省略可)}。
読み直しながら進むので、走らせたまま行を足してよい。止めるときは r3/sched.stop というファイルを作る。
"""
import json
import subprocess
import sys
import time
from pathlib import Path

LAB = Path(__file__).resolve().parents[3]
JOBS = LAB / "jobs"
CLONE = Path(__file__).resolve().parents[1]
MAXJ = 2


def state(name):
    p = JOBS / f"{name}.json"
    if not p.exists():
        return {}
    for _ in range(10):
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, PermissionError):
            time.sleep(0.1)
    return {}


def main():
    queue = Path(sys.argv[1])
    started: dict[str, float] = {}
    stop = Path(__file__).resolve().parent / "sched.stop"
    while not stop.exists():
        items = [json.loads(line) for line in queue.read_text(encoding="utf-8").splitlines() if line.strip()]
        names = {it["name"] for it in items}
        busy = [n for n in started if state(n).get("state") in ("queued", "running")]
        for it in items:
            n = it["name"]
            if n in started or len(busy) >= MAXJ:
                continue
            st = state(n)
            if st.get("state") == "done" and st.get("exit") == 0:
                started[n] = 0.0  # 以前に終わっている
                continue
            if it.get("after"):
                a = state(it["after"])
                if a.get("state") in ("done", "killed", "dead") and a.get("exit") != 0:
                    started[n] = 0.0
                    print("skip", n, "(先の仕事が失敗)", flush=True)
                    continue
                if a.get("state") != "done":
                    continue
            r = subprocess.run([sys.executable, str(LAB / "job.py"), "start", n, "--mem", str(it["mem"]),
                                "--threads", str(it["threads"]), "--"] + it["cmd"], cwd=str(CLONE),
                               capture_output=True, text=True, encoding="utf-8", errors="replace")
            print(time.strftime("%H:%M:%S"), r.stdout.strip()[:120], flush=True)
            started[n] = time.time()
            busy.append(n)
        pending = [it for it in items if it["name"] not in started]
        busy = [n for n in started if state(n).get("state") in ("queued", "running")]
        if not pending and not busy:
            print("全部終わった", flush=True)
            break
        time.sleep(5)


if __name__ == "__main__":
    main()

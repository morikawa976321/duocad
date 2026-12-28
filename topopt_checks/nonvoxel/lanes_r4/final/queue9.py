"""queue1.py に時間切れと流し直しを足したもの(12/19)。使い方: python queue4.py <一覧.txt>  (同じ一覧で何本並べてもよい)

- 1行 = "方式 題材 タグ"。結果がある行(score2 があるか、形なしの json だけがある)は飛ばす。印(claims/<タグ>)で取り合わない。
- 1本 TIMEOUT 秒で打ち切り、プロセスの木ごと止めて {"state":"fail","warning":"時間切れ"} を残す(形なしと数える)。
  ただし形(.npz)ができた後なら、採点だけを時間の制限なしで流し直す。
- one9.py が 2(前の方式の結果がまだ)・77(メモリの見張りが止めた)で戻った行は、印を外して後で流し直す(77 は3回まで)。
"""
import json, os, subprocess, sys, time
from pathlib import Path
H = Path(__file__).resolve().parent; OUT = H / "out"; C = H / "claims"; C.mkdir(exist_ok=True)
TIMEOUT = 90 * 60


def done(tag):
    return (OUT / f"{tag}.score2.json").exists() or ((OUT / f"{tag}.json").exists() and not (OUT / f"{tag}.npz").exists())


def kill_tree(pid):
    subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)], capture_output=True)


def one(row, timeout):
    p = subprocess.Popen([sys.executable, str(H / "one9.py"), *row])
    try:
        return p.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        kill_tree(p.pid); p.wait(); return "timeout"


def main(lst):
    oom = {}
    while True:
        rows = [l.split() for l in Path(lst).read_text(encoding="utf-8").splitlines() if l.strip() and not l.startswith("#")]
        todo = [r for r in rows if not done(r[2])]
        if not todo: return
        ran = False
        for r in todo:
            tag = r[2]
            if done(tag): continue
            try: (C / tag).touch(exist_ok=False)
            except FileExistsError: continue
            ran = True; t0 = time.time(); print("==", *r, time.strftime("%H:%M:%S"), flush=True)
            rc = one(r, TIMEOUT)
            if rc == "timeout":
                if (OUT / f"{tag}.npz").exists():
                    print("RESULT", tag, "時間切れ(形はできたので採点だけ流す)", flush=True); rc = one(r, None)
                else:
                    (OUT / f"{tag}.json").write_text(json.dumps({"state": "fail", "warning": f"時間切れ({TIMEOUT // 60}分)", "returncode": None}, ensure_ascii=False), encoding="utf-8")
                    print("RESULT", tag, "時間切れ", flush=True)
            if rc in (2, 77) and not done(tag):
                oom[tag] = oom.get(tag, 0) + (rc == 77)
                if oom[tag] < 3: (C / tag).unlink(missing_ok=True)
                else: (C / tag).touch()   # one9.py は 77 のとき自分で印を外すので、諦める回は印を戻す
            print("##", tag, "rc", rc, f"{(time.time() - t0) / 60:.1f} 分", flush=True)
        if not ran:
            if all((C / r[2]).exists() for r in todo): return   # 残りはほかの担当が流している
            time.sleep(60)


if __name__ == "__main__":
    main(sys.argv[1])

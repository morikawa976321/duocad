"""score2 を、仕上げが終わった候補に順に掛ける係(1 仕事のまま回して、順番待ちの往復を省く)。

    score_worker.py <一覧.jsonl>      一覧は worker.py と同じ({"case","cfg","tag"?}、{"end": true} で終わる)

<tag>.npz があって <tag>.score2.json が無いものを、一覧の順に採点する。仕上げが不合格(npz 無し)のものは飛ばす。
採点の前に tag の .json が無い(仕上げ中)ときは待つ。
"""
import json
import os
import sys
import time
import traceback
from pathlib import Path

import numpy as np

LAB = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(LAB / "ref"))
OUT = Path(__file__).resolve().parents[1] / "out"


def finisher_alive() -> bool:
    try:
        st = json.loads((LAB / "jobs" / "lshybrid-wf2.json").read_text(encoding="utf-8")).get("state")
    except (OSError, json.JSONDecodeError):
        return False
    return st in ("queued", "running")


def main():
    import psutil
    import score2

    lst = Path(sys.argv[1])
    done: set[str] = set()
    idle = 0
    while True:
        items = [json.loads(x) for x in lst.read_text(encoding="utf-8").splitlines() if x.strip()]
        ended = any(it.get("end") for it in items)
        todo = []
        for it in items:
            if it.get("end"):
                continue
            tag = it.get("tag") or f"{it['case']}__{it['cfg']}"
            if it.get("kind") == "ms":  # 粗い段と仕上げを通しで解く行(この係の確保量で足りる題材だけ)
                jp = OUT / f"{tag}.json"
                if (OUT / f"{tag}.all.fail").exists() or (jp.exists() and "t_finish" in json.loads(jp.read_text(encoding="utf-8"))):
                    continue
                todo.append((it, tag))
                continue
            if it.get("kind") == "width":  # hanger90 の保持ボディ由来を除いた最小幅(hanger_width.py)
                if (OUT / f"{tag}.width.json").exists() or (OUT / f"{tag}.width.fail").exists():
                    continue
                if (OUT / f"{tag}.npz").exists():
                    todo.append((it, tag))
                continue
            if tag in done or (OUT / f"{tag}.score2.json").exists():
                continue
            marker = (OUT / f"{tag}.json").exists() or (OUT / f"{tag}.peel.json").exists()
            if marker and not (OUT / f"{tag}.npz").exists():
                done.add(tag)  # 仕上げが不合格で形が無い
                continue
            if (OUT / f"{tag}.npz").exists() and marker:
                todo.append((it, tag))
        # 同じ一覧を 2 本の仕事で読んでも二重に解かない: 行ごとに <tag>.<種類>.lock を作った方が処理する
        todo = [c for c in todo if not (OUT / f"{c[1]}.{c[0].get('kind', 'score')}.lock").exists()]
        if not todo:
            # 仕上げの係(lshybrid-wf2)が走っている間は、まだ形ができていない行を待つ
            pending = any(not it.get("end") and not any(
                (OUT / f"{it.get('tag') or it['case'] + '__' + it['cfg']}.{ext}").exists() for ext in ("json", "peel.json", "score2.json", "finish.fail"))
                for it in items)
            if ended and idle > 3 and not (pending and finisher_alive()):
                print("終わり", flush=True)
                return
            idle += 1
            time.sleep(15)
            continue
        idle = 0
        it, tag = todo[0]
        try:
            os.close(os.open(OUT / f"{tag}.{it.get('kind', 'score')}.lock", os.O_CREAT | os.O_EXCL | os.O_WRONLY))
        except FileExistsError:
            continue
        if it.get("kind") == "ms":
            print(time.strftime("%H:%M:%S"), "ms", tag, flush=True)
            sys.path.insert(0, str(Path(__file__).resolve().parent))
            import ms
            cfg = dict(ms.DEFAULT)
            cfg.update(ms.CONFIGS.get(it["cfg"], {}))
            cfg.update(it.get("over", {}))
            try:
                ms.pipeline(it["case"], it["cfg"], cfg, tag, None, "all")
            except Exception:  # noqa: BLE001
                traceback.print_exc()
                (OUT / f"{tag}.all.fail").write_text(traceback.format_exc(), encoding="utf-8")
            continue
        if it.get("kind") == "width":
            import subprocess
            print(time.strftime("%H:%M:%S"), "width", tag, flush=True)
            r = subprocess.run([sys.executable, str(Path(__file__).resolve().parent / "hanger_width.py"), str(OUT / f"{tag}.npz"), "4"],
                               capture_output=True, text=True, encoding="utf-8", errors="replace")
            if r.returncode != 0:
                (OUT / f"{tag}.width.fail").write_text(r.stderr[-3000:], encoding="utf-8")
            continue
        print(time.strftime("%H:%M:%S"), "score2", tag, flush=True)
        t0 = time.time()
        try:
            d = np.load(OUT / f"{tag}.npz")
            r = score2.score2(it["case"], d["vertices"], d["faces"])
            r["score2_seconds"] = round(time.time() - t0, 1)
            r["peak_gb"] = round(psutil.Process().memory_info().peak_wset / 2**30, 2)
            (OUT / f"{tag}.score2.json").write_text(json.dumps(r, ensure_ascii=False, indent=1, default=float),
                                                    encoding="utf-8")
            print("  valid", r["valid"], r.get("reasons"), "vol", round(r.get("volume_mm3") or 0), "sf", r.get("safety_factor"),
                  r.get("safety_factor_fine"), "w", r.get("min_width_mm"), r["peak_gb"], "GB", flush=True)
        except Exception:  # noqa: BLE001
            traceback.print_exc()
            (OUT / f"{tag}.score2.fail").write_text(traceback.format_exc(), encoding="utf-8")
            done.add(tag)


if __name__ == "__main__":
    main()

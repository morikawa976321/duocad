"""仕事の一覧(jsonl)を順に処理する係。job.py の 1 仕事として走らせ、粗い段の係と仕上げの係を並べる(順番待ちの往復を省く)。

    worker.py coarse|finish <一覧.jsonl>

一覧の 1 行 = {"case": 題材, "cfg": 設定名, "over": {設定の上書き}(省略可), "tag": 出力名(省略可)}。{"end": true} の行で終わる。
一覧は読み直すので、走らせたまま行を足してよい。仕上げの係は、同じ行の粗い段が終わる(<tag>.coarse.json ができる)まで待つ。
"""
import json
import sys
import time
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ms  # noqa: E402


def main():
    mode, lst = sys.argv[1], Path(sys.argv[2])
    done: set[str] = set()
    while True:
        items = [json.loads(x) for x in lst.read_text(encoding="utf-8").splitlines() if x.strip()]
        todo = [it for it in items if not it.get("end") and (it.get("tag") or f"{it['case']}__{it['cfg']}") not in done]
        if not todo:
            if any(it.get("end") for it in items):
                print("終わり", flush=True)
                return
            time.sleep(10)
            continue
        it = todo[0]
        tag = it.get("tag") or f"{it['case']}__{it['cfg']}"
        out = ms.OUT
        if mode == "coarse" and it.get("nocoarse"):
            done.add(tag)
            continue
        if mode == "coarse" and ((out / f"{tag}.coarse.json").exists() or (out / f"{tag}.json").exists()):
            done.add(tag)
            continue
        if mode == "finish":
            if (out / f"{tag}.json").exists() and "t_finish" in json.loads((out / f"{tag}.json").read_text(encoding="utf-8")):
                done.add(tag)
                continue
            if not (out / f"{tag}.coarse.json").exists():
                if (out / f"{tag}.coarse.fail").exists():
                    done.add(tag)
                    continue
                time.sleep(10)
                continue
        cfg = dict(ms.DEFAULT)
        cfg.update(ms.CONFIGS.get(it["cfg"], {}))
        cfg.update(it.get("over", {}))
        print(time.strftime("%H:%M:%S"), mode, tag, flush=True)
        try:
            ms.pipeline(it["case"], it["cfg"], cfg, tag, None, mode)
        except Exception:  # noqa: BLE001
            traceback.print_exc()
            (out / f"{tag}.{mode}.fail").write_text(traceback.format_exc(), encoding="utf-8")
            if mode == "coarse":
                (out / f"{tag}.coarse.fail").write_text("fail", encoding="utf-8")
        done.add(tag)


if __name__ == "__main__":
    main()

"""out/eval_detectors.json を、形ごとの検出数(4 シード中)にまとめる。使い方: python r3/summarize_eval.py"""
import collections
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
d = json.loads((HERE / "out" / "eval_detectors.json").read_text(encoding="utf-8"))
DET = ["V0", "V1", "V2", "P1"]
agg = collections.defaultdict(lambda: collections.Counter())
truth = {}
for r in d:
    key = (r["name"], r["mode"])
    truth[r["name"]] = r["truth"]
    agg[key]["n"] += 1
    for k in DET:
        agg[key][k] += int(bool(r[k]["flag"]))
names = list(dict.fromkeys(r["name"] for r in d))
print("細い=Tのとき 4 回中の検出数(多いほど良い)、細くない=Fのとき 4 回中の誤検出数(少ないほど良い)。V0=製品、V1=サンプル間隔を半分、V2=中軸の角度 165°、P1=内向き光線の壁厚")
print("| 形 | 真 | " + " | ".join(f"{m}: V0 V1 V2 P1" for m in ("exact", "rot", "vox1")) + " |")
print("|---|---|---|---|---|")
for n in names:
    t = truth[n]
    cells = []
    for m in ("exact", "rot", "vox1"):
        c = agg[(n, m)]
        cells.append(" ".join(str(c[k]) for k in DET))
    print(f"| {n} | {'細い' if t else ('-' if t is None else '細くない')} | " + " | ".join(cells) + " |")

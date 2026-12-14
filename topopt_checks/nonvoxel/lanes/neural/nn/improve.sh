#!/bin/bash
# 第2段の続き: 合格した最良の重みから、歩幅 0.4 mm・値段の制御を弱めて体積を削る。採点で通って体積が減ったときだけ提出物を替える。
# 使い方: bash nn/improve.sh <case> <第1段の it>
set -e
cd "$(dirname "$0")"
c=$1; it=$2
PY=../.venv/Scripts/python.exe
$PY refine.py $c --it $it --init_pt ${c}_p_best.pt --tag q --iters 20 --step 0.4 --kappa 1.5 --mw_grow 0 ${3:-} > ../nn_out/${c}_q_refine.log 2>&1
[ -f ../nn_out/${c}_q_best.pt ] || { echo "$c: no pass"; exit 0; }
$PY finish.py $c --pt ${c}_q_best.pt --fracs -0.04 -0.02 0 0.02 --out ../nn_out/${c}_q.npz > ../nn_out/${c}_q_finish.log 2>&1
$PY <lab>/ref/score.py $c ../nn_out/${c}_q.npz --json ../nn_out/score_${c}_q.json > /dev/null 2>&1
$PY - "$c" <<'PY'
import json, shutil, sys
c = sys.argv[1]
new = json.load(open(f"../nn_out/score_{c}_q.json")); old = json.load(open(f"../nn_out/score_{c}.json"))
print(c, "new", new["valid"], round(new.get("volume_mm3") or 0), "old", round(old["volume_mm3"]))
if new["valid"] and new["volume_mm3"] < old["volume_mm3"]:
    shutil.copy(f"../nn_out/{c}_q.npz", f"../submissions/{c}.npz"); shutil.copy(f"../nn_out/score_{c}_q.json", f"../nn_out/score_{c}.json")
    print(c, "REPLACED")
PY

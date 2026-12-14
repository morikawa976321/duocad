#!/bin/bash
# dilution300 を「A の上下面に付けない」規制で作り直す実験。採点で通って体積が減ったときだけ提出物を替える。
set -e
cd "$(dirname "$0")"
export NN_SIDE_ONLY=1
PY=../.venv/Scripts/python.exe
c=dilution300
$PY neural.py $c --iters 160 --v_start 0.12 --v_end 0.02 --lam_factor 4 --check_from 40 --stop_sf 1.2 > ../nn_out/side_stage1.log 2>&1
it=$($PY -c "import pipeline as P; print(P.pick('$c'))")
echo "start it $it"
$PY refine.py $c --it $it --tag s --iters 30 --mw_grow 0 > ../nn_out/side_refine.log 2>&1
[ -f ../nn_out/${c}_s_best.pt ] || { echo "no pass"; exit 0; }
$PY finish.py $c --pt ${c}_s_best.pt --fracs -0.04 -0.02 0 0.02 --out ../nn_out/${c}_s.npz > ../nn_out/side_finish.log 2>&1
$PY <lab>/ref/score.py $c ../nn_out/${c}_s.npz --json ../nn_out/score_${c}_s.json > /dev/null 2>&1
$PY - <<'PY'
import json, shutil
new = json.load(open("../nn_out/score_dilution300_s.json")); old = json.load(open("../nn_out/score_dilution300.json"))
print("new", new["valid"], round(new.get("volume_mm3") or 0), new.get("safety_factor"), "old", round(old["volume_mm3"]))
if new["valid"] and new["volume_mm3"] < old["volume_mm3"]:
    shutil.copy("../nn_out/dilution300_s.npz", "../submissions/dilution300.npz"); shutil.copy("../nn_out/score_dilution300_s.json", "../nn_out/score_dilution300.json")
    print("REPLACED")
PY

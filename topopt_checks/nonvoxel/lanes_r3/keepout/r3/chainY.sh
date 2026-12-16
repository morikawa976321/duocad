#!/bin/sh
# batch1(小型3条件の自動除外)が終わってから、dilution300 の採点と path3000 の追加実験を順に回す。
PY=.venv/Scripts/python.exe
SC=<lab>/ref/score2.py
until grep -q '"state": "done"' <lab>/jobs/keepout-batch1.json; do sleep 20; done
$PY $SC dilution300 r3/out/e2e/S2_dilution300.npz --json r3/out/score/S2_dilution300.json > /dev/null
sh r3/batch2.sh
$PY r3/score_scaled.py path3000 1.0 r3/out/e2e/S2f1_path3000.npz --json r3/out/score/S2f1_path3000.json > /dev/null
$PY r3/score_scaled.py path3000 0.4 r3/out/e2e/S2ls04_path3000.npz --json r3/out/score/S2ls04_path3000.json > /dev/null

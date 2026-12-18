#!/bin/sh
# path3000 の荷重 0.55 倍(0.5 倍は完了・安全率 2.97、0.6 倍は final_unsafe・1.695 だった。境目を挟む)。CPU で走る(chainT1 の中)。
PY=.venv/Scripts/python.exe
$PY r3/run_e2e.py path3000 S2 S2L55 --load-scale 0.55
if [ -f r3/out/e2e/S2L55_path3000.npz ]; then
  $PY r3/score_scaled.py path3000 0.55 r3/out/e2e/S2L55_path3000.npz --json r3/out/score/S2L55_path3000.json > /dev/null
fi

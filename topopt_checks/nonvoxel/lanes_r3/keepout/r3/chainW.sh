#!/bin/sh
# 【誤り: 0.$s は 0.06・0.05 倍になる。正しい版は chainW2.sh】path3000 の荷重を下げたとき、製品の既定の基準で形が出る限界を挟む。
PY=.venv/Scripts/python.exe
for s in 06 05; do
  $PY r3/run_e2e.py path3000 S2 S2ls$s --load-scale 0.$s
  if [ -f r3/out/e2e/S2ls${s}_path3000.npz ]; then
    $PY r3/score_scaled.py path3000 0.$s r3/out/e2e/S2ls${s}_path3000.npz --json r3/out/score/S2ls${s}_path3000.json > /dev/null
  fi
done
